"""Schedule finder: TimeEdit sessions you can teach without missing your own courses."""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, timedelta

import gcal
from timeedit import Event, course_events, find_course, link_events

TEACHING_ACTIVITIES = ["Laboration", "Datorlaboration", "Övning"]
# re-exams and completions aren't something you attend just for taking the course
SKIP_WHEN_TAKING = {"Omtenta", "Omexamination", "FX-komplettering"}


@dataclass
class Restriction:
    filters: list
    activities: list

    def describe(self):
        text = "+".join(self.filters).upper()
        if self.activities:
            text += "@" + "/".join(self.activities)
        return text


@dataclass
class Row:
    # one teaching session and what the finder thinks of it
    session: Event
    course: str  # "DD1310, Programming Techniques [TINTE@datorlab/övning]"
    state: str  # "free", "moved" (in the calendar at another time), "booked", "clash"
    note: str = ""
    maybe: bool = False  # booked with "?" in front of the title

    @property
    def pickable(self):
        return self.state in ("free", "moved")


@dataclass
class Result:
    rows: list = field(default_factory=list)
    log: list = field(default_factory=list)  # "calendar WORK: 44 events", "taking SK1104: 30 events"


def end_of_term(today):
    # autumn term ends mid-January, spring term mid-June
    if today < date(today.year, 1, 20):
        return date(today.year, 1, 20)
    if today < date(today.year, 6, 15):
        return date(today.year, 6, 15)
    return date(today.year + 1, 1, 20)


def plain(text):
    # "Övning" -> "ovning", so "ovning" and "övning" both work
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def parse_course(spec):
    # "DD1310:TINTE,grupp C@datorlab/övning" -> ("DD1310", Restriction(["tinte", "grupp c"], ["datorlab", "övning"]))
    # "+" works like "," between filters
    spec, _, activities = spec.partition("@")
    code, _, filters = spec.partition(":")
    return code.strip().upper(), Restriction(
        filters=[f.strip().lower() for f in re.split(r"[,+]", filters) if f.strip()],
        activities=[a.strip().lower() for a in re.split(r"[/,]", activities) if a.strip()],
    )


def group_specs(specs):
    # the same course given twice means either restriction: DD1310:COPEN+CMATD DD1310:TINTE
    courses = {}
    for spec in specs:
        code, restriction = parse_course(spec)
        courses.setdefault(code, []).append(restriction)
    return courses


def in_group(groups, mine):
    # is group "c" part of "DD1310 grupp A-D"? whole-class events (no "grupp") count for everyone
    groups = groups.lower()
    if "grupp" not in groups:
        return True
    for first, last in re.findall(r"grupp(?:er)?\s+(\w+)(?:\s*-\s*(\w+))?", groups):
        if mine == first or (last and len(mine) == len(first) == len(last) and first <= mine <= last):
            return True
    return False


def matches(event, filters):
    text = f"{event.groups} {event.programs} {event.offering} {event.info}".lower()
    for f in filters:
        if f.startswith("grupp "):
            if not in_group(event.groups, f.removeprefix("grupp ").strip()):
                return False
        elif f not in text:
            return False
    return True


def activity_matches(activity, wanted):
    # "datorlab" matches "Datorlaboration"; no list means every activity
    return wanted is None or any(plain(activity).startswith(plain(w)) for w in wanted)


def load_course(code, restrictions, start, end, default_activities=None, ask=None):
    # ask(code, restriction, that class's events, default) -> activities, to choose them per class
    object_id, name = find_course(code)
    all_events = course_events(object_id, code, start, end)
    if ask:
        for r in restrictions:
            r.activities = ask(code, r, [e for e in all_events if matches(e, r.filters)], r.activities or default_activities)
    events = [
        e for e in all_events
        if any(matches(e, r.filters) and activity_matches(e.activity, r.activities or default_activities) for r in restrictions)
    ]
    described = " or ".join(r.describe() for r in restrictions if r.filters or r.activities)
    return name + (f" [{described}]" if described else ""), events


def overlaps(a, b, buffer=timedelta(0)):
    return a.start < b.end + buffer and b.start < a.end + buffer


def is_maybe(title):
    # "? DD1310-Övning" isn't confirmed yet
    return title.lstrip().startswith("?")


def classify(course, sessions, busy, booked, buffer, calendar):
    # booked maps a TimeEdit id to its calendar entry
    rows = []
    for s in sessions:
        # a session already in the calendar shouldn't clash with its own calendar entry
        clashes = [b for b in busy if b.id != s.id and overlaps(s, b, buffer)]
        entry = booked.get(s.id)
        if entry and (entry.start, entry.end) == (s.start, s.end):
            rows.append(Row(s, course, "booked", "already booked", is_maybe(entry.activity)))
            continue
        moved = entry and f"in {calendar} at {entry.start:%a %d %b %H:%M}-{entry.end:%H:%M}"
        if clashes:
            note = "clashes with " + "; ".join(f"{b.label()} {b.start:%H:%M}" for b in clashes[:2])
            rows.append(Row(s, course, "clash", note + (f", but {moved}" if moved else "")))
        elif moved:
            # booked only counts at TimeEdit's time; picking it moves the calendar entry back
            rows.append(Row(s, course, "moved", f"{moved}, pick it to move it to this time"))
        else:
            rows.append(Row(s, course, "free"))
    return rows


def find(taking, teaching, links=(), start=None, end=None, buffer_minutes=0, calendar="WORK",
         service=None, activities=TEACHING_ACTIVITIES, ask=None):
    """Every teaching session with its state. service=None leaves the calendar out."""
    start = start or date.today()
    end = end or end_of_term(start)
    buffer = timedelta(minutes=buffer_minutes)
    result = Result()
    busy, booked = [], {}
    if service:
        calendar_id = gcal.find_calendar(service, calendar)
        work = gcal.busy_events(gcal.work_events(service, calendar_id, start, end), calendar)
        result.log.append(f"calendar {calendar}: {len(work)} events")
        busy += work
        booked = {e.id: e for e in work}
    for code, restrictions in group_specs(taking).items():
        name, events = load_course(code, restrictions, start, end)
        events = [e for e in events if e.activity and e.activity not in SKIP_WHEN_TAKING]
        result.log.append(f"taking {name}: {len(events)} events")
        busy += events
    for url in links:
        events = [e for e in link_events(url, start, end) if e.activity not in SKIP_WHEN_TAKING]
        result.log.append(f"schedule link: {len(events)} events")
        busy += events
    for code, restrictions in group_specs(teaching).items():
        name, sessions = load_course(code, restrictions, start, end, activities, ask)
        rows = classify(name, sessions, busy, booked, buffer, calendar)
        free = sum(r.pickable for r in rows)
        result.log.append(f"teaching {name}: {len(sessions)} sessions, {free} you can pick")
        result.rows += rows
    return result


def overlapping(sessions):
    # pairs of picked sessions at the same time, which would be a double booking too
    return [(a, b) for i, a in enumerate(sessions) for b in sessions[i + 1:] if overlaps(a, b)]
