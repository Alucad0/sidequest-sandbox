"""Medvind reporting: TA sessions from the WORK calendar, plus extra work you enter yourself, as worked hours."""
import json
import math
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import gcal
from medvind import MedvindError

HERE = Path(__file__).parent
SETTINGS = HERE / "settings.json"  # placement, time type, task and account to report on
REPORTED = HERE / "reported.json"  # what's already reported, so nothing is reported twice
EXTRAS = HERE / "extras.json"  # extra work entered in the app
SKIPPED = HERE / "skipped.json"  # sessions you chose not to report
NOT_REPORTED = "not reported"
# KTH's schablonfaktor, preparation included: övningar count double, labs and the rest 1.8
FACTORS = {"övning": "2", "other": "1.8"}
EXTRA_KINDS = ["Rättning", "Förlängd labb", "Annat"]


def load_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def save_json(path, data):
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")


def from_schedule_finder(title):
    # titles the schedule finder makes, like "DD1310-Övning"; "? DD1310-Övning" (not confirmed) and meetings don't match
    return re.match(r"[A-Z]{2}\d{4}[A-Z]?-\S", title) is not None


def factor_for(event, factors):
    _, _, activity = event.title.partition("-")
    return factors["övning"] if activity.strip().lower().startswith("övning") else factors["other"]


def session_minutes(event):
    # sessions start a quarter past (10-12 is 1 h 45 min), except at 8:00 (8-10 is 2 h)
    worked = int((event.end - event.start).total_seconds()) // 60
    if (event.start.hour, event.start.minute) != (8, 0):
        worked -= 15
    return max(worked, 0)


def paid(worked, factor):
    # worked time times the factor, always rounded UP to whole quarters: 2 h * 1.8 = 3.6 h -> 3 h 45 min
    return math.ceil(worked * Decimal(factor) / 15) * 15


def hours(minutes):
    # 195 -> "3.25h", 120 -> "2h"
    return f"{Decimal(minutes) / 60:f}".rstrip("0").rstrip(".") + "h"


def clock(t):
    return f"{t.hour}" if t.minute == 0 else f"{t.hour}:{t.minute:02d}"


def clock_hm(minutes_after_midnight):
    return f"{minutes_after_midnight // 60:02}:{minutes_after_midnight % 60:02}"


def minutes(t):
    return t.hour * 60 + t.minute


def short(activity):
    # TimeEdit's activity names, shortened the way they're written by hand
    activity = activity.strip().lower()
    if activity.startswith("förlängd"):
        return activity
    if "laboration" in activity:
        return "labb"
    if activity.startswith("övning"):
        return "övn"
    return activity


def line_after(description, label):
    # "Teacher: Vahid Mosavat" -> "Vahid Mosavat"
    for line in description.splitlines():
        if line.startswith(label + ":"):
            return line.removeprefix(label + ":").strip()
    return ""


def classes(description):
    # the schedule finder's programme line, "CMATD1, COPEN1" -> "CMATD/COPEN"
    for line in description.splitlines():
        codes = [c.strip() for c in line.split(",")]
        if codes and all(re.fullmatch(r"[A-Z]{4,6}\d?", c) for c in codes):
            return "/".join(dict.fromkeys(c.rstrip("0123456789") for c in codes))
    return ""


# ---------- extra work ----------

@dataclass
class Extra:
    # work that isn't a calendar session: grading, a lab that ran longer, ...
    id: str
    day: str  # "2026-11-12"
    start: str  # "18:00"
    end: str  # "18:30"
    course: str  # "DD1310"
    kind: str  # "Rättning"
    factor: str = "1"
    note: str = ""
    teacher: str = ""

    def event(self):
        # as a calendar-like event, so it's planned and reported like a session
        details = [self.teacher and f"Teacher: {self.teacher}", self.note and f"Note: {self.note}"]
        return gcal.WorkEvent(
            id=self.id, title=f"{self.course}-{self.kind}",
            start=datetime.fromisoformat(f"{self.day}T{self.start}"), end=datetime.fromisoformat(f"{self.day}T{self.end}"),
            description="\n".join(d for d in details if d),
        )


