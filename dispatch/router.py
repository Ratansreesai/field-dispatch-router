"""Routing rules for incoming repair requests.

Order of decisions for one request (each request ends in exactly one status):
  1. Replay of a request_id we already have  -> return the existing job (no new row)
  2. Invalid payload                         -> REJECTED   (reason = what is wrong)
  3. Same phone + issue + date as an open job -> MERGED     (merged_into_job_id = survivor)
  4. Best qualified, free technician         -> ASSIGNED (preferred slot, else nearest free slot that day)
  5. Nobody qualifies                        -> UNASSIGNED + manager alert

Matching:
  * technician has the skill for issue_type
  * technician works the requested date (technician_availability) in a slot not already booked
    (assignments has UNIQUE(tech, date, slot): the database itself refuses a double booking)
  * ZIP distance <= MAX_ZIP_DISTANCE

Ranking / tie-break (in this order):
  0. the customer's preferred slot, then the nearest other slot that day
  1. smallest ZIP distance  |zip - home_zip|   (mock proximity; see README)
  2. fewest jobs already booked that day      (spread the work)
  3. lowest technician id                      (deterministic, so tests and staff get the same answer every time)
"""
from __future__ import annotations

import re
import sqlite3
import uuid
from datetime import date

KNOWN_ISSUES = {
    "washer", "dryer", "refrigerator", "freezer", "dishwasher",
    "ac", "oven", "microwave", "water_heater",
}
SLOTS = {"09-11", "11-13", "14-16", "16-18"}  # 2-hour visit windows
MAX_ZIP_DISTANCE = 60
ZIP_RE = re.compile(r"^\d{6}$")


class RoutingError(Exception):
    pass


# ---------------------------------------------------------------- validation
def normalise(payload: dict) -> dict:
    """Trim / lowercase fields. Never invents data."""
    def s(key):
        v = payload.get(key)
        return v.strip() if isinstance(v, str) else v

    phone = s("customer_phone")
    issue = s("issue_type")
    slot = s("requested_slot")
    return {
        "request_id": s("request_id") or f"missing-id-{uuid.uuid4().hex[:8]}",
        "customer_name": s("customer_name"),
        "customer_phone": re.sub(r"\D", "", phone)[-10:] if isinstance(phone, str) else None,
        "issue_type": issue.lower().replace(" ", "_") if isinstance(issue, str) else None,
        "zip": s("zip"),
        "requested_date": s("requested_date"),
        "requested_slot": slot.replace(" ", "") if isinstance(slot, str) else None,
    }


def validate(req: dict, today: date | None = None) -> list[str]:
    problems = []
    today = today or date.today()
    if req["request_id"].startswith("missing-id-"):
        problems.append("missing request_id")
    if not req["customer_phone"] or len(req["customer_phone"]) != 10:
        problems.append("phone must have 10 digits")
    if not req["issue_type"]:
        problems.append("missing issue_type")
    elif req["issue_type"] not in KNOWN_ISSUES:
        problems.append(f"unknown issue_type '{req['issue_type']}' (we do not service this)")
    if not req["zip"] or not ZIP_RE.match(str(req["zip"])):
        problems.append(f"invalid ZIP '{req['zip']}' (need 6 digits)")
    try:
        d = date.fromisoformat(req["requested_date"] or "")
        if d < today:
            problems.append(f"requested_date {d} is in the past")
    except ValueError:
        problems.append(f"invalid requested_date '{req['requested_date']}' (need YYYY-MM-DD)")
    if req["requested_slot"] not in SLOTS:
        problems.append(f"invalid requested_slot '{req['requested_slot']}' (need one of 09-11, 11-13, 14-16, 16-18)")
    return problems


# ---------------------------------------------------------------- matching
# Every free (technician, slot) pair on the requested day that could do the job.
# slot_gap = how many 2-hour windows away from what the customer asked for (0 = their choice).
CANDIDATES_SQL = """
SELECT t.id, t.name, t.home_zip, v.slot,
       ABS((CASE v.slot WHEN '09-11' THEN 0 WHEN '11-13' THEN 1 WHEN '14-16' THEN 2 ELSE 3 END)
         - (CASE :slot  WHEN '09-11' THEN 0 WHEN '11-13' THEN 1 WHEN '14-16' THEN 2 ELSE 3 END)) AS slot_gap,
       ABS(CAST(t.home_zip AS INTEGER) - CAST(:zip AS INTEGER)) AS distance,
       (SELECT COUNT(*) FROM assignments a
         WHERE a.technician_id = t.id AND a.work_date = :d)      AS jobs_today
FROM technicians t
JOIN technician_skills s       ON s.technician_id = t.id AND s.skill = :issue
JOIN technician_availability v ON v.technician_id = t.id AND v.work_date = :d
WHERE t.active = 1
  AND NOT EXISTS (SELECT 1 FROM assignments a
                   WHERE a.technician_id = t.id AND a.work_date = :d AND a.slot = v.slot)
  AND ABS(CAST(t.home_zip AS INTEGER) - CAST(:zip AS INTEGER)) <= :maxd
ORDER BY slot_gap ASC, distance ASC, jobs_today ASC, t.id ASC, v.slot ASC
"""


