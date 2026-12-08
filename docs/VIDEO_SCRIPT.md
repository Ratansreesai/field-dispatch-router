# Three-minute video script (Loom / YouTube)

**Before recording**, open three things side by side: a PowerShell window in the repo folder, a browser at `http://127.0.0.1:8000/manager`, and `docs/Pilot_Pack.pdf`.

Start fresh in PowerShell:

```powershell
Remove-Item dispatch.db* -ErrorAction SilentlyContinue
$env:DISPATCH_TODAY = "2026-12-08"
python -m uvicorn dispatch.app:app --port 8000
```

Open a **second** PowerShell window in the same folder for the commands below.

---

### 0:00–0:30 · The problem
Show Pilot Pack page 1, the "Before" box.

> "An appliance repair shop gets about 50 web requests a day. The manager checks a Google Sheet for skills, looks through 10 calendars, and phones a technician. Often the slot is already gone. Requests wait around four hours, and nobody knows how many still have no owner. I built a router that assigns jobs automatically and only hands the manager the ones that need a person."

### 0:30–1:35 · A normal request, through to SQL

```powershell
Get-Content sample_data\demo_normal.json
Invoke-RestMethod -Method Post http://127.0.0.1:8000/webhook/repair-requests -ContentType application/json -InFile sample_data\demo_normal.json
```

> "A fridge repair at ZIP 560012, 9 to 11. Three technicians fix fridges. Bilal is 2 ZIP units away, so he gets it. The ranking is: the customer's slot first, then distance, then whoever has fewer jobs that day, then lowest ID, so the result is always the same."

```powershell
python -m scripts.race_demo
```

> "Now two customers ask for the same microwave technician at 14:00 at the same instant. One gets Esha at 14:00. The other is moved to Jaya at 11:00 and flagged 'call customer to confirm'. Nobody is double-booked. The database has a UNIQUE rule on technician, date and slot, and each request takes the write lock before it reads availability. That lock fixed my hardest bug, which is in the README."

### 1:35–2:30 · An exception, and what the manager does

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/webhook/repair-requests -ContentType application/json -InFile sample_data\demo_no_match.json
```

Switch to the browser and refresh `/manager`.

> "A water heater request. Nobody has that skill, so the router doesn't guess. The job is saved as Unassigned, the manager gets an alert, and the screen says why in plain words. The moved microwave job is listed too, so the manager knows to call that customer."

Type `6` and press **Assign**. Red message: *does not work*.

> "If I pick Farhan, who's on leave, the system refuses."

Type `4` and press **Assign**. The queue goes to 0.

> "Dev has fixed geysers before, so I give it to him. The alert closes and the counts update."

### 2:30–3:00 · Counts that prove it

Stop the server (Ctrl+C), then:

```powershell
python -m scripts.simulate_day | Select-Object -Last 14
python -m scripts.show_sql
```

> "Here's a full mock day of 51 requests, including duplicates, broken forms and an AC rush. 33 were assigned, 10 went to the manager, 4 duplicates were merged and each one is linked to its surviving job, and 4 were rejected with a reason. That's 33 + 10 + 4 + 4 = 51, nothing unaccounted for, and the double-booking query returns zero rows. The pilot metric is time to assign: assumed 4 hours today, target 5 minutes in 30 days, measured straight from these tables. 23 tests cover all of this."

---
**Tips:** zoom the terminal to about 130% before recording. Running `simulate_day` resets the database, which is why it comes last.
