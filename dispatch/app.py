"""FastAPI app: request webhook, manager queue, manual assignment, reconciliation.

Run:  uvicorn dispatch.app:app --reload
Docs: http://127.0.0.1:8000/docs     Manager screen: http://127.0.0.1:8000/manager
"""
from __future__ import annotations

import html
import json
import os
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import db, router

@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    # Hosted demo: Render wipes the database on every restart, so refill it from the mock day.
    preload = os.environ.get("DISPATCH_PRELOAD")
    if preload:
        conn = db.connect()
        try:
            if conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0:
                for r in json.loads(Path(preload).read_text(encoding="utf-8")):
                    router.route_request(conn, r, today=_today())
        finally:
            conn.close()
    yield


app = FastAPI(title="Field Dispatch Router", lifespan=lifespan)


def _today() -> date:
    # DISPATCH_TODAY lets the demo data (2026-12-09) keep working on any real date.
    v = os.environ.get("DISPATCH_TODAY")
    return date.fromisoformat(v) if v else date.today()


class RepairRequest(BaseModel):
    # All optional on purpose: a bad web form must still be recorded (as REJECTED), not bounced with a 422.
    request_id: str | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    issue_type: str | None = None
    zip: str | None = None
    requested_date: str | None = None
    requested_slot: str | None = None


class ManagerAssign(BaseModel):
    technician_id: int
    slot: str | None = None
    note: str | None = None


@app.post("/webhook/repair-requests")
def receive_request(req: RepairRequest):
    conn = db.connect()
    try:
        return router.route_request(conn, req.model_dump(), today=_today())
    finally:
        conn.close()


@app.get("/jobs")
def list_jobs(status: str | None = None):
    conn = db.connect()
    try:
        sql = ("SELECT j.*, t.name AS technician_name FROM jobs j "
               "LEFT JOIN technicians t ON t.id = j.assigned_tech_id")
        rows = (conn.execute(sql + " WHERE j.status = ? ORDER BY j.id", (status.upper(),))
                if status else conn.execute(sql + " ORDER BY j.id"))
        return [dict(r) for r in rows]
    finally:
        conn.close()


@app.get("/jobs/{job_id}")
def get_job(job_id: int):
    conn = db.connect()
    try:
        job = router.get_job(conn, job_id)
        if not job:
            raise HTTPException(404, "job not found")
        job["events"] = [dict(r) for r in conn.execute(
            "SELECT event, detail, created_at FROM job_events WHERE job_id = ? ORDER BY id", (job_id,))]
        return job
    finally:
        conn.close()


@app.get("/manager/queue")
def manager_queue():
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute(
            """SELECT j.id, j.request_id, j.customer_name, j.customer_phone, j.issue_type, j.zip,
                      j.requested_date, j.requested_slot, j.reason, a.created_at AS alerted_at
               FROM jobs j JOIN manager_alerts a ON a.job_id = j.id
               WHERE j.status = 'UNASSIGNED' AND a.resolved_at IS NULL ORDER BY a.created_at""")]
    finally:
        conn.close()


@app.get("/technicians/{tech_id}/free-slots")
def free_slots(tech_id: int):
    conn = db.connect()
    try:
        return [dict(r) for r in conn.execute(
            """SELECT v.work_date, v.slot FROM technician_availability v
               WHERE v.technician_id = ? AND NOT EXISTS (
                 SELECT 1 FROM assignments a WHERE a.technician_id = v.technician_id
                   AND a.work_date = v.work_date AND a.slot = v.slot)
               ORDER BY v.work_date, v.slot""", (tech_id,))]
    finally:
        conn.close()


@app.post("/jobs/{job_id}/assign")
def assign(job_id: int, body: ManagerAssign):
    conn = db.connect()
    try:
        return router.manager_assign(conn, job_id, body.technician_id, body.slot, body.note)
    except router.RoutingError as e:
        raise HTTPException(409, str(e))
    finally:
        conn.close()