def find_candidates(conn, issue, zip_code, d, slot):
    return conn.execute(CANDIDATES_SQL, {"zip": zip_code, "d": d, "slot": slot,
                                         "issue": issue, "maxd": MAX_ZIP_DISTANCE}).fetchall()


def explain_no_match(conn, issue, zip_code, d) -> str:
    """Plain-language reason a manager can act on (router already tried every slot that day)."""
    skilled = conn.execute("SELECT COUNT(*) FROM technician_skills WHERE skill = ?",
                           (issue,)).fetchone()[0]
    if skilled == 0:
        return f"No technician has the '{issue}' skill"
    working = conn.execute(
        """SELECT COUNT(*) FROM technician_skills s JOIN technician_availability v
             ON v.technician_id = s.technician_id
           WHERE s.skill = ? AND v.work_date = ?""", (issue, d)).fetchone()[0]
    if working == 0:
        return f"No '{issue}' technician works on {d}"
    free = conn.execute(
        """SELECT MIN(ABS(CAST(t.home_zip AS INTEGER) - CAST(? AS INTEGER)))
           FROM technicians t
           JOIN technician_skills s ON s.technician_id = t.id AND s.skill = ?
           JOIN technician_availability v ON v.technician_id = t.id AND v.work_date = ?
           WHERE NOT EXISTS (SELECT 1 FROM assignments a WHERE a.technician_id = t.id
                              AND a.work_date = v.work_date AND a.slot = v.slot)""",
        (zip_code, issue, d)).fetchone()[0]
    if free is None:
        return f"All '{issue}' technicians are fully booked on {d}"
    return (f"Nearest free '{issue}' technician is {free} ZIP units away "
            f"(limit {MAX_ZIP_DISTANCE})")

# ---------------------------------------------------------------- helpers
def _event(conn, job_id, request_id, event, detail=None):
    conn.execute("INSERT INTO job_events(job_id, request_id, event, detail) VALUES (?,?,?,?)",
                 (job_id, request_id, event, detail))


def get_job(conn, job_id: int) -> dict:
    row = conn.execute(
        """SELECT j.*, t.name AS technician_name FROM jobs j
           LEFT JOIN technicians t ON t.id = j.assigned_tech_id WHERE j.id = ?""",
        (job_id,)).fetchone()
    return dict(row) if row else None


def _insert_job(conn, req, status, **extra):
    cols = dict(req, status=status, **extra)
    keys = ",".join(cols)
    marks = ",".join("?" for _ in cols)
    cur = conn.execute(f"INSERT INTO jobs ({keys}) VALUES ({marks})", tuple(cols.values()))
    return cur.lastrowid


