"""TA tools in the terminal: find TA sessions, report worked hours in Medvind, and keep track of extra work."""
import argparse
import shlex
import sys
from datetime import date, timedelta
from decimal import Decimal
from urllib.error import URLError

import finder
import gcal
import reporter
from medvind import BROWSERS, Medvind, MedvindError

PREFS = reporter.HERE / "prefs.json"  # your answers from last time, offered as defaults
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def ask(prompt, default=""):
    # input with a default shown in brackets; Enter keeps it
    answer = input(f"{prompt}" + (f" [{default}]" if default else "") + ": ").strip()
    return answer or default


def parse_numbers(text, count, allow_maybe=False):
    # "1 ?3 5-6" -> {0: False, 2: True, 4: False, 5: False}, True = "?" in front (maybe); "all" picks everything
    chosen = {}
    for part in text.replace(",", " ").split():
        maybe = part.startswith("?")
        if maybe:
            if not allow_maybe:
                raise ValueError(f"'{part}' isn't a number from the list")
            part = part[1:]
        if part.lower() == "all":
            chosen.update({i: maybe for i in range(count)})
            continue
        first, _, last = part.partition("-")
        if not first.isdigit() or (last and not last.isdigit()):
            raise ValueError(f"'{part}' isn't a number from the list")
        for n in range(int(first), int(last or first) + 1):
            if not 1 <= n <= count:
                raise ValueError(f"There is no {n} in the list")
            chosen[n - 1] = maybe
    return chosen


# ---------- find sessions ----------

def ask_activities(code, restriction, events, default):
    # lists the activity types this class actually has, e.g. "1 Datorlaboration (12)"
    counts = {}
    for e in events:
        if e.activity:
            counts[e.activity] = counts.get(e.activity, 0) + 1
    if not counts:
        return restriction.activities
    names = sorted(counts)
    title = code + (":" + "+".join(restriction.filters).upper() if restriction.filters else "")
    print(f"\nActivities in {title}:")
    for i, name in enumerate(names, 1):
        print(f"  {i:>2} {name} ({counts[name]})")
    while True:
        answer = input(f"Which do you teach? (e.g. 1 3, all, Enter for {'/'.join(default)}): ")
        if not answer.strip():
            return restriction.activities
        try:
            return [names[i] for i in sorted(parse_numbers(answer, len(names)))]
        except ValueError as error:
            print(error)


def show_found(result, free_only):
    numbered, course, week = [], None, None
    for row in result.rows:
        if free_only and not row.pickable:
            continue
        s = row.session
        if row.course != course:
            course, week = row.course, None
            print(f"\n{course}")
        if s.start.isocalendar()[1] != week:
            week = s.start.isocalendar()[1]
            print(f"  Week {week}")
        if row.pickable:
            numbered.append(row)
            mark = f"{len(numbered):>3}"
        else:
            mark = "  ★" if row.state == "booked" else "  ✗"
        who = s.group() + (f" ({s.programs})" if s.programs else "")
        note = row.note + (" (maybe)" if row.maybe else "")
        print(f"  {mark} {s.start:%a %d %b %H:%M}-{s.end:%H:%M}  {s.activity:<15} {who}" + (f"   {note}" if note else ""))
    return numbered


def find(args, prefs):
    interactive = not (args.taking or args.teaching or args.link)
    if interactive:
        print('Courses you take, e.g. SF1672:CTFYS1,"grupp C" (quotes when there is a space).')
        prefs["taking"] = ask("Taking", prefs.get("taking", ""))
        prefs["link"] = ask("Your TimeEdit link (optional)", prefs.get("link", ""))
        print("Courses you teach, e.g. DD1310:COPEN+CMATD DD1310:TINTE@datorlab/övning")
        prefs["teaching"] = ask("Teaching", prefs.get("teaching", ""))
        reporter.save_json(PREFS, prefs)
        args.taking, args.link = shlex.split(prefs["taking"]), prefs["link"].split()
        args.teaching = shlex.split(prefs["teaching"])
    if not args.teaching:
        sys.exit("Give at least one course you teach")
    start = args.start or date.today()
    end = args.end or finder.end_of_term(start)
    print(f"Checking {start} to {end}")
    service = None if args.no_calendar else gcal.connect()
    result = finder.find(args.taking, args.teaching, args.link, start, end, args.buffer, args.calendar, service,
                         ask=ask_activities if interactive else None)
    for line in result.log:
        print("  " + line)
    numbered = show_found(result, args.free_only)
    print("\n★ already booked   ✗ clashes   numbers can be picked")
    if not numbered or args.no_calendar:
        return
    while True:
        answer = input(f"\nWhich do you want in {args.calendar}? (e.g. 1 3 5-8, ?4 for maybe, all, Enter for none): ")
        try:
            picks = parse_numbers(answer, len(numbered), allow_maybe=True)
        except ValueError as error:
            print(error)
            continue
        chosen = [numbered[i].session for i in sorted(picks)]
        clash = finder.overlapping(chosen)
        if clash:
            print("These overlap each other: " + ", ".join(f"{a.start:%a %d %b %H:%M} {a.activity} and {b.activity}" for a, b in clash))
            continue
        break
    if not chosen:
        return
    maybe = {numbered[i].session.id for i, m in picks.items() if m}
    if args.dry_run:
        print(f"\nDry run, these would be added to {args.calendar}:")
        for s in chosen:
            print(f"  {s.start:%a %d %b %H:%M}-{s.end:%H:%M}  {gcal.event_body(s, s.id in maybe)['summary']}  @ {s.room}")
        return
    added, updated = gcal.add_events(service, gcal.find_calendar(service, args.calendar), chosen, maybe)
    print(f"Added {added} to {args.calendar}" + (f", updated {updated} that were already there" if updated else ""))


