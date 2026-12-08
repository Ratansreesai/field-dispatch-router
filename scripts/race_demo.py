"""Fire the two requests in sample_data/demo_competing.json at the running server
at the same instant. Both want the only microwave technician free at 14-16.
Usage (server running):  python -m scripts.race_demo
Expected on a fresh database: one gets Esha at 14-16, the other is moved to her
next free slot and flagged CALL CUSTOMER TO CONFIRM. Never both at 14-16."""
import json
import threading
from pathlib import Path

import httpx

URL = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parent.parent


def main():
    reqs = json.loads((ROOT / "sample_data" / "demo_competing.json").read_text())
    barrier = threading.Barrier(len(reqs))
    out = {}

    def send(r):
        barrier.wait()
        out[r["request_id"]] = httpx.post(f"{URL}/webhook/repair-requests", json=r, timeout=30).json()

    threads = [threading.Thread(target=send, args=(r,)) for r in reqs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    for rid, j in out.items():
        print(f"{rid}: {j['status']:<11} tech={j.get('technician_name') or '-':<12} "
              f"slot={j.get('assigned_slot') or '-':<6} {j['reason']}")


if __name__ == "__main__":
    main()
