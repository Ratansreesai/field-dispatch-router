# Field Dispatch Router (Simpo.ai FDE assignment, Option 2)

**Pilot Pack:** [docs/Pilot_Pack.pdf](docs/Pilot_Pack.pdf)

An appliance repair business gets about 50 web requests a day. Today a manager reads each one, checks a Google Sheet of skills, looks at 10 calendars, and phones a technician. By then another job may already have taken the slot.

This service takes the web request, picks a qualified and free technician automatically, and **puts every job it cannot place in front of the manager with a plain reason**. A technician can never be double-booked: the database refuses it.

```
web form ──POST /webhook/repair-requests──►  validate ─► duplicate? ─► match skill + slot + ZIP ─► ASSIGNED
                                                │             │                  │
                                                ▼             ▼                  ▼ nobody fits
                                            REJECTED        MERGED          UNASSIGNED + manager alert
                                          (reason)   (linked to survivor)   (reason) ─► /manager screen ─► manager assigns
```

Every request ends in exactly **one** of four statuses, so the day always balances:
`received = ASSIGNED + UNASSIGNED + MERGED + REJECTED`.

---

## Run it (Python 3.11+)

```powershell
pip install -r requirements.txt
python -m pytest -v                       # 24 tests
python -m scripts.simulate_day            # replay a mock day of 51 requests, print every outcome + counts
python -m scripts.show_sql                # run sql/reconciliation.sql against the database
```

Run the API and the manager screen:

```powershell
$env:DISPATCH_TODAY = "2026-12-08"        # demo data is for 2026-12-09; this keeps it "tomorrow" on any real date
python -m uvicorn dispatch.app:app --port 8000
```

**Hosted demo:** `render.yaml` deploys this repo to Render's free plan (Dashboard → New → Blueprint → this repo). The free plan sleeps when idle (first visit takes about 30 s), and its database is wiped on every restart, so `DISPATCH_PRELOAD` reloads the 51-request mock day each time it starts (33 assigned, 10 waiting for the manager, 4 merged, 4 rejected).

| URL | What it is |
|---|---|
| `GET /` | Home page: today's counts and links to every screen (a nav bar is on every HTML page) |
| `GET /view/jobs?status=`, `GET /view/reconciliation` | Readable HTML versions of the jobs list and reconciliation |
| `POST /webhook/repair-requests` | The webhook the web form calls |
| `GET /manager` | Manager screen: jobs needing an owner, slot changes to confirm, counts, free slots, Assign button |
| `GET /manager/queue` | Same queue as JSON |
| `POST /jobs/{id}/assign` `{"technician_id": 4, "slot": "11-13"}` | Manager takes over a job |
| `POST /jobs/{id}/release` `{"reason": "..."}` | Undo a booking (customer refused the new time, technician sick); job returns to the manager queue |
| `POST /technicians/{id}/availability` `{"work_date": "2026-12-09", "available": false}` | Mark a technician off for a slot or whole day (refused if they still hold a job there) |
| `POST /technicians/{id}/skills/{skill}` | Record a new skill |
| `GET /jobs?status=UNASSIGNED`, `GET /jobs/{id}` | Jobs, with the audit trail of each decision |
| `GET /technicians/{id}/free-slots` | Who is free when |
| `GET /reconciliation` | Outcome counts, balance check, double-booking check, merge links |
| `GET /docs` | Interactive API page (Swagger) |