# ---------------------------------------------------------------- main entry
def route_request(conn: sqlite3.Connection, payload: dict, today: date | None = None) -> dict:
    """Route one web request. Runs in a single write transaction."""
    req = normalise(payload)

    conn.execute("BEGIN IMMEDIATE")  # serialise writers: no two requests read the same 'free' slot
    try:
        # 1. idempotent replay
        existing = conn.execute("SELECT id FROM jobs WHERE request_id = ?",
                                (req["request_id"],)).fetchone()
        if existing:
            _event(conn, existing["id"], req["request_id"], "REPLAY_IGNORED")
            conn.execute("COMMIT")
            return {"replayed": True, **get_job(conn, existing["id"])}

        # 2. validation
        problems = validate(req, today)
        if problems:
            reason = "; ".join(problems)
            job_id = _insert_job(conn, req, "REJECTED", reason=reason)
            _event(conn, job_id, req["request_id"], "REJECTED", reason)
            conn.execute("COMMIT")
            return get_job(conn, job_id)

        # 3. duplicate of an open job
        dupe = conn.execute(
            """SELECT id FROM jobs
               WHERE customer_phone = ? AND issue_type = ? AND requested_date = ?
                 AND status IN ('ASSIGNED','UNASSIGNED')
               ORDER BY id LIMIT 1""",
            (req["customer_phone"], req["issue_type"], req["requested_date"])).fetchone()
        if dupe:
            reason = f"Duplicate of job {dupe['id']} (same phone, issue and date)"
            job_id = _insert_job(conn, req, "MERGED", merged_into_job_id=dupe["id"], reason=reason)
            _event(conn, job_id, req["request_id"], "MERGED", reason)
            conn.execute("COMMIT")
            return get_job(conn, job_id)

        # 4. try candidates in rank order; UNIQUE(tech,date,slot) is the last line of defence
        d, slot = req["requested_date"], req["requested_slot"]
        candidates = find_candidates(conn, req["issue_type"], req["zip"], d, slot)
        for rank, c in enumerate(candidates, start=1):
            moved = c["slot"] != slot
            reason = (f"Skill match, {c['distance']} ZIP units away, "
                      f"{c['jobs_today']} job(s) already today")
            if moved:
                reason = (f"Preferred slot {slot} full; booked {c['slot']} instead. "
                          f"CALL CUSTOMER TO CONFIRM. " + reason)
            conn.execute("SAVEPOINT try_tech")
            try:
                job_id = _insert_job(conn, req, "ASSIGNED", assigned_tech_id=c["id"],
                                     assigned_slot=c["slot"], assigned_by="ROUTER", reason=reason)
                conn.execute("INSERT INTO assignments(job_id, technician_id, work_date, slot) "
                             "VALUES (?,?,?,?)", (job_id, c["id"], d, c["slot"]))
                conn.execute("RELEASE try_tech")
                _event(conn, job_id, req["request_id"], "ASSIGNED",
                       f"tech {c['id']} ({c['name']}) {c['slot']}, candidate {rank} of {len(candidates)}")
                conn.execute("COMMIT")
                return get_job(conn, job_id)
            except sqlite3.IntegrityError:
                conn.execute("ROLLBACK TO try_tech")
                conn.execute("RELEASE try_tech")
                _event(conn, None, req["request_id"], "SLOT_TAKEN", f"tech {c['id']} {c['slot']}")

        # 5. nobody qualifies -> manager
        reason = explain_no_match(conn, req["issue_type"], req["zip"], d)
        job_id = _insert_job(conn, req, "UNASSIGNED", reason=reason)
        conn.execute("INSERT INTO manager_alerts(job_id, message) VALUES (?,?)",
                     (job_id, f"Job {job_id} ({req['issue_type']}, ZIP {req['zip']}, {d} {slot}) "
                              f"needs an owner: {reason}"))
        _event(conn, job_id, req["request_id"], "UNASSIGNED", reason)
        conn.execute("COMMIT")
        return get_job(conn, job_id)
    except Exception:
        conn.execute("ROLLBACK")
        raise


def manager_assign(conn, job_id: int, technician_id: int, slot: str | None = None,
                   note: str | None = None) -> dict:
    """Manager takes over an UNASSIGNED job. Skill and distance may be overridden
    (the manager knows things the router does not), but double booking and
    working-hours are still enforced."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise RoutingError(f"Job {job_id} not found")
        if job["status"] != "UNASSIGNED":
            raise RoutingError(f"Job {job_id} is {job['status']}, only UNASSIGNED jobs can be assigned")
        slot = slot or job["requested_slot"]
        works = conn.execute(
            "SELECT 1 FROM technician_availability WHERE technician_id=? AND work_date=? AND slot=?",
            (technician_id, job["requested_date"], slot)).fetchone()
        if not works:
            raise RoutingError(f"Technician {technician_id} does not work "
                               f"{job['requested_date']} {slot}")
        try:
            conn.execute("INSERT INTO assignments(job_id, technician_id, work_date, slot) "
                         "VALUES (?,?,?,?)", (job_id, technician_id, job["requested_date"], slot))
        except sqlite3.IntegrityError:
            raise RoutingError(f"Technician {technician_id} is already booked "
                               f"{job['requested_date']} {slot}")
        reason = f"Assigned by manager (was: {job['reason']})" + (f". Note: {note}" if note else "")
        conn.execute(
            """UPDATE jobs SET status='ASSIGNED', assigned_tech_id=?, assigned_by='MANAGER',
                   assigned_slot=?, reason=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE id=?""", (technician_id, slot, reason, job_id))
        conn.execute("UPDATE manager_alerts SET resolved_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                     "WHERE job_id=? AND resolved_at IS NULL", (job_id,))
        _event(conn, job_id, job["request_id"], "MANAGER_ASSIGNED", f"tech {technician_id} {slot}")
        conn.execute("COMMIT")
        return get_job(conn, job_id)
    except Exception:
        conn.execute("ROLLBACK")
        raise


def release_job(conn, job_id: int, reason: str) -> dict:
    """Undo an ASSIGNED job (e.g. customer refused the moved slot, technician called in sick).
    The job goes back to UNASSIGNED with a fresh manager alert; it is never silently dropped."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job or job["status"] != "ASSIGNED":
            raise RoutingError(f"Job {job_id} is not ASSIGNED")
        conn.execute("DELETE FROM assignments WHERE job_id = ?", (job_id,))
        conn.execute(
            """UPDATE jobs SET status='UNASSIGNED', assigned_tech_id=NULL, assigned_slot=NULL,
                   assigned_by=NULL, reason=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE id=?""", (f"Released: {reason}", job_id))
        conn.execute("INSERT INTO manager_alerts(job_id, message) VALUES (?,?)",
                     (job_id, f"Job {job_id} released and needs an owner: {reason}"))
        _event(conn, job_id, job["request_id"], "RELEASED", reason)
        conn.execute("COMMIT")
        return get_job(conn, job_id)
    except Exception:
        conn.execute("ROLLBACK")
        raise


