"""Tests for the dispatch router. Run: python -m pytest -v"""
import json
import threading
from datetime import date
from pathlib import Path

import pytest

from dispatch import db, router

TODAY = date(2026, 12, 8)
DAY = "2026-12-09"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = str(tmp_path / "test.db")
    monkeypatch.setenv("DISPATCH_DB", path)
    db.init_db(path)
    c = db.connect(path)
    yield c
    c.close()


def req(n, **kw):
    base = {"request_id": f"T-{n}", "customer_name": "Test", "customer_phone": f"90000000{n:02d}",
            "issue_type": "refrigerator", "zip": "560012", "requested_date": DAY,
            "requested_slot": "09-11"}
    base.update(kw)
    return base


def route(conn, r):
    return router.route_request(conn, r, today=TODAY)


# ------------------------------------------------------------- normal path
def test_assigns_nearest_skilled_technician(conn):
    j = route(conn, req(1))  # refrigerator techs: 2 (560010), 4 (560030), 8 (560070)
    assert j["status"] == "ASSIGNED"
    assert j["assigned_tech_id"] == 2          # 2 ZIP units away beats 18 and 58
    assert j["assigned_slot"] == "09-11"
    assert j["assigned_by"] == "ROUTER"


def test_tie_break_prefers_lighter_load_then_lower_id(conn):
    # ZIP 560015 is 5 from Bilal (560010) and 15 from Dev; use washer: Asha 560001, Chitra 560020, Gopal 560060
    # ZIP 560010 -> Asha 9, Chitra 10. Give Asha a job first in another slot, then a dead-heat case.
    # Dead heat: washer at ZIP 560040 -> Chitra 20, Gopal 20 (tie on distance).
    a = route(conn, req(1, issue_type="washer", zip="560040", requested_slot="09-11"))
    assert a["assigned_tech_id"] == 3          # tie on distance and load -> lower id (Chitra=3, Gopal=7)
    b = route(conn, req(2, issue_type="washer", zip="560040", requested_slot="11-13"))
    assert b["assigned_tech_id"] == 7          # still tied on distance, Gopal has fewer jobs today


# ------------------------------------------------------------- handoff to manager
def test_no_skill_goes_to_manager_with_alert(conn):
    j = route(conn, req(1, issue_type="water_heater"))
    assert j["status"] == "UNASSIGNED"
    assert "No technician has the 'water_heater' skill" in j["reason"]
    alerts = conn.execute("SELECT * FROM manager_alerts WHERE job_id = ?", (j["id"],)).fetchall()
    assert len(alerts) == 1 and alerts[0]["resolved_at"] is None


def test_out_of_area_goes_to_manager(conn):
    j = route(conn, req(1, issue_type="oven", zip="560199"))
    assert j["status"] == "UNASSIGNED"
    assert "ZIP units away" in j["reason"]


def test_full_preferred_slot_books_nearest_other_slot_and_flags_call(conn):
    # microwave: Esha (all day) and Jaya (mornings). Fill both at 09-11.
    route(conn, req(1, issue_type="microwave", zip="560090"))
    route(conn, req(2, issue_type="microwave", zip="560090"))
    j = route(conn, req(3, issue_type="microwave", zip="560090"))
    assert j["status"] == "ASSIGNED"
    assert j["requested_slot"] == "09-11" and j["assigned_slot"] == "11-13"
    assert "CALL CUSTOMER TO CONFIRM" in j["reason"]


