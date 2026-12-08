-- 1) Outcome counts. received must equal the sum of the four outcomes.
SELECT
  COUNT(*)                                             AS received,
  SUM(status = 'ASSIGNED')                             AS assigned,
  SUM(status = 'UNASSIGNED')                           AS unassigned,
  SUM(status = 'MERGED')                               AS merged,
  SUM(status = 'REJECTED')                             AS rejected,
  COUNT(*) - SUM(status IN ('ASSIGNED','UNASSIGNED','MERGED','REJECTED')) AS unaccounted
FROM jobs;

-- 2) Every merged request and the surviving job it belongs to.
SELECT m.request_id AS merged_request, m.merged_into_job_id AS survivor_job_id,
       s.request_id AS survivor_request, s.status AS survivor_status
FROM jobs m JOIN jobs s ON s.id = m.merged_into_job_id
WHERE m.status = 'MERGED';

-- 3) Manager queue: open jobs with no owner, oldest first.
SELECT j.id, j.request_id, j.issue_type, j.zip, j.requested_slot, j.reason, a.created_at AS alerted_at
FROM jobs j JOIN manager_alerts a ON a.job_id = j.id
WHERE j.status = 'UNASSIGNED' AND a.resolved_at IS NULL
ORDER BY a.created_at;

-- 4) Proof of no double booking: must return zero rows.
SELECT technician_id, work_date, slot, COUNT(*) AS jobs_in_slot
FROM assignments GROUP BY technician_id, work_date, slot HAVING COUNT(*) > 1;

-- 5) Rejections and their reasons.
SELECT request_id, reason FROM jobs WHERE status = 'REJECTED';

-- 7) PILOT METRIC: minutes from request received to technician assigned (router vs manager).
SELECT j.assigned_by,
       COUNT(*) AS jobs,
       ROUND(AVG((julianday(a.created_at) - julianday(j.received_at)) * 24 * 60), 2) AS avg_minutes_to_assign,
       ROUND(MAX((julianday(a.created_at) - julianday(j.received_at)) * 24 * 60), 2) AS max_minutes_to_assign
FROM jobs j JOIN assignments a ON a.job_id = j.id
WHERE j.status = 'ASSIGNED'
GROUP BY j.assigned_by;

-- 6) Load per technician.
SELECT t.id, t.name, COUNT(a.job_id) AS jobs
FROM technicians t LEFT JOIN assignments a ON a.technician_id = t.id
GROUP BY t.id ORDER BY t.id;
