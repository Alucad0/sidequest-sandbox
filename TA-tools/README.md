# TA tools

One terminal program for TA work at KTH:

- **find:** labs and övningar on [TimeEdit](https://cloud.timeedit.net/kth/web/public01/) you can teach without missing your own courses, added to your **WORK** Google Calendar.
- **report:** the sessions in WORK, and extra work, reported as worked hours in Medvind (KTH-HR → Egenrapportering → Min arbetstid). Sessions you didn't work can be left out, and overtime added.
- **extra:** grading, or anything else that isn't a calendar session.

## Usage

Run it from this folder:

```bash
cd TA-tools
```

```bash
pip install -r requirements.txt
```

```bash
python ta_tools.py
```

From the repository root, `python TA-tools/ta_tools.py` works too.

That shows a menu. Or go straight to one part:

```bash
python ta_tools.py find
```

```bash
python ta_tools.py report --dry-run
```

```bash
python ta_tools.py extra
```

Add `--help` after any of them for its options.

## find

It asks for the courses you take, your TimeEdit link (optional) and the courses you teach, offering your answers from last time, then which activities you teach in each class. Or give it all at once:

```bash
python ta_tools.py find --taking SK1104 SF1672:CTFYS1,"grupp C" --teaching DD1310:COPEN+CMATD@datorlab DD1310:TINTE@datorlab/övning
```

| Spec | Meaning |
|---|---|
| `SK1104` | the whole course |
| `SF1672:CTFYS1,"grupp C"` | one class, and only group C (also matches `grupp A-D`) |
| `DD1310:COPEN+CMATD` | both COPEN and CMATD |
| `DD1310:COPEN DD1310:TINTE` | COPEN or TINTE |
| `DD1310:TINTE@datorlab/övning` | only those activities (without `@`: labs, datorlabs and övningar) |

```output
DD1310, Programming Techniques [COPEN+CMATD@datorlab or TINTE@datorlab/övning]
  Week 47
    ★ Wed 18 Nov 13:00-15:00  Datorlaboration Helklass (TINTE1)   already booked (maybe)
    ✗ Fri 20 Nov 10:00-11:00  Övning          grupp A-B (TINTE1)   clashes with WORK: DD1310-Övning 10:00
    1 Fri 20 Nov 11:00-12:00  Övning          grupp C-D (TINTE1)   in WORK at Fri 20 Nov 10:00-11:00, pick it to move it to this time
    2 Tue 24 Nov 10:00-12:00  Datorlaboration Helklass (TINTE1)

Which do you want in WORK? (e.g. 1 3 5-8, ?4 for maybe, all, Enter for none): 1 ?2
```

`★` is already in WORK at TimeEdit's time, `✗` clashes, and numbers can be picked. One that is in WORK at another time says so; picking it moves it to TimeEdit's time.

Picked sessions get the title `DD1310-Övning`, TimeEdit's time and room, and the group, class and teacher in the description. A `?` in front of a number (`?2`, `?5-8`, `?all`) adds it as a maybe, `? DD1310-Övning`, which isn't reported in Medvind until you remove the `?` in the calendar.

| Option | |
|---|---|
| `--taking`, `--teaching` | course specs, see above |
| `--link URL` | your personal TimeEdit link, counted as busy |
| `--from`, `--to` | dates, `YYYY-MM-DD` (default today to the end of the term) |
| `--buffer MIN` | minutes needed between sessions |
| `--free-only` | hide sessions that clash or are booked |
| `--calendar NAME` | calendar instead of `WORK` |
| `--dry-run` | show what would be added |
| `--no-calendar` | don't use Google Calendar |

## report

It reads WORK and your extra work, then opens Medvind in its own browser window, where you log in to KTH yourself (it never sees your password). The first time, you pick your Medvind placement; its time type, task and account are copied from your last shift there, so report one shift by hand first. Placements marked **RAPPORTERA EJ TID HÄR** are never used.

```output
    1 ✓ Wed 04 Nov  16:00-18:00  DD1310-Datorlaboration     -> 14:45-18:00 3.25 h  reported, approved 2026-12-07
    2   Thu 12 Nov  19:00-21:00  DD1310-Rättning (extra)    -> 19:00-21:00 2.00 h  DD1310-rättning, Vahid Mosavat, lab 3, 19-21, 2h*1=2h
    3 ✗ Thu 19 Nov  08:00-10:00  DD1310-Datorlaboration     -> 06:15-10:00 3.75 h  not reported: sjuk
    4   Fri 20 Nov  10:00-11:00  DD1310-Övning              -> 09:30-11:00 1.50 h  DD1310-övn, Emma Enström Kreitz, TINTE, 10-11, 0.75h*2=1.5h

What now?
  r 1 3 5-8   report these in Medvind (or r all)
  s 2         don't report these (asks why, removes reported ones from Medvind)
  u 2         report these after all
  o 4         add overtime to session 4
  Enter       quit
```

`✓` is reported, with whether your manager has approved it in Medvind yet. `✗` is not reported, with the reason after it: the one you gave with `s`, or why it can't be (e.g. Medvind says `Låst, period (delvis) attesterad` when the period is already approved). Sessions not worked yet have no mark.

- **r:** reports them. It shows the shifts and total hours and asks before saving anything.
- **s:** for a session you didn't work (sick, someone else took it). It asks for an optional reason and is left out from then on, kept in `skipped.json`. On one that's already reported, it first asks to remove the shift from Medvind, which works until the period is locked (approved).
- **u:** reports a left-out session after all. It plans it and asks before saving, like **r**.
- **o:** overtime at a session: the minutes, before or after it, the factor (default 1) and a note. It's added as extra work (`DD1310-Förlängd labb` or `Förlängd övning`) with the session's teacher. It can be reported after the session already is: it's reported as its own shift, moved past the session's shift if that's still running, e.g. 17:00–17:30 after a lab reported as 13:45–17:00.

| Option | |
|---|---|
| `--from`, `--to` | dates, `YYYY-MM-DD` (default the 1st of last month to today) |
| `--dry-run` | only show what would be reported |
| `--factor`, `--factor-ovning` | schablonfaktor for labs (1.8) and övningar (2) |
| `--calendar` | calendar to read (default `WORK`) |
| `--browser` | `auto`, `firefox`, `chrome`, `msedge` or `chromium` |
| `--setup` | pick the Medvind placement again |

### How hours are counted

1. **Worked time:** sessions start a quarter past, so 10–12 is 1.75 h. Sessions at 8:00 start on the hour, so 8–10 is 2 h. Extra work counts the time you enter.
2. **Times the schablonfaktor:** 2 for övningar, 1.8 for labs and the rest, and the factor you give extra work.
3. **Rounded UP** to the nearest 15 minutes.

| Work | Calculation | Reported |
|---|---|---|
| lab 8–10 | 2h × 1.8 = 3.6h, up to 3.75h | 06:15–10:00 |
| övning 13–14 | 0.75h × 2 = 1.5h | 12:30–14:00 |
| grading 19–21, factor 1 | 2h × 1 = 2h | 19:00–21:00 |

The shift ends when the work ends. If that time is already taken in Medvind, by planning on any placement or another shift, it's moved later to the first free quarter hour. The comment in Medvind shows the course, the teacher, the class or your note, the time and the calculation.

Nothing is reported twice: what's reported is kept in `reported.json`, and a shift you reported by hand during the work is left alone.

## extra

`python ta_tools.py extra` asks for the date, time, course, what it was (Rättning, Förlängd labb, Annat or your own), the factor (default 1), a note and the teacher. It shows up under `report`.

`extra list` lists your extra work, and `extra delete` deletes what isn't reported yet. For overtime at a session, use `o` in `report` instead; it fills in the time, course and teacher for you.

## Google Calendar setup

1. In [Google Cloud Console](https://console.cloud.google.com/), make a project, enable the **Google Calendar API**, and under **Google Auth Platform** set up an **External** app with your Google account as **test user**.
2. Create a **Desktop app** client and save its JSON here as `credentials.json`.
3. On the first run, sign in in the browser and click **Continue** past the "unverified app" warning.

While the app is in **Testing**, Google asks you to sign in again about once a week. Under **Google Auth Platform → Audience**, **Publish app** to stop that.

If Google says "Something went wrong" in Firefox, copy the sign-in link from the terminal into Chrome or Edge.

## Browser for Medvind

`auto` uses your default browser, then Chrome, Edge or Playwright's Chromium. Chrome and Edge work as they are. Firefox needs Playwright's own copy, installed once:

```bash
python -m playwright install firefox
```

Your KTH login is kept for a while, so runs close together don't ask again.

`credentials.json`, `token.json`, `settings.json`, `reported.json`, `extras.json`, `skipped.json`, `prefs.json` and `browser-profile/` are personal and gitignored.