# ------------------------------------------------------------- two requests, one technician
def test_two_simultaneous_requests_for_one_technician(conn, tmp_path):
    """Only Esha does microwaves in the 14-16 slot (Jaya works mornings).
    Fill her other slots, then fire two requests for 14-16 at the same moment
    from two threads with separate DB connections."""
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    for i, slot in enumerate(["09-11", "11-13", "16-18"], start=10):
        conn.execute("INSERT INTO jobs(request_id,status,assigned_tech_id,assigned_slot) "
                     "VALUES (?, 'ASSIGNED', 5, ?)", (f"PRE-{i}", slot))
        conn.execute("INSERT INTO assignments(job_id,technician_id,work_date,slot) "
                     "VALUES (last_insert_rowid(), 5, ?, ?)", (DAY, slot))
    # Jaya has the mornings too, but we fill them so the competition is purely for Esha 14-16
    for i, slot in enumerate(["09-11", "11-13"], start=20):
        conn.execute("INSERT INTO jobs(request_id,status,assigned_tech_id,assigned_slot) "
                     "VALUES (?, 'ASSIGNED', 10, ?)", (f"PRE-{i}", slot))
        conn.execute("INSERT INTO assignments(job_id,technician_id,work_date,slot) "
                     "VALUES (last_insert_rowid(), 10, ?, ?)", (DAY, slot))

    results, barrier = [], threading.Barrier(2)

    def worker(n):
        c = db.connect(path)
        barrier.wait()  # release both at the same instant
        results.append(router.route_request(
            c, req(n, issue_type="microwave", zip="560040", requested_slot="14-16"), today=TODAY))
        c.close()

    threads = [threading.Thread(target=worker, args=(n,)) for n in (1, 2)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    statuses = sorted(r["status"] for r in results)
    assert statuses == ["ASSIGNED", "UNASSIGNED"]
    winner = next(r for r in results if r["status"] == "ASSIGNED")
    loser = next(r for r in results if r["status"] == "UNASSIGNED")
    assert winner["assigned_tech_id"] == 5 and winner["assigned_slot"] == "14-16"
    assert "fully booked" in loser["reason"]
    booked = conn.execute("SELECT COUNT(*) FROM assignments WHERE technician_id=5 AND slot='14-16'"
                          ).fetchone()[0]
    assert booked == 1


def test_database_refuses_double_booking_even_if_code_tries(conn):
    import sqlite3
    j = route(conn, req(1))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO assignments(job_id,technician_id,work_date,slot) VALUES (?,?,?,?)",
                     (999, j["assigned_tech_id"], DAY, j["assigned_slot"]))


# ------------------------------------------------------------- duplicates, rejections, replays
def test_duplicate_is_merged_and_linked_to_survivor(conn):
    first = route(conn, req(1, customer_phone="9876543210"))
    dupe = route(conn, req(2, customer_phone="+91 98765 43210", issue_type="Refrigerator"))
    assert dupe["status"] == "MERGED"
    assert dupe["merged_into_job_id"] == first["id"]
    assert conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 1


@pytest.mark.parametrize("bad, expected", [
    ({"zip": "56A01"}, "invalid ZIP"),
    ({"issue_type": "television"}, "unknown issue_type"),
    ({"customer_phone": ""}, "phone must have 10 digits"),
    ({"requested_date": "2026-12-01"}, "in the past"),
    ({"requested_slot": "evening"}, "invalid requested_slot"),
    ({"request_id": None}, "missing request_id"),
])
def test_bad_payloads_are_rejected_with_reason(conn, bad, expected):
    j = route(conn, req(1, **bad))
    assert j["status"] == "REJECTED"
    assert expected in j["reason"]


def test_replayed_request_id_creates_no_new_row(conn):
    a = route(conn, req(1))
    b = route(conn, req(1))
    assert b["replayed"] is True and b["id"] == a["id"]
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_zip_with_leading_zero_kept_as_text(conn):
    j = route(conn, req(1, zip="060012"))
    assert j["zip"] == "060012"


# ------------------------------------------------------------- manager takeover
def test_manager_assigns_unassigned_job_and_alert_resolves(conn):
    j = route(conn, req(1, issue_type="water_heater"))
    done = router.manager_assign(conn, j["id"], technician_id=4, note="Dev has fixed geysers before")
    assert done["status"] == "ASSIGNED" and done["assigned_by"] == "MANAGER"
    assert conn.execute("SELECT resolved_at FROM manager_alerts WHERE job_id=?",
                        (j["id"],)).fetchone()[0] is not None