# ---------- report hours ----------

def show_entries(entries):
    for n, e in enumerate(entries, 1):
        if e.status == "already reported":
            mark = "✓"
        elif e.status and e.status != "not worked yet":
            mark = "✗"
        else:
            mark = " "
        ev = e.event
        length = Decimal(int((e.end - e.start).total_seconds()) // 60) / 60
        moved = "   (moved later, the time was taken)" if e.moved and not e.status else ""
        title = ev.title + (" (extra)" if e.extra else "")
        print(f"  {n:>3} {mark} {DAYS[ev.start.weekday()]} {ev.start:%d %b}  {ev.start:%H:%M}-{ev.end:%H:%M}  {title:<26}"
              f" -> {e.start:%H:%M}-{e.end:%H:%M} {length:4.2f} h  {status(e)}{moved}")


def status(e):
    if e.status == "already reported":
        return f"reported, {e.approval}" if e.approval else "reported"
    return e.status or e.comment()


def pick_placement(medvind):
    choices = reporter.placements(medvind)
    if not choices:
        sys.exit("Found no Medvind placement to report on")
    print("\nWhich placement should hours be reported on?")
    for n, ((anstnr, _), text) in enumerate(choices, 1):
        print(f"  {n} {text}, Anstnr: {anstnr}")
    while True:
        answer = input("Placement: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(choices):
            settings = reporter.setup(medvind, choices[int(answer) - 1])
            print(f"Saved: {settings['time_type_text']}, {settings['task_text']}, account {settings['account']}")
            return settings


REPORT_HELP = """
What now?
  r 1 3 5-8   report these in Medvind (or r all)
  s 2         don't report these (asks why, removes reported ones from Medvind)
  u 2         report these after all
  o 4         add overtime to session 4
  Enter       quit"""


def report(args):
    if args.end < args.start:
        sys.exit("--to is before --from")
    factors = {"övning": args.factor_ovning, "other": args.factor}
    print(f"Reading {args.calendar}, {args.start} to {args.end}")
    service = gcal.connect()
    medvind = None
    try:
        while True:
            sessions, others = reporter.calendar_sessions(service, args.calendar, args.start, args.end)
            extras = [x for x in reporter.load_extras() if args.start.isoformat() <= x.day <= args.end.isoformat()]
            if others:
                print(f"  {others} events left out (not from the schedule finder, or marked with ?)")
            entries = reporter.plan(sessions, extras, factors)
            if not entries:
                print("Nothing to report")
                return
            if medvind is None:
                print("Opening Medvind")
                medvind = Medvind(args.browser)
                medvind.open()
            settings = None if args.setup else reporter.load_json(reporter.SETTINGS) or None
            if settings and not reporter.reportable(settings["placement"]["plantext"]):
                settings = None
            settings = settings or pick_placement(medvind)
            args.setup = False
            reported = reporter.load_json(reporter.REPORTED)
            days = reporter.check(entries, medvind, settings, reported)

            print(f"\n{settings['placement']['plantext']}, Anstnr: {settings['placement']['anstnr']}"
                  f"  ({settings.get('time_type_text', '')}, account {settings['account']}, "
                  f"factor {args.factor}, övning {args.factor_ovning})")
            show_entries(entries)
            print("\n✓ reported   ✗ not reported or can't be, the reason is after it")
            if args.dry_run:
                print(f"\nDry run, {sum(not e.status for e in entries)} could be reported")
                return
            if not act(input(REPORT_HELP + "\n> ").strip(), entries, days, medvind, settings, reported, factors):
                return
    except MedvindError as error:
        sys.exit(f"Medvind: {error}")
    finally:
        if medvind:
            medvind.close()


def act(command, entries, days, medvind, settings, reported, factors):
    # one command from the report prompt; False means quit
    if not command:
        return False
    verb, _, rest = command.partition(" ")
    verb = verb.lower()
    try:
        chosen = [entries[i] for i in sorted(parse_numbers(rest, len(entries)))]
    except ValueError as error:
        print(error)
        return True
    if verb not in ("r", "s", "u", "o") or not chosen:
        print("Start with r, s, u or o and give numbers from the list, e.g. r 1 3")
        return True

    if verb == "r":
        report_chosen(chosen, days, medvind, settings, reported, factors)
    elif verb == "s":
        done = [e for e in chosen if e.status == "already reported"]
        chosen = [e for e in chosen if e.status != "already reported" and not e.skipped]
        if done:
            # reported ones are taken out of Medvind first, if Medvind still allows it
            print("\nAlready reported, so they'd be removed from Medvind:")
            show_entries(done)
            if yes(f"Remove these {len(done)} from Medvind?"):
                removed, problems = reporter.unreport(done, days, medvind, reported)
                for problem in problems:
                    print("  " + problem)
                print(f"Removed {len(removed)} of {len(done)} from Medvind")
                chosen += removed
        if not chosen:
            print("Nothing to leave out" + (" (those are already left out)" if not done else ""))
            return True
        reason = input("Why aren't you reporting them? (optional, e.g. sjuk): ").strip()
        reporter.skip(chosen, reason)
        print(f"Won't report {len(chosen)}")
    elif verb == "u":
        chosen = [e for e in chosen if e.skipped]
        if not chosen:
            print("Only ones you chose not to report can be reported after all")
            return True
        reporter.unskip(chosen)
        print(f"{len(chosen)} can be reported again")
        for e in chosen:
            e.status, e.skipped = "", False
        # and report them right away, it still asks first
        report_chosen(chosen, days, medvind, settings, reported, factors)
    else:
        if len(chosen) != 1 or chosen[0].extra:
            print("Give the number of one calendar session, e.g. o 4")
            return True
        add_overtime(chosen[0].event)
    return True


def yes(question):
    return input(question + " (y/n): ").strip().lower() in ("y", "j", "yes", "ja")


def report_chosen(chosen, days, medvind, settings, reported, factors):
    ready = [e for e in chosen if not e.status]
    if len(ready) < len(chosen):
        print(f"  {len(chosen) - len(ready)} of those can't be reported and are left out")
    if not ready:
        return
    # plan again with only the picked ones, so one left out doesn't push the others later
    extras = {x.id: x for x in reporter.load_extras()}
    again = reporter.plan([e.event for e in ready if e.event.id not in extras],
                          [extras[e.event.id] for e in ready if e.event.id in extras], factors)
    days.update(reporter.check(again, medvind, settings, reported))
    ready = [e for e in again if not e.status]
    if not ready:
        print("  none of them can be reported now")
        return
    total = sum(Decimal(int((e.end - e.start).total_seconds()) // 60) for e in ready) / 60
    print("\nReporting:")
    show_entries(ready)
    if not yes(f"Report these {len(ready)}, {total:.2f} h, in Medvind?"):
        return
    done, problems = reporter.report(ready, days, medvind, settings, reported)
    for problem in problems:
        print("  " + problem)
    print(f"Reported {done} of {len(ready)} in Medvind, they still need your manager's approval")


def add_overtime(session):
    print(f"Overtime at {session.start:%a %d %b %H:%M}-{session.end:%H:%M} {session.title}")
    try:
        minutes = int(ask("Minutes", "30"))
        if minutes <= 0:
            raise ValueError("Minutes must be more than 0")
        before = ask("Before or after the session? (b/a)", "a").lower().startswith("b")
        extra = reporter.overtime(session, minutes, ask("Factor", "1"), ask("Note (optional)"), before)
    except ValueError as error:
        print("Minutes must be a number" if "invalid literal" in str(error) else error)
        return
    reporter.save_extras(reporter.load_extras() + [extra])
    print(f"Added {extra.day} {extra.start}-{extra.end} {extra.course}-{extra.kind}")


# ---------- extra work ----------

def extra(args, prefs):
    extras = reporter.load_extras()
    reported = reporter.load_json(reporter.REPORTED)
    if args.action == "list" or args.action == "delete":
        if not extras:
            print("No extra work yet")
            return
        for n, x in enumerate(extras, 1):
            state = "reported" if x.id in reported else "not reported yet"
            print(f"  {n:>3} {x.day} {x.start}-{x.end}  {x.course}-{x.kind:<16} factor {x.factor:<4} {x.teacher:<22} {x.note}  ({state})")
        if args.action == "list":
            return
        answer = input("\nWhich do you want to delete? (e.g. 1 3, Enter for none): ")
        try:
            chosen = [extras[i] for i in parse_numbers(answer, len(extras))]
        except ValueError as error:
            sys.exit(str(error))
        if any(x.id in reported for x in chosen):
            sys.exit("Reported extra work can't be deleted here, it's already in Medvind")
        if chosen and input(f"Delete {len(chosen)}? (y/n): ").strip().lower() in ("y", "j", "yes", "ja"):
            ids = {x.id for x in chosen}
            reporter.save_extras([x for x in extras if x.id not in ids])
            print(f"Deleted {len(chosen)}")
        return

    print("Extra work, like grading (for overtime at a session, use: report, then o <number>)")
    while True:
        try:
            x = reporter.new_extra(
                ask("Date", date.today().isoformat()), ask("From (e.g. 19:00)"), ask("To (e.g. 21:00)"),
                ask("Course", prefs.get("extra_course", "DD1310")),
                ask(f"What ({', '.join(reporter.EXTRA_KINDS)} or your own)", reporter.EXTRA_KINDS[0]),
                ask("Factor", "1"), ask("Note (optional)"), ask("Teacher", prefs.get("extra_teacher", "")))
            break
        except ValueError as error:
            print(f"{error}, try again\n")
    reporter.save_extras(extras + [x])
    prefs.update(extra_course=x.course, extra_teacher=x.teacher)
    reporter.save_json(PREFS, prefs)
    print(f"Added {x.day} {x.start}-{x.end} {x.course}-{x.kind}, it shows up under: python ta_tools.py report")


# ---------- main ----------

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")  # so å, ä and ö survive when input is piped in
    today = date.today()
    first_of_last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    parser = argparse.ArgumentParser(description="Find TA sessions, report worked hours in Medvind, and add extra work.")
    commands = parser.add_subparsers(dest="command")

    f = commands.add_parser("find", help="find sessions to teach and add them to the calendar")
    f.add_argument("--taking", nargs="*", default=[], metavar="CODE[:FILTER]", help="courses you take")
    f.add_argument("--teaching", nargs="*", default=[], metavar="CODE[:FILTER][@ACTIVITIES]", help="courses you teach")
    f.add_argument("--link", nargs="*", default=[], metavar="URL", help="your own TimeEdit schedule link, counted as busy")
    f.add_argument("--from", dest="start", type=date.fromisoformat, help="YYYY-MM-DD, default today")
    f.add_argument("--to", dest="end", type=date.fromisoformat, help="YYYY-MM-DD, default end of term")
    f.add_argument("--buffer", type=int, default=0, help="minutes needed between sessions")
    f.add_argument("--free-only", action="store_true", help="hide sessions that clash or are booked")
    f.add_argument("--calendar", default="WORK", help="calendar to check and add to (default WORK)")
    f.add_argument("--no-calendar", action="store_true", help="don't use Google Calendar")
    f.add_argument("--dry-run", action="store_true", help="show what would be added")

    r = commands.add_parser("report", help="report worked hours in Medvind")
    r.add_argument("--from", dest="start", type=date.fromisoformat, default=first_of_last_month,
                   help="YYYY-MM-DD, default the 1st of last month")
    r.add_argument("--to", dest="end", type=date.fromisoformat, default=today, help="YYYY-MM-DD, default today")
    r.add_argument("--factor", default=reporter.FACTORS["other"], help="schablonfaktor for labs and the rest (default 1.8)")
    r.add_argument("--factor-ovning", default=reporter.FACTORS["övning"], help="schablonfaktor for övningar (default 2)")
    r.add_argument("--calendar", default="WORK", help="calendar to read (default WORK)")
    r.add_argument("--browser", default="auto", choices=BROWSERS, help="browser to log in to KTH with")
    r.add_argument("--setup", action="store_true", help="pick the Medvind placement again")
    r.add_argument("--dry-run", action="store_true", help="only show what would be reported")

    e = commands.add_parser("extra", help="add, list or delete extra work like grading")
    e.add_argument("action", nargs="?", default="add", choices=["add", "list", "delete"])

    args = parser.parse_args()
    prefs = reporter.load_json(PREFS)
    if not args.command:
        print("TA tools\n  1 Find sessions to teach\n  2 Report hours in Medvind\n  3 Add extra work (grading, ...)")
        choice = input("Which? (1-3, Enter to quit): ").strip()
        names = {"1": "find", "2": "report", "3": "extra"}
        if choice not in names:
            return
        args = parser.parse_args([names[choice]])
    try:
        if args.command == "find":
            find(args, prefs)
        elif args.command == "report":
            report(args)
        else:
            extra(args, prefs)
    except (LookupError, ValueError, RuntimeError) as error:
        sys.exit(str(error))
    except URLError as error:
        sys.exit(f"Couldn't reach TimeEdit ({error.reason})")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        # Ctrl-C, or the input ran out: quit quietly (Medvind's browser is closed on the way out)
        print()