Demo requests (server running):

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/webhook/repair-requests -ContentType application/json -InFile sample_data\demo_normal.json
Invoke-RestMethod -Method Post http://127.0.0.1:8000/webhook/repair-requests -ContentType application/json -InFile sample_data\demo_no_match.json
python -m scripts.race_demo               # two requests for the same technician + slot, sent at the same instant
```

## Repository layout

```
sql/schema.sql            tables, constraints (UNIQUE(technician, date, slot) = no double booking)
sql/seed.sql              10 mock technicians: skills, home ZIP, availability for 2026-12-09
sql/reconciliation.sql    the proof queries: counts, merge links, manager queue, double bookings
dispatch/router.py        routing rules, tie-break, manager takeover, reconciliation
dispatch/app.py           FastAPI webhook + manager screen
dispatch/db.py            SQLite connection / init
scripts/generate_requests.py   builds the mock day (seeded, reproducible)
scripts/simulate_day.py        replays the day and prints every outcome
scripts/race_demo.py           two simultaneous HTTP requests for one technician
scripts/show_sql.py            prints sql/reconciliation.sql results
sample_data/              requests_2026-12-09.json (51 requests), demo_*.json, simulation_output.txt
tests/test_router.py      24 tests
docs/Pilot_Pack.pdf       two-page Pilot Pack (workflow, metric, frontline guide)
render.yaml               Render blueprint for the hosted demo
```

## Routing rules

1. **Replay**: same `request_id` again → returns the existing job, creates nothing (web forms retry).
2. **Reject**: bad ZIP, unknown appliance, no 10-digit phone, past date, bad slot, no request id → `REJECTED` with the reason.
3. **Merge**: same phone + appliance + date as an open job → `MERGED`, with `merged_into_job_id` pointing at the surviving job. Phone numbers are normalised first, so `+91 98765 43210` and `9876543210` match.
4. **Match**: the technician has the skill, works that day, has the slot free, and lives within 60 ZIP units.
5. **Rank (tie-break)**, in this order:
   1. the customer's preferred 2-hour slot, then the nearest other slot that day (flagged **CALL CUSTOMER TO CONFIRM**)
   2. smallest ZIP distance
   3. fewest jobs already booked that day (spreads the work)
   4. lowest technician ID, so the same input always gives the same answer, which matters for tests and for staff trust
6. **Hand-off**: nobody fits → `UNASSIGNED`, plus a `manager_alerts` row whose reason the manager can act on: "No technician has the 'water_heater' skill", "All 'ac' technicians are fully booked on 2026-12-09", or "Nearest free 'oven' technician is 129 ZIP units away (limit 60)".
7. **Manager takeover**: the manager may override skill and distance, since they know things the router does not. The manager may **not** book someone who is off, or double-book someone. Both are refused with a reason.

**ZIP proximity** is `|request ZIP − technician home ZIP|` on 6-digit numbers. That's a deliberate mock-data simplification. A pilot would swap it for ZIP-centroid distance or drive time, changing only `CANDIDATES_SQL`.

## Results: the mock day (`python -m scripts.simulate_day`)

| Outcome | Count | Notes |
|---|---|---|
| Received | **51** | 40 ordinary + 4 re-submissions + 3 hard cases + 4 broken payloads |
| Assigned | **33** | 27 in the preferred slot, 6 moved to another slot (customer must confirm) |
| Unassigned → manager | **10** | 4 AC (demand peak, only 2 AC technicians working), 2 water heater (nobody has the skill), 1 microwave (fully booked), 3 too far for any free technician (incl. 1 outside the service area) |
| Merged | **4** | each linked to its survivor (see `simulation_output.txt`) |
| Rejected | **4** | bad ZIP, "television", empty phone, past date |
| **Balance** | 33 + 10 + 4 + 4 = **51** ✔ | double bookings: **0** |

Full per-request trace: [`sample_data/simulation_output.txt`](sample_data/simulation_output.txt).

### Two requests competing for one technician
`tests/test_router.py::test_two_simultaneous_requests_for_one_technician` books everything except Esha's 14–16 slot. Two threads with separate DB connections are then released by a barrier at the same instant, both asking for a microwave repair at 14–16. Result: one `ASSIGNED` to Esha at 14–16, the other `UNASSIGNED` ("All 'microwave' technicians are fully booked"), and exactly one row in `assignments`. The test passed 20 of 20 repeated runs.

Over HTTP on a fresh database (`scripts/race_demo.py`), the loser isn't dropped. It goes to the next free slot and is flagged for a confirmation call:
```
DEMO-003: ASSIGNED  tech=Esha Iyer   slot=14-16  Skill match, 48 ZIP units away, 0 job(s) already today
DEMO-004: ASSIGNED  tech=Jaya Kumar  slot=11-13  Preferred slot 14-16 full; booked 11-13 instead. CALL CUSTOMER TO CONFIRM. ...
```

---

# Engineering & AI Log

## Tools used
| Tool | Job |
|---|---|
| Claude Code (Claude Opus) | Pair programmer: drafted schema, router, FastAPI app, tests, data generator; ran tests and the server |
| Python 3.13, FastAPI, Uvicorn | Webhook API and manager screen |
| SQLite (stdlib `sqlite3`) | Storage; zero-install for reviewers, real constraints and transactions |
| pytest + FastAPI `TestClient` | Unit, concurrency and end-to-end HTTP tests |
| PowerShell `Invoke-RestMethod`, Swagger `/docs` | Manual API testing |
| Claude's built-in browser | Clicking through the manager screen (refused assignment, then valid one) |

## AI contributions (what the AI actually generated)
- **SQL**: all of `schema.sql`, `seed.sql`, `reconciliation.sql`, and the ranking query `CANDIDATES_SQL`, including the `CASE` expression that turns slot names into a "slot gap".
- **Boilerplate**: FastAPI endpoints, Pydantic models, the HTML/JS of the manager screen, `show_sql.py` table printer.
- **Regex**: phone normalisation `re.sub(r"\D", "", phone)[-10:]` and ZIP check `^\d{6}$`.
- **Tests**: the 23 pytest cases, including the thread + `Barrier` race test.
- **Mock data**: `generate_requests.py` (seeded random day with injected duplicates and broken payloads).

Decided by me, not the AI: the four-status model and "one final outcome per request" rule, putting the double-booking guard in the database, the tie-break order (customer's slot before distance), letting the manager override skill but never availability, and treating a moved slot as assigned-but-must-call rather than unassigned.

## Rejected code
The first ranking query the AI wrote only looked at the customer's exact slot:

```sql
JOIN technician_availability v ON v.technician_id = t.id AND v.work_date = :d AND v.slot = :slot
...
ORDER BY distance ASC, jobs_today ASC, t.id ASC
```

It was correct but useless in practice. On the mock day it sent **27 of 51** requests to the manager, most with "All 'washer' technicians are already booked for 16-18" while the same technicians were free at 11–13. The manager would be back to phoning everyone. I replaced it with a query over every free slot that day, ranked by distance from the preferred slot first. A changed slot is flagged "CALL CUSTOMER TO CONFIRM" and listed separately on the manager screen. Unassigned dropped to 10, and every one of those genuinely needs a human. Test: `test_full_preferred_slot_books_nearest_other_slot_and_flags_call`.

## Design decision
- **Double-booking guard in SQL, not Python.** `assignments` has `UNIQUE(technician_id, work_date, slot)`. Even a buggy code path or a manager click cannot double-book (`test_database_refuses_double_booking_even_if_code_tries`). The alternative was a `booked` flag on an availability row that the code checks and then sets. That is check-then-act, the exact race the manager has today.
- **One `jobs` row per request with a status, instead of separate tables per outcome.** Reconciliation becomes one `GROUP BY`, and a merged row can point at its survivor with a foreign key. The alternative was to drop duplicates and rejects before they reach the database, but then the day would not balance against what the web form sent.
- **SQLite over Postgres.** A reviewer runs it with zero setup. The SQL is standard apart from the `PRAGMA` lines; on Postgres, `BEGIN IMMEDIATE` becomes `SELECT … FOR UPDATE` or a serialisable transaction.
- **Python/FastAPI over Spring Boot.** The machine had Java 8 and no Maven. Python was ready immediately, so the time went into the workflow instead of setup.

## Hardest bug
**Symptom:** with a plain `BEGIN`, firing two requests at once for the last free slot did not give "one assigned, one unassigned". One request simply **vanished**:

```
>       assert statuses == ["ASSIGNED", "UNASSIGNED"]
E       AssertionError: assert ['ASSIGNED'] == ['ASSIGNED', 'UNASSIGNED']
  sqlite3.OperationalError: database is locked