def test_manager_cannot_double_book(conn):
    taken = route(conn, req(1))                                      # Bilal 09-11
    j = route(conn, req(2, issue_type="water_heater"))
    with pytest.raises(router.RoutingError, match="already booked"):
        router.manager_assign(conn, j["id"], technician_id=taken["assigned_tech_id"])


def test_manager_cannot_assign_technician_on_leave(conn):
    j = route(conn, req(1, issue_type="water_heater"))
    with pytest.raises(router.RoutingError, match="does not work"):
        router.manager_assign(conn, j["id"], technician_id=6)        # Farhan is on leave


def test_release_puts_job_back_in_manager_queue(conn):
    j = route(conn, req(1))
    r = router.release_job(conn, j["id"], "customer refused new time")
    assert r["status"] == "UNASSIGNED" and r["assigned_tech_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM manager_alerts WHERE job_id=? AND resolved_at IS NULL",
                        (j["id"],)).fetchone()[0] == 1


def test_sick_technician_is_not_routed_and_booked_slot_is_protected(conn):
    j = route(conn, req(1))                                          # Bilal 09-11
    with pytest.raises(router.RoutingError, match="release it first"):
        router.set_availability(conn, 2, DAY, None, available=False)
    router.release_job(conn, j["id"], "Bilal sick")
    router.set_availability(conn, 2, DAY, None, available=False)
    k = route(conn, req(2))
    assert k["assigned_tech_id"] == 4                                # next nearest fridge tech


# ------------------------------------------------------------- reconciliation
def test_full_sample_day_balances(conn):
    reqs = json.loads((ROOT / "sample_data" / "requests_2026-12-09.json").read_text())
    for r in reqs:
        route(conn, r)
    rec = router.reconciliation(conn)
    assert rec["received"] == len(reqs) == 51
    assert rec["assigned"] + rec["unassigned"] + rec["merged"] + rec["rejected"] == 51
    assert rec["balanced"] and rec["double_bookings"] == 0
    assert rec["open_alerts"] == rec["unassigned"]
    assert len(rec["merged_links"]) == rec["merged"] == 4
    assert rec["rejected"] == 4


# ------------------------------------------------------------- HTTP layer
def test_webhook_end_to_end(conn, monkeypatch):
    from fastapi.testclient import TestClient
    from dispatch.app import app
    monkeypatch.setenv("DISPATCH_TODAY", "2026-12-08")
    with TestClient(app) as client:
        r = client.post("/webhook/repair-requests", json=req(1))
        assert r.status_code == 200 and r.json()["status"] == "ASSIGNED"
        r = client.post("/webhook/repair-requests", json=req(2, issue_type="water_heater"))
        job_id = r.json()["id"]
        assert [q["id"] for q in client.get("/manager/queue").json()] == [job_id]
        r = client.post(f"/jobs/{job_id}/assign", json={"technician_id": 2})
        assert r.status_code == 409                                  # Bilal is booked 09-11
        r = client.post(f"/jobs/{job_id}/assign", json={"technician_id": 2, "slot": "11-13"})
        assert r.status_code == 200 and r.json()["status"] == "ASSIGNED"
        rec = client.get("/reconciliation").json()
        assert rec["received"] == 2 and rec["assigned"] == 2 and rec["balanced"]
        assert "Jobs that need an owner (0)" in client.get("/manager").text
        home = client.get("/").text
        assert 'href="/manager"' in home and "2 received" in home
        assert "Jobs: UNASSIGNED (0)" in client.get("/view/jobs?status=unassigned").text
        assert "2 received = 2 assigned" in client.get("/view/reconciliation").text


def test_preload_fills_empty_db_once(conn, monkeypatch):
    from fastapi.testclient import TestClient
    from dispatch.app import app
    monkeypatch.setenv("DISPATCH_TODAY", "2026-12-08")
    monkeypatch.setenv("DISPATCH_PRELOAD", "sample_data/requests_2026-12-09.json")
    for _ in range(2):                                   # a second start must not load it again
        with TestClient(app) as client:
            rec = client.get("/reconciliation").json()
    assert (rec["received"], rec["assigned"], rec["unassigned"]) == (51, 33, 10)
