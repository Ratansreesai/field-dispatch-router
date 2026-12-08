-- 10 mock technicians (all names and ZIPs are fictional).
-- Service area: ZIPs 560001-560099 (mock city). Skills match issue types.
-- Availability is seeded for the demo day 2026-12-09 (four 2-hour slots: 09-11, 11-13, 14-16, 16-18).

INSERT INTO technicians (id, name, home_zip) VALUES
 (1,  'Asha Rao',      '560001'),
 (2,  'Bilal Khan',    '560010'),
 (3,  'Chitra Nair',   '560020'),
 (4,  'Dev Menon',     '560030'),
 (5,  'Esha Iyer',     '560040'),
 (6,  'Farhan Ali',    '560050'),
 (7,  'Gopal Das',     '560060'),
 (8,  'Hema Pillai',   '560070'),
 (9,  'Irfan Shaikh',  '560080'),
 (10, 'Jaya Kumar',    '560090');

INSERT INTO technician_skills (technician_id, skill) VALUES
 (1,'washer'),(1,'dryer'),
 (2,'refrigerator'),(2,'freezer'),
 (3,'washer'),(3,'dishwasher'),
 (4,'ac'),(4,'refrigerator'),
 (5,'oven'),(5,'microwave'),
 (6,'ac'),
 (7,'washer'),(7,'dryer'),(7,'dishwasher'),
 (8,'refrigerator'),(8,'oven'),
 (9,'ac'),(9,'freezer'),
 (10,'microwave'),(10,'dishwasher');
-- Note: nobody fixes 'water_heater' -> those jobs always go to the manager (realistic gap).

-- Everyone works all four slots on the demo day, except:
--   tech 6 (Farhan) is on leave, tech 10 (Jaya) works mornings only (09-11, 11-13).
INSERT INTO technician_availability (technician_id, work_date, slot)
SELECT t.id, '2026-12-09', s.slot
FROM technicians t CROSS JOIN (SELECT '09-11' AS slot UNION ALL SELECT '11-13' UNION ALL SELECT '14-16' UNION ALL SELECT '16-18') s
WHERE t.id <> 6 AND NOT (t.id = 10 AND s.slot IN ('14-16','16-18'));
