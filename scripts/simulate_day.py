"""Replay a day of requests through the router (in-process, fresh database) and
print the reconciliation. Usage:

    python -m scripts.simulate_day                       # default sample day
    python -m scripts.simulate_day sample_data/x.json    # any file
"""
import json
import sys
from datetime import date
from pathlib import Path

from dispatch import db, router

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 8)  # the day before the demo day, so DAY is "tomorrow"


def main():
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "sample_data" / "requests_2026-12-09.json"
    db.init_db(reset=True)
    conn = db.connect()
    reqs = json.loads(src.read_text(encoding="utf-8"))
    print(f"{'request_id':<18}{'status':<12}{'tech':<16}reason")
    for r in reqs:
        j = router.route_request(conn, r, today=TODAY)
        print(f"{j['request_id']:<18}{j['status']:<12}{(j['technician_name'] or '-'):<16}{j['reason']}")
    rec = router.reconciliation(conn)
    print("\nRECONCILIATION")
    for k in ("received", "assigned", "unassigned", "merged", "rejected", "balanced",
              "double_bookings", "open_alerts"):
        print(f"  {k:<16}{rec[k]}")
    print("  merged -> survivor:")
    for m in rec["merged_links"]:
        print(f"    {m['request_id']} -> job {m['survivor_job_id']} ({m['survivor_request_id']})")


if __name__ == "__main__":
    main()
