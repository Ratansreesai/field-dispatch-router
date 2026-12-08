"""Run sql/reconciliation.sql against the database and print every result set.
Usage: python -m scripts.show_sql   (no sqlite3 CLI needed)"""
import sqlite3
from pathlib import Path

from dispatch import db

ROOT = Path(__file__).resolve().parent.parent


def main():
    conn = sqlite3.connect(db.db_path())
    text = (ROOT / "sql" / "reconciliation.sql").read_text(encoding="utf-8")
    for block in [b.strip() for b in text.split(";") if b.strip()]:
        title = next((l for l in block.splitlines() if l.startswith("--")), "--").lstrip("- ")
        sql = "\n".join(l for l in block.splitlines() if not l.strip().startswith("--"))
        cur = conn.execute(sql)
        cols = [c[0] for c in cur.description]
        rows = cur.fetchall()
        print(f"\n=== {title}")
        widths = [max(len(str(c)), *(len(str(r[i])) for r in rows)) if rows else len(c)
                  for i, c in enumerate(cols)]
        print("  ".join(str(c).ljust(w) for c, w in zip(cols, widths)))
        for r in rows:
            print("  ".join(str(v).ljust(w) for v, w in zip(r, widths)))
        if not rows:
            print("(no rows)")


if __name__ == "__main__":
    main()
