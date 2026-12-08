-- Field Dispatch Router: schema (SQLite)
-- Every inbound web request gets exactly ONE row in `jobs` with ONE final status:
--   ASSIGNED   -> a technician owns it (row in `assignments`)
--   UNASSIGNED -> nobody qualified; manager alerted (row in `manager_alerts`)
--   MERGED     -> duplicate of an open job; `merged_into_job_id` points to the survivor
--   REJECTED   -> payload unusable (bad ZIP, unknown issue type, missing fields); `reason` says why
-- So: COUNT(requests received) = ASSIGNED + UNASSIGNED + MERGED + REJECTED.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS technicians (
    id          INTEGER PRIMARY KEY,
    name        TEXT    NOT NULL,
    home_zip    TEXT    NOT NULL,           -- kept as TEXT: ZIPs can start with 0
    active      INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS technician_skills (
    technician_id INTEGER NOT NULL REFERENCES technicians(id),
    skill         TEXT    NOT NULL,          -- matches jobs.issue_type, e.g. 'washer'
    PRIMARY KEY (technician_id, skill)
);

-- Availability: which slots each technician works on which day.
CREATE TABLE IF NOT EXISTS technician_availability (
    technician_id INTEGER NOT NULL REFERENCES technicians(id),
    work_date     TEXT    NOT NULL,          -- 'YYYY-MM-DD'
    slot          TEXT    NOT NULL CHECK (slot IN ('09-11','11-13','14-16','16-18')),
    PRIMARY KEY (technician_id, work_date, slot)
);

CREATE TABLE IF NOT EXISTS jobs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id         TEXT    NOT NULL UNIQUE,  -- id sent by the web form; replaying it is idempotent
    customer_name      TEXT,
    customer_phone     TEXT,
    issue_type         TEXT,
    zip                TEXT,
    requested_date     TEXT,
    requested_slot     TEXT,                     -- what the customer asked for
    assigned_slot      TEXT,                     -- what was booked (differs => call customer to confirm)
    status             TEXT    NOT NULL CHECK (status IN ('ASSIGNED','UNASSIGNED','MERGED','REJECTED')),
    assigned_tech_id   INTEGER REFERENCES technicians(id),
    merged_into_job_id INTEGER REFERENCES jobs(id),
    reason             TEXT,                     -- why it was unassigned / merged / rejected / manually assigned
    assigned_by        TEXT CHECK (assigned_by IN ('ROUTER','MANAGER')),
    received_at        TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (status <> 'ASSIGNED' OR assigned_tech_id IS NOT NULL),
    CHECK (status <> 'MERGED'   OR merged_into_job_id IS NOT NULL)
);

-- The double-booking guard lives in the database, not in application code:
-- one technician can hold at most one job per (date, slot).
CREATE TABLE IF NOT EXISTS assignments (
    job_id        INTEGER NOT NULL UNIQUE REFERENCES jobs(id),
    technician_id INTEGER NOT NULL REFERENCES technicians(id),
    work_date     TEXT    NOT NULL,
    slot          TEXT    NOT NULL,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (technician_id, work_date, slot)
);

CREATE TABLE IF NOT EXISTS manager_alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL REFERENCES jobs(id),
    message     TEXT    NOT NULL,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    resolved_at TEXT
);

-- Audit trail: every decision the router or manager makes.
CREATE TABLE IF NOT EXISTS job_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     INTEGER REFERENCES jobs(id),
    request_id TEXT,
    event      TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_dupe   ON jobs(customer_phone, issue_type, requested_date);