def new_extra(day, start, end, course, kind, factor="1", note="", teacher=""):
    # checks the form's values and makes an Extra, raising ValueError with a readable message
    try:
        day = date.fromisoformat(day.strip())
    except ValueError:
        raise ValueError("Date must be YYYY-MM-DD")
    times = []
    for t in (start, end):
        match = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?", t.strip())
        if not match or int(match[1]) > 23 or int(match[2] or 0) > 59:
            raise ValueError(f"'{t}' isn't a time like 18:00")
        times.append(f"{int(match[1]):02}:{int(match[2] or 0):02}")
    if times[1] <= times[0]:
        raise ValueError("The end must be after the start")
    try:
        if Decimal(factor.strip().replace(",", ".")) <= 0:
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError(f"'{factor}' isn't a factor like 1 or 1.8")
    if not re.fullmatch(r"[A-Za-z]{2}\d{4}[A-Za-z]?", course.strip()):
        raise ValueError(f"'{course}' isn't a course code like DD1310")
    if not kind.strip():
        raise ValueError("Say what the work was, e.g. Rättning")
    return Extra(id=f"extra{uuid.uuid4().hex[:12]}", day=day.isoformat(), start=times[0], end=times[1],
                 course=course.strip().upper(), kind=kind.strip(), factor=factor.strip().replace(",", "."),
                 note=re.sub(r"\s+", " ", note).strip(), teacher=teacher.strip())


def load_extras():
    return [Extra(**e) for e in load_json(EXTRAS).get("extras", [])]


def save_extras(extras):
    save_json(EXTRAS, {"extras": [asdict(e) for e in sorted(extras, key=lambda e: (e.day, e.start))]})


# ---------- planning and reporting ----------

@dataclass
class Entry:
    event: gcal.WorkEvent
    start: datetime  # the reported time, which ends when the work ends
    end: datetime
    factor: str = "1"
    worked: int = 0  # minutes that count, before the factor
    extra: bool = False
    moved: bool = False  # moved later, the planned time was taken in Medvind
    status: str = ""  # empty = can be reported
    skipped: bool = False  # you chose not to report it
    approval: str = ""  # for reported shifts: whether your manager has approved (attested) it in Medvind

    @property
    def day(self):
        return self.event.start.date()

    def comment(self):
        # "DD1310-labb, Vahid Mosavat, CMATD/COPEN, 16-18, 1.75h*1.8=3.15h up to 3.25h" (rounded up to a quarter)
        # "DD1310-rättning, Emma Enström Kreitz, lab 3, 19-21, 2h*1=2h"
        course, _, activity = self.event.title.partition("-")
        exact = Decimal(self.worked) * Decimal(self.factor)
        calculation = f"{hours(self.worked)}*{self.factor}={hours(exact)}"
        if paid(self.worked, self.factor) != exact:
            calculation += f" up to {hours(paid(self.worked, self.factor))}"
        description = self.event.description
        parts = [f"{course.strip()}-{short(activity)}", line_after(description, "Teacher"), classes(description),
                 line_after(description, "Note"), f"{clock(self.event.start)}-{clock(self.event.end)}", calculation]
        # Medvind stores <, > and & escaped twice, so they're left out
        return re.sub(r"[<>&]", "", ", ".join(p for p in parts if p))

    def interval(self, settings):
        return {
            "dygn": "0",
            "start": str(minutes(self.start)),
            "slut": str(minutes(self.end)),
            "tidtyp": settings["time_type"],
            "uppgift": settings["task"],
            "avvkonto": settings["account"],
            "tidtyp_orsak": self.comment(),
        }


def plan(events, extras, factors=FACTORS):
    # each one is reported as its paid time ending when the work ends; check() moves it if that time is taken
    entries = []
    for event in events:
        factor = factor_for(event, factors)
        worked = session_minutes(event)
        entries.append(Entry(event, event.end - timedelta(minutes=paid(worked, factor)), event.end, factor, worked))
    for extra in extras:
        event = extra.event()
        # extra work counts the time you give, no quarter-past rule
        worked = int((event.end - event.start).total_seconds()) // 60
        entries.append(Entry(event, event.end - timedelta(minutes=paid(worked, extra.factor)), event.end,
                             extra.factor, worked, extra=True))
    return sorted(entries, key=lambda e: e.event.start)


def calendar_sessions(service, calendar, start, end):
    # the sessions the schedule finder added, and how many other events were left out
    events = gcal.work_events(service, gcal.find_calendar(service, calendar), start, end)
    sessions = [e for e in events if from_schedule_finder(e.title)]
    return sessions, len(events) - len(sessions)


def reportable(plantext):
    # KTH has placements that say "RAPPORTERA EJ TID HÄR", time must never go there
    text = plantext.lower()
    return "rapportera ej" not in text and "rapportera inte" not in text


def placements(medvind):
    # the placements you can report on, as [((anstnr, planid), plantext)]
    found = {}
    for entry in medvind.load_day(date.today()):
        if reportable(entry.get("plantext", "")):
            found[(entry["anstnr"], entry["planid"])] = entry["plantext"]
    return sorted(found.items())