class Release(BaseModel):
    reason: str


class Availability(BaseModel):
    work_date: str
    slot: str | None = None      # omit = whole day
    available: bool


@app.post("/jobs/{job_id}/release")
def release(job_id: int, body: Release):
    conn = db.connect()
    try:
        return router.release_job(conn, job_id, body.reason)
    except router.RoutingError as e:
        raise HTTPException(409, str(e))
    finally:
        conn.close()


@app.post("/technicians/{tech_id}/availability")
def availability(tech_id: int, body: Availability):
    conn = db.connect()
    try:
        return router.set_availability(conn, tech_id, body.work_date, body.slot, body.available)
    except router.RoutingError as e:
        raise HTTPException(409, str(e))
    finally:
        conn.close()


@app.post("/technicians/{tech_id}/skills/{skill}")
def add_skill(tech_id: int, skill: str):
    if skill not in router.KNOWN_ISSUES:
        raise HTTPException(400, f"unknown skill '{skill}'")
    conn = db.connect()
    try:
        conn.execute("INSERT OR IGNORE INTO technician_skills VALUES (?,?)", (tech_id, skill))
        return [r[0] for r in conn.execute(
            "SELECT skill FROM technician_skills WHERE technician_id=? ORDER BY skill", (tech_id,))]
    finally:
        conn.close()


@app.get("/reconciliation")
def reconcile():
    conn = db.connect()
    try:
        return router.reconciliation(conn)
    finally:
        conn.close()


NAV = ("<nav style='background:#1d1a22;padding:10px 24px;margin:-24px -24px 24px'>"
       + " ".join(f"<a href='{h}' style='color:#fff;margin-right:18px;text-decoration:none'>{t}</a>"
                  for h, t in [("/", "<b>Field Dispatch Router</b>"), ("/manager", "Manager screen"),
                               ("/view/jobs", "Jobs"), ("/view/reconciliation", "Reconciliation"),
                               ("/docs", "API docs")])
       + "</nav>")


