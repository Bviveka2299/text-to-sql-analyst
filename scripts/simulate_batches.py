"""Replay simulation (dev only).

Moves the most recent N days of transactional data out of the raw tables into
the landing zone as daily batch files, so they can be re-ingested batch by batch.
Run `make load` to start over.
"""
import pathlib

import duckdb

DB = "data/olist.duckdb"
LANDING = pathlib.Path("data/landing")
DAYS = 90


def main():
    if LANDING.exists():
        raise SystemExit("data/landing already exists. Run `make load` to start over.")

    con = duckdb.connect(DB)
    cutoff = con.execute(
        f"SELECT max(order_purchase_timestamp) - INTERVAL {DAYS} DAY FROM raw_orders"
    ).fetchone()[0]
    print(f"Orders purchased on or after {cutoff} move to the landing zone")

    LANDING.mkdir(parents=True)
    audit = "_batch_id, _ingested_at"
    in_scope = f"order_purchase_timestamp >= TIMESTAMP '{cutoff}'"

    exports = {
        "orders": f"""
            SELECT * EXCLUDE ({audit}),
                   CAST(order_purchase_timestamp AS DATE) AS batch_date
            FROM raw_orders WHERE {in_scope}""",
        "order_items": f"""
            SELECT i.* EXCLUDE ({audit}),
                   CAST(o.order_purchase_timestamp AS DATE) AS batch_date
            FROM raw_order_items i JOIN raw_orders o USING (order_id)
            WHERE o.{in_scope}""",
        "order_payments": f"""
            SELECT p.* EXCLUDE ({audit}),
                   CAST(o.order_purchase_timestamp AS DATE) AS batch_date
            FROM raw_order_payments p JOIN raw_orders o USING (order_id)
            WHERE o.{in_scope}""",
        "order_reviews": f"""
            SELECT r.* EXCLUDE ({audit}),
                   coalesce(CAST(r.review_answer_timestamp AS DATE),
                            CAST(o.order_purchase_timestamp AS DATE)) AS batch_date
            FROM raw_order_reviews r JOIN raw_orders o USING (order_id)
            WHERE o.{in_scope}""",
    }
    for name, query in exports.items():
        target = (LANDING / name).as_posix()
        con.execute(
            f"COPY ({query}) TO '{target}' "
            "(FORMAT CSV, HEADER, PARTITION_BY (batch_date), OVERWRITE_OR_IGNORE)"
        )
        print(f"exported {name}")

    scope_ids = f"SELECT order_id FROM raw_orders WHERE {in_scope}"
    con.execute("BEGIN")
    for table in ("raw_order_items", "raw_order_payments", "raw_order_reviews"):
        con.execute(f"DELETE FROM {table} WHERE order_id IN ({scope_ids})")
    con.execute(f"DELETE FROM raw_orders WHERE {in_scope}")
    con.execute("COMMIT")

    remaining = con.execute("SELECT count(*) FROM raw_orders").fetchone()[0]
    print(f"raw_orders now holds {remaining} rows; the rest await ingestion")
    con.close()


if __name__ == "__main__":
    main()