def setup(medvind, choice):
    # copy time type, task and account from the last shift reported by hand on the chosen placement
    (anstnr, planid), plantext = choice
    placement = {"anstnr": anstnr, "planid": planid, "plantext": plantext}
    for day in reversed(medvind.worked_days(placement, date.today() - timedelta(days=365), date.today())):
        for entry in medvind.load_day(date.fromisoformat(day)):
            if entry["anstnr"] == anstnr and entry["planid"] == planid and entry.get("intv"):
                last = entry["intv"][-1]
                settings = {
                    "placement": placement,
                    "time_type": last["tidtyp"], "time_type_text": last.get("tidtyp_text", ""),
                    "task": last.get("uppgift", ""), "task_text": last.get("uppgift_text", ""),
                    "account": last.get("avvkonto", ""),
                }
                save_json(SETTINGS, settings)
                return settings
    raise MedvindError("Report one shift on that placement by hand first, so its time type and account can be copied")


def place(entry, busy):
    # the start (minutes after midnight) of the first free slot, from the planned one and later in whole quarters
    length = int((entry.end - entry.start).total_seconds()) // 60
    start = minutes(entry.end) - length
    while start + length <= 24 * 60:
        clash = [b for b in busy if b[0] < start + length and start < b[1]]
        if start >= 0 and not clash:
            return start
        later = max([start, 0] + [b[1] for b in clash])
        start = max(math.ceil(later / 15) * 15, start + 15)
    return None


def skip(entries, reason=""):
    # never report these; undo with unskip()
    skipped = load_json(SKIPPED)
    for e in entries:
        skipped[e.event.id] = {"date": e.day.isoformat(), "title": e.event.title, "reason": reason}
    save_json(SKIPPED, skipped)


def unskip(entries):
    skipped = load_json(SKIPPED)
    for e in entries:
        skipped.pop(e.event.id, None)
    save_json(SKIPPED, skipped)


def overtime(session, minutes_extra, factor="1", note="", before=False):
    # extra time right after (or before) a calendar session, as extra work on the same course with the same teacher
    if before:
        start, end = session.start - timedelta(minutes=minutes_extra), session.start
    else:
        start, end = session.end, session.end + timedelta(minutes=minutes_extra)
    if start.date() != end.date() or end.date() != session.start.date():
        raise ValueError("Overtime has to be on the same day as the session")
    course, _, activity = session.title.partition("-")
    kind = "Förlängd övning" if activity.strip().lower().startswith("övning") else "Förlängd labb"
    return new_extra(start.date().isoformat(), f"{start:%H:%M}", f"{end:%H:%M}", course, kind, factor, note,
                     line_after(session.description, "Teacher"))


