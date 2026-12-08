"""Generate one mock day (~50 web requests) for 2026-12-09.

Deterministic (seeded) so the outcome counts in the README stay reproducible.
Mixes in the messy cases a real web form produces:
  * duplicates (customer submits twice, sometimes with a different phone format)
  * invalid payloads (bad ZIP, unknown appliance, missing phone, past date)
  * a skill nobody has (water_heater)
  * a ZIP outside the service area
All names and phone numbers are fake.
"""
import json
import random
from pathlib import Path

random.seed(2026)
OUT = Path(__file__).resolve().parent.parent / "sample_data"
OUT.mkdir(exist_ok=True)
DAY = "2026-12-09"
FIRST = ["Anil", "Bina", "Carl", "Divya", "Elan", "Fatima", "Ganesh", "Hari", "Indu", "Joel",
         "Kavya", "Lata", "Manoj", "Nisha", "Om", "Priya", "Qadir", "Ravi", "Sana", "Tara"]
LAST = ["A.", "B.", "C.", "D.", "E.", "F.", "G.", "H."]
ISSUES = ["washer", "washer", "refrigerator", "refrigerator", "ac", "ac", "ac",
          "dishwasher", "oven", "microwave", "dryer", "freezer"]

reqs = []


def add(**kw):
    n = len(reqs) + 1
    base = {"request_id": f"WEB-{DAY.replace('-', '')}-{n:03d}",
            "customer_name": f"{random.choice(FIRST)} {random.choice(LAST)}",
            "customer_phone": f"98{random.randint(10000000, 99999999)}",
            "issue_type": random.choice(ISSUES),
            "zip": f"5600{random.randint(1, 95):02d}",
            "requested_date": DAY,
            "requested_slot": random.choice(["09-11", "11-13", "14-16", "16-18"])}
    base.update(kw)
    reqs.append(base)
    return base


# 40 ordinary requests
for _ in range(40):
    add()

# 4 duplicates: same customer re-submits (different request_id, phone typed differently)
for src in random.sample(reqs[:40], 4):
    p = src["customer_phone"]
    add(customer_name=src["customer_name"], customer_phone=f"+91 {p[:5]} {p[5:]}",
        issue_type=src["issue_type"].upper(), zip=src["zip"], requested_slot=src["requested_slot"])

# 2 nobody-can-do-it: no technician has the water_heater skill
add(issue_type="water_heater")
add(issue_type="Water Heater")

# 1 outside service area: closest technician too far
add(issue_type="oven", zip="560199")

# 4 invalid payloads -> REJECTED
add(zip="56A01")                                   # bad ZIP
add(issue_type="television")                       # service we do not offer
add(customer_phone="")                             # no way to call the customer
add(requested_date="2026-12-01")                   # date already passed

random.shuffle(reqs)  # arrival order is not tidy in real life
(OUT / f"requests_{DAY}.json").write_text(json.dumps(reqs, indent=2), encoding="utf-8")

# Small hand-written files for the video demo
(OUT / "demo_normal.json").write_text(json.dumps(
    {"request_id": "DEMO-001", "customer_name": "Meera S.", "customer_phone": "9876500001",
     "issue_type": "refrigerator", "zip": "560012", "requested_date": DAY, "requested_slot": "09-11"},
    indent=2), encoding="utf-8")
(OUT / "demo_no_match.json").write_text(json.dumps(
    {"request_id": "DEMO-002", "customer_name": "Rohan P.", "customer_phone": "9876500002",
     "issue_type": "water_heater", "zip": "560033", "requested_date": DAY, "requested_slot": "14-16"},
    indent=2), encoding="utf-8")
(OUT / "demo_competing.json").write_text(json.dumps([
    {"request_id": "DEMO-003", "customer_name": "Sunil K.", "customer_phone": "9876500003",
     "issue_type": "microwave", "zip": "560088", "requested_date": DAY, "requested_slot": "14-16"},
    {"request_id": "DEMO-004", "customer_name": "Tanvi R.", "customer_phone": "9876500004",
     "issue_type": "microwave", "zip": "560089", "requested_date": DAY, "requested_slot": "14-16"}],
    indent=2), encoding="utf-8")
print(f"wrote {len(reqs)} requests to {OUT}")
