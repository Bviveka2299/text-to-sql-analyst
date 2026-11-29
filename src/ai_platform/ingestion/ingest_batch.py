"""Ingest daily batches from the landing zone into the raw tables.

Idempotent: a batch date already in ingestion_log is skipped, and each batch
loads in one transaction, so a failed run leaves nothing half-loaded.
"""
import argparse
import pathlib
import re

import duckdb

DB_PATH = "data/olist.duckdb"
LANDING = pathlib.Path("data/landing")
SOURCES = {
    "orders": "raw_orders",
    "order_items": "raw_order_items",
    "order_payments": "raw_order_payments",
    "order_reviews": "raw_order_reviews",
}
BATCH_DIR = re.compile(r"batch_date=(\d{4}-\d{2}-\d{2})$")


def ensure_log(con):
    con.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_log (
            batch_date DATE,
            source_table VARCHAR,
            rows_loaded BIGINT,
            ingested_at TIMESTAMP
        )
    """)


def available_batches(landing):
    dates = set()
    for source in SOURCES:
        for d in (landing / source).glob("batch_date=*"):
            m = BATCH_DIR.search(d.name)
            if m:
                dates.add(m.group(1))
    return sorted(dates)


def loaded_batches(con):
    rows = con.execute(
        "SELECT DISTINCT CAST(batch_date AS VARCHAR) FROM ingestion_log"
    ).fetchall()
    return {r[0] for r in rows}


def ingest(con, landing, limit=None, batch_date=None):
    ensure_log(con)
    done = loaded_batches(con)
    pending = [d for d in available_batches(landing) if d not in done]
    if batch_date:
        pending = [d for d in pending if d == batch_date]
    if limit:
        pending = pending[:limit]

    for day in pending:
        con.execute("BEGIN")
        try:
            for source, table in SOURCES.items():
                folder = landing / source / f"batch_date={day}"
                if not folder.exists():
                    continue
                pattern = (folder / "*.csv").as_posix()
                con.execute(
                    f"INSERT INTO {table} BY NAME "
                    f"SELECT *, 'batch_{day}' AS _batch_id, "
                    f"CAST(now() AS TIMESTAMP) AS _ingested_at "
                    f"FROM read_csv('{pattern}', header=true, hive_partitioning=false)"
                )
                n = con.execute(
                    f"SELECT count(*) FROM {table} WHERE _batch_id = 'batch_{day}'"
                ).fetchone()[0]
                con.execute(
                    "INSERT INTO ingestion_log VALUES (?, ?, ?, CAST(now() AS TIMESTAMP))",
                    [day, table, n],
                )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        print(f"ingested batch {day}")
    return pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="process at most N pending batches")
    parser.add_argument("--batch-date", help="process one batch date (YYYY-MM-DD)")
    args = parser.parse_args()

    con = duckdb.connect(DB_PATH)
    done = ingest(con, LANDING, args.limit, args.batch_date)
    print(f"{len(done)} batch(es) ingested" if done else "No pending batches")
    con.close()


if __name__ == "__main__":
    main()