@app.get("/", response_class=HTMLResponse)
def home():
    conn = db.connect()
    try:
        r = router.reconciliation(conn)
    finally:
        conn.close()
    return f"""<!doctype html><html><head><meta charset=utf-8><title>Field Dispatch Router</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;color:#1d1a22}}li{{margin:6px 0}}</style></head><body>{NAV}
<h1>Field Dispatch Router</h1>
<p>Repair requests arrive on <code>POST /webhook/repair-requests</code>. The router matches skill, ranks by ZIP
distance and books a free slot. Anything it cannot place goes to the manager with a reason.</p>
<p><b>Today so far:</b> {r['received']} received, {r['assigned']} assigned, {r['unassigned']} waiting for the manager,
{r['merged']} merged, {r['rejected']} rejected.</p>
<ul>
<li><a href="/manager">Manager screen</a>: jobs that need an owner, slot changes to confirm, free technicians</li>
<li><a href="/view/jobs">All jobs</a>, or <a href="/view/jobs?status=UNASSIGNED">only unassigned</a></li>
<li><a href="/view/reconciliation">Reconciliation</a>: counts, balance and double-booking check</li>
<li>Raw JSON for scripts: <a href="/jobs">/jobs</a>, <a href="/reconciliation">/reconciliation</a></li>
<li><a href="/docs">API docs</a>: try every endpoint from the browser</li>
</ul></body></html>"""


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html><head><meta charset=utf-8><title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;color:#1d1a22}}
table{{border-collapse:collapse;width:100%;margin-bottom:24px}}td,th{{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f4f1f6}}</style></head><body>{NAV}<h1>{title}</h1>{body}</body></html>"""


def _table(rows: list[dict], cols: list[str]) -> str:
    head = "".join(f"<th>{c}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(str(r.get(c) if r.get(c) is not None else ''))}</td>"
                                    for c in cols) + "</tr>" for r in rows)
    return f"<table><tr>{head}</tr>{body or f'<tr><td colspan={len(cols)}>None.</td></tr>'}</table>"


@app.get("/view/jobs", response_class=HTMLResponse)
def jobs_page(status: str | None = None):
    rows = list_jobs(status)
    filters = " · ".join(f"<a href='/view/jobs{q}'>{t}</a>" for q, t in
                         [("", "All"), ("?status=ASSIGNED", "Assigned"), ("?status=UNASSIGNED", "Unassigned"),
                          ("?status=MERGED", "Merged"), ("?status=REJECTED", "Rejected")])
    return _page(f"Jobs: {html.escape(status.upper()) if status else 'all'} ({len(rows)})",
                 f"<p>{filters}</p>" + _table(rows, ["id", "request_id", "status", "issue_type", "zip",
                                                     "requested_slot", "assigned_slot", "technician_name",
                                                     "customer_name", "reason"]))


@app.get("/view/reconciliation", response_class=HTMLResponse)
def reconciliation_page():
    conn = db.connect()
    try:
        r = router.reconciliation(conn)
    finally:
        conn.close()
    counts = [{"outcome": k, "count": r[k]} for k in
              ["received", "assigned", "unassigned", "merged", "rejected", "assigned_by_router",
               "assigned_by_manager", "double_bookings", "open_alerts"]]
    check = r["assigned"] + r["unassigned"] + r["merged"] + r["rejected"]
    return _page("Reconciliation",
                 f"<p><b>{r['received']} received = {r['assigned']} assigned + {r['unassigned']} unassigned + "
                 f"{r['merged']} merged + {r['rejected']} rejected = {check}</b> "
                 f"({'balanced' if r['balanced'] else 'NOT balanced'})</p>"
                 + _table(counts, ["outcome", "count"]) + "<h2>Merged duplicates</h2>"
                 + _table(r["merged_links"], ["merged_job_id", "request_id", "survivor_job_id",
                                              "survivor_request_id"]))


@app.get("/manager", response_class=HTMLResponse)
def manager_screen():
    """Plain screen the manager keeps open: what needs an owner, and the day's counts."""
    conn = db.connect()
    try:
        r = router.reconciliation(conn)
        queue = manager_queue()
        techs = conn.execute(
            """SELECT t.id, t.name, t.home_zip, GROUP_CONCAT(DISTINCT s.skill) AS skills,
                      (SELECT GROUP_CONCAT(v.slot) FROM technician_availability v
                        WHERE v.technician_id = t.id AND NOT EXISTS (SELECT 1 FROM assignments a
                          WHERE a.technician_id=t.id AND a.work_date=v.work_date AND a.slot=v.slot)) AS free
               FROM technicians t JOIN technician_skills s ON s.technician_id = t.id
               GROUP BY t.id ORDER BY t.id""").fetchall()
        moved_rows = conn.execute(
            """SELECT j.id, j.customer_name, j.customer_phone, j.requested_slot, j.assigned_slot,
                      t.name AS technician_name
               FROM jobs j JOIN technicians t ON t.id = j.assigned_tech_id
               WHERE j.status = 'ASSIGNED' AND j.assigned_slot <> j.requested_slot
               ORDER BY j.id""").fetchall()
    finally:
        conn.close()
    e = html.escape
    rows = "".join(
        f"<tr><td>{q['id']}</td><td>{e(q['issue_type'] or '')}</td><td>{e(q['zip'] or '')}</td>"
        f"<td>{e(q['requested_date'] or '')} {e(q['requested_slot'] or '')}</td>"
        f"<td>{e(q['customer_name'] or '')}<br><small>{e(q['customer_phone'] or '')}</small></td>"
        f"<td>{e(q['reason'] or '')}</td><td><small>{e(q['alerted_at'])}</small></td>"
        f"<td><input size=3 placeholder='tech' id=t{q['id']}> <select id=s{q['id']}>"
        f"<option value=''>same slot</option><option>09-11</option><option>11-13</option>"
        f"<option>14-16</option><option>16-18</option></select> "
        f"<button onclick='assign({q['id']})'>Assign</button></td></tr>"
        for q in queue) or "<tr><td colspan=8>Nothing waiting. The router has every job covered.</td></tr>"
    moved = "".join(
        f"<tr><td>{m['id']}</td><td>{e(m['customer_name'] or '')}<br><small>{e(m['customer_phone'] or '')}"
        f"</small></td><td>{e(m['requested_slot'])}</td><td><b>{e(m['assigned_slot'])}</b></td>"
        f"<td>{e(m['technician_name'] or '')}</td><td><button onclick='release({m['id']})'>Customer refused: release</button></td></tr>"
        for m in moved_rows) or "<tr><td colspan=6>None.</td></tr>"
    trows = "".join(
        f"<tr><td>{t['id']}</td><td>{e(t['name'])}</td><td>{t['home_zip']}</td>"
        f"<td>{e(t['skills'])}</td><td>{e(t['free'] or 'fully booked / off')}</td></tr>" for t in techs)
    ok = "ok" if r["balanced"] and r["double_bookings"] == 0 else "bad"
    return f"""<!doctype html><html><head><meta charset=utf-8><title>Dispatch: manager</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;color:#1d1a22}}
table{{border-collapse:collapse;width:100%;margin-bottom:24px}}td,th{{border-bottom:1px solid #ddd;padding:6px 8px;text-align:left;vertical-align:top}}
th{{background:#f4f1f6}}.cards{{display:flex;gap:12px;margin:12px 0 24px}}.c{{border:1px solid #ccc;border-radius:8px;padding:10px 16px}}
.c b{{display:block;font-size:26px}}.alert b{{color:#b3261e}}.ok{{color:#1e7d32}}.bad{{color:#b3261e}}</style></head><body>{NAV}
<h1>Jobs that need an owner ({len(queue)})</h1>
<p>Pick a technician from the table at the bottom, type their ID and press Assign. The system refuses a technician who is off or already booked in that slot.</p>
<p id=msg></p>
<table><tr><th>Job</th><th>Issue</th><th>ZIP</th><th>When</th><th>Customer</th><th>Why the router stopped</th><th>Alerted</th><th>Assign</th></tr>{rows}</table>
<h2>Booked in a different slot: call the customer to confirm ({len(moved_rows)})</h2>
<table><tr><th>Job</th><th>Customer</th><th>Asked for</th><th>Booked</th><th>Technician</th><th></th></tr>{moved}</table>
<script>
async function assign(id){{
  const tech=document.getElementById('t'+id).value, slot=document.getElementById('s'+id).value;
  const r=await fetch('/jobs/'+id+'/assign',{{method:'POST',headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{technician_id:Number(tech),slot:slot||null}})}});
  const j=await r.json();
  if(r.ok) location.reload(); else document.getElementById('msg').innerHTML='<b class=bad>Not assigned: '+(j.detail||'error')+'</b>';
}}
async function release(id){{
  await fetch('/jobs/'+id+'/release',{{method:'POST',headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{reason:'customer refused the new time'}})}});
  location.reload();
}}
</script>
<h2>Today's counts</h2><div class=cards>
<div class=c><b>{r['received']}</b>received</div><div class=c><b>{r['assigned']}</b>assigned
<small>({r['assigned_by_router']} router, {r['assigned_by_manager']} manager)</small></div>
<div class="c alert"><b>{r['unassigned']}</b>unassigned</div><div class=c><b>{r['merged']}</b>merged</div>
<div class=c><b>{r['rejected']}</b>rejected</div>
<div class=c><b class={ok}>{'balanced' if r['balanced'] else 'NOT balanced'}</b>{r['double_bookings']} double bookings</div></div>
<h2>Technicians and free slots</h2><table><tr><th>ID</th><th>Name</th><th>ZIP</th><th>Skills</th><th>Free slots</th></tr>{trows}</table>
</body></html>"""