def set_availability(conn, technician_id: int, work_date: str, slot: str | None,
                     available: bool) -> list[dict]:
    """Mark a technician on/off for one slot or the whole day. Turning off a slot that
    already has a job is refused: release the job first so a customer is never orphaned."""
    slots = [slot] if slot else sorted(SLOTS)
    if any(s not in SLOTS for s in slots):
        raise RoutingError(f"invalid slot '{slot}'")
    conn.execute("BEGIN IMMEDIATE")
    try:
        for s in slots:
            if available:
                conn.execute("INSERT OR IGNORE INTO technician_availability VALUES (?,?,?)",
                             (technician_id, work_date, s))
            else:
                booked = conn.execute(
                    "SELECT job_id FROM assignments WHERE technician_id=? AND work_date=? AND slot=?",
                    (technician_id, work_date, s)).fetchone()
                if booked:
                    raise RoutingError(f"Technician {technician_id} has job {booked['job_id']} at "
                                       f"{work_date} {s}; release it first")
                conn.execute("DELETE FROM technician_availability "
                             "WHERE technician_id=? AND work_date=? AND slot=?",
                             (technician_id, work_date, s))
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    return [dict(r) for r in conn.execute(
        "SELECT work_date, slot FROM technician_availability WHERE technician_id=? AND work_date=? "
        "ORDER BY slot", (technician_id, work_date))]


def reconciliation(conn) -> dict:
    row = conn.execute(
        """SELECT COUNT(*) AS received,
                  COALESCE(SUM(status='ASSIGNED'),0)   AS assigned,
                  COALESCE(SUM(status='UNASSIGNED'),0) AS unassigned,
                  COALESCE(SUM(status='MERGED'),0)     AS merged,
                  COALESCE(SUM(status='REJECTED'),0)   AS rejected
           FROM jobs""").fetchone()
    out = dict(row)
    out["balanced"] = out["received"] == (out["assigned"] + out["unassigned"]
                                          + out["merged"] + out["rejected"])
    out["assigned_by_router"] = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status='ASSIGNED' AND assigned_by='ROUTER'").fetchone()[0]
    out["assigned_by_manager"] = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE status='ASSIGNED' AND assigned_by='MANAGER'").fetchone()[0]
    out["double_bookings"] = conn.execute(
        """SELECT COUNT(*) FROM (SELECT 1 FROM assignments
           GROUP BY technician_id, work_date, slot HAVING COUNT(*) > 1)""").fetchone()[0]
    out["open_alerts"] = conn.execute(
        "SELECT COUNT(*) FROM manager_alerts WHERE resolved_at IS NULL").fetchone()[0]
    out["merged_links"] = [dict(r) for r in conn.execute(
        """SELECT m.id AS merged_job_id, m.request_id, m.merged_into_job_id AS survivor_job_id,
                  s.request_id AS survivor_request_id
           FROM jobs m JOIN jobs s ON s.id = m.merged_into_job_id WHERE m.status='MERGED'""")]
    return out