FAILED tests/test_router.py::test_two_simultaneous_requests_for_one_technician
```

**Cause:** SQLite's default `BEGIN` is deferred. Both transactions took a *read* lock, and both saw Esha free. The first upgraded to a write lock and committed. The second could not upgrade while holding its stale read snapshot, so SQLite failed it immediately with `database is locked`. The busy timeout does not help in that case. In production that is a customer whose form returns HTTP 500 and whose job is never recorded: worse than a double booking, because nobody knows it existed.

**Fix:** `conn.execute("BEGIN IMMEDIATE")` at the start of `route_request` and `manager_assign`. The write lock is taken *before* reading availability, so the second request waits its turn (`busy_timeout = 30 s`), then sees the slot is taken and goes to the manager. The `UNIQUE` constraint stays as a second line of defence, with a `SAVEPOINT` per candidate so a constraint hit tries the next technician instead of failing the request.

**Verified by:** `test_two_simultaneous_requests_for_one_technician`, which fails on `BEGIN` and passes on `BEGIN IMMEDIATE` (re-run 20 times, 20/20). At ~50 requests a day, serialising writes costs nothing.

## Testing summary
`python -m pytest -v` → **24 passed**: nearest-technician choice, both tie-break levels, no-skill and out-of-area hand-off with alert, slot fallback, simultaneous requests (threads), DB-level double-book refusal, merge with survivor link and phone normalisation, 6 rejection reasons, replay idempotency, leading-zero ZIP kept as text, manager assign, manager blocked by double booking or leave, release back to the queue, sick technician (cannot be marked off while holding a job, then skipped by the router), the full 51-request day balancing, the HTTP flow end to end, and the hosted demo preloading the mock day once.

## Data and privacy
All names, phone numbers and ZIP codes are invented. No real business data was used.