def check(entries, medvind, settings, reported):
    # mark what can't or shouldn't be reported, move shifts off time that's already planned,
    # and keep each day's Medvind entry for saving
    placement = settings["placement"]
    loaded, own, taken = {}, {}, {}
    now = datetime.now()
    skipped = load_json(SKIPPED)
    # shifts this program reported, so they aren't mistaken for ones reported by hand
    ours = {(r["date"], r["start"], r["end"]) for r in reported.values()}
    for entry in entries:
        entry.status, entry.moved, entry.skipped, entry.approval = "", False, False, ""
        if entry.event.id in reported:
            entry.status = "already reported"
            done = reported[entry.event.id]
            entry.start = datetime.fromisoformat(f"{done['date']}T{done['start']}")
            entry.end = datetime.fromisoformat(f"{done['date']}T{done['end']}")
        elif entry.event.id in skipped:
            reason = skipped[entry.event.id].get("reason")
            entry.status = NOT_REPORTED + (f": {reason}" if reason else " (your choice)")
            entry.skipped = True
        elif entry.event.end > now:
            entry.status = "not worked yet"
        if entry.status and entry.status != "already reported":
            continue
        if entry.day not in loaded:
            loaded[entry.day] = medvind.load_day(entry.day)
            own[entry.day] = next((e for e in loaded[entry.day]
                                   if e["anstnr"] == placement["anstnr"] and e["planid"] == placement["planid"]), None)
            # every placement's shifts count as busy, like the daily planning on another placement
            taken[entry.day] = [(int(i["start"]), int(i["slut"])) for e in loaded[entry.day] for i in e.get("intv", [])]
        day = own[entry.day]
        if entry.status == "already reported":
            key = (minutes(entry.start), minutes(entry.end))
            shift = next((i for i in (day or {}).get("intv", []) if (int(i["start"]), int(i["slut"])) == key), None)
            if shift is None:
                entry.approval = "but it's no longer in Medvind"
            elif shift.get("godk_tidpunkt"):
                entry.approval = f"approved {shift['godk_tidpunkt'][:10]}"
            else:
                entry.approval = "waiting for approval"
            continue
        worked = (minutes(entry.event.start), minutes(entry.event.end))
        if day is None:
            entry.status = "placement not open that day"
        elif day.get("readonly") == "1":
            # the day can't be changed in Medvind, e.g. "Låst, period (delvis) attesterad" once the manager approved it
            entry.status = f"{NOT_REPORTED}: Medvind says {day.get('readonly_reason') or 'the day is locked'}"
        # extra work only exists here, so reported.json is enough to never report it twice; a shift during it is
        # most likely its session's own (overtime right after a lab), and place() moves the extra time past it
        elif not entry.extra and any(int(i["start"]) < worked[1] and worked[0] < int(i["slut"])
                 and (entry.day.isoformat(), clock_hm(int(i["start"])), clock_hm(int(i["slut"]))) not in ours
                 for i in day.get("intv", [])):
            # a shift on your placement during the work itself, most likely reported by hand
            entry.status = "already in Medvind"
        else:
            start = place(entry, taken[entry.day])
            if start is None:
                entry.status = "no free time that day"
                continue
            length = entry.end - entry.start
            moved = datetime.combine(entry.day, datetime.min.time()) + timedelta(minutes=start)
            entry.moved = moved != entry.start
            entry.start, entry.end = moved, moved + length
            taken[entry.day].append((start, start + int(length.total_seconds()) // 60))
    return own


def unreport(chosen, days, medvind, reported):
    # takes reported shifts out of Medvind again, returns (the entries removed, problems)
    removed, problems = [], []
    for day in sorted({e.day for e in chosen}):
        new = [e for e in chosen if e.day == day]
        entry = days.get(day)
        if entry is None:
            problems.append(f"{day}: your placement isn't open that day in Medvind")
            continue
        if entry.get("readonly") == "1":
            problems.append(f"{day}: can't be changed, Medvind says {entry.get('readonly_reason') or 'the day is locked'}")
            continue
        keys = {(minutes(e.start), minutes(e.end)) for e in new}
        entry = dict(entry)
        # the day is saved as a whole, so it's sent again with every shift except these
        entry["intv"] = [i for i in entry.get("intv", []) if (int(i["start"]), int(i["slut"])) not in keys]
        try:
            medvind.save_day(entry, day)
        except MedvindError as error:
            problems.append(f"{day}: not removed, Medvind said: {error}")
            continue
        saved = next((e for e in medvind.load_day(day)
                      if e["anstnr"] == entry["anstnr"] and e["planid"] == entry["planid"]), {})
        days[day] = saved or entry
        there = {(int(i["start"]), int(i["slut"])) for i in saved.get("intv", [])}
        for e in new:
            if (minutes(e.start), minutes(e.end)) in there:
                problems.append(f"{day} {e.event.title}: still in Medvind after removing it")
            else:
                reported.pop(e.event.id, None)
                removed.append(e)
        save_json(REPORTED, reported)
    return removed, problems


def report(chosen, days, medvind, settings, reported):
    # saves the chosen entries day by day, returns (number reported, problems)
    done, problems = 0, []
    for day in sorted({e.day for e in chosen}):
        new = [e for e in chosen if e.day == day]
        entry = dict(days[day])
        # the day is saved as a whole, so the shifts already on it are sent again unchanged
        entry["intv"] = list(entry.get("intv", [])) + [e.interval(settings) for e in new]
        try:
            medvind.save_day(entry, day)
        except MedvindError as error:
            problems.append(f"{day}: not saved, Medvind said: {error}")
            continue
        # read the day back to be sure the shifts are really there
        saved = next((e for e in medvind.load_day(day)
                      if e["anstnr"] == entry["anstnr"] and e["planid"] == entry["planid"]), {})
        there = {(int(i["start"]), int(i["slut"])): i.get("tidtyp_orsak", "") for i in saved.get("intv", [])}
        for e in new:
            key = (minutes(e.start), minutes(e.end))
            if key in there:
                if there[key].strip() != e.comment():
                    problems.append(f"{day} {e.event.title}: Medvind changed the comment to {there[key]!r}")
                reported[e.event.id] = {"date": day.isoformat(), "start": f"{e.start:%H:%M}", "end": f"{e.end:%H:%M}",
                                        "title": e.event.title, "anstnr": entry["anstnr"]}
                done += 1
            else:
                problems.append(f"{day} {e.event.title}: saved, but it isn't in Medvind when reading the day back")
        save_json(REPORTED, reported)
    return done, problems
