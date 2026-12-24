"""Ingest source-level daily batches from the landing zone into raw tables.

Each source batch is tracked independently using its batch date and source
table. Successful batches are skipped on subsequent runs, while failed
batches remain eligible for retry.

Each source batch is processed in its own database transaction.
"""
import argparse
import datetime
import logging
import pathlib
import re

import duckdb

logger = logging.getLogger(__name__)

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
    """Create the ingestion audit table if it does not exist."""

    con.execute("""
        CREATE TABLE IF NOT EXISTS ingestion_log (
            batch_date DATE NOT NULL,
            source_table VARCHAR NOT NULL,
            rows_loaded BIGINT NOT NULL,
            ingested_at TIMESTAMP NOT NULL,
            PRIMARY KEY (batch_date, source_table)
        )
    """)



def available_batches(landing):
    """Discover available batch dates independently for each source."""

    batches = []

    for source, table in SOURCES.items():
        source_dir = landing / source

        if not source_dir.exists():
            continue

        for folder in source_dir.glob("batch_date=*"):
            if not folder.is_dir():
                continue

            match = BATCH_DIR.fullmatch(folder.name)

            if match:
                batch_date = match.group(1)

                try:
                    datetime.date.fromisoformat(batch_date)
                except ValueError:
                    logger.warning(
                        "Skipping batch folder with invalid calendar date: %s",
                        folder,
                    )
                    continue

                batches.append((batch_date, source, table))

    source_priority = {
        source: index
        for index, source in enumerate(SOURCES)
    }

    return sorted(
        batches,
        key=lambda batch: (batch[0], source_priority[batch[1]])
    )



def loaded_batches(con):
    """Return successfully ingested source and batch-date combinations."""

    rows = con.execute("""
        SELECT
            CAST(batch_date AS VARCHAR),
            source_table
        FROM ingestion_log
    """).fetchall()

    return {(batch_date, source_table) for batch_date, source_table in rows}

def validate_ingest_options(limit=None, batch_date=None):
    """Validate batch ingestion options."""

    if limit is not None and limit < 0:
        raise ValueError("limit must be zero or a positive integer")

    if batch_date is not None:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", batch_date):
            raise ValueError(
                "batch_date must follow YYYY-MM-DD format"
            )

        try:
            datetime.date.fromisoformat(batch_date)
        except ValueError as exc:
            raise ValueError(
                "batch_date must be a valid calendar date"
            ) from exc

def ingest(con, landing, limit=None, batch_date=None):
    """Ingest available source batches using independent transactions."""

    validate_ingest_options(limit, batch_date)
    ensure_log(con)

    done = loaded_batches(con)
    available = available_batches(landing)

    pending = [
        (day, source, table)
        for day, source, table in available
        if (day, table) not in done
    ]

    if batch_date:
        pending = [
            batch for batch in pending
            if batch[0] == batch_date
        ]

    if limit is not None:
        pending = pending[:limit]

    processed_dates = set()

    for day, source, table in pending:
        folder = landing / source / f"batch_date={day}"
        csv_files = sorted(folder.glob("*.csv"))

        if not csv_files:
            logger.warning(
                "Skipping batch with no CSV files: source=%s batch_date=%s",
                source,
                day,
            )
            continue

        pattern = (folder / "*.csv").as_posix().replace("'", "''")

        con.execute("BEGIN")

        try:
            row_count = con.execute(
                f"""
                SELECT count(*)
                FROM read_csv(
                    '{pattern}',
                    header=true,
                    hive_partitioning=false
                )
                """
            ).fetchone()[0]

            if row_count == 0:
                con.execute("ROLLBACK")

                logger.warning(
                "Skipping batch with no data records: source=%s batch_date=%s",
                source,
                day,
                )
                continue

            con.execute(
                f"""
                INSERT INTO {table} BY NAME
                SELECT *,
                       'batch_{day}' AS _batch_id,
                       CAST(now() AS TIMESTAMP) AS _ingested_at
                FROM read_csv(
                    '{pattern}',
                    header=true,
                    hive_partitioning=false
                )
                """
            )

            con.execute(
                """
                INSERT INTO ingestion_log
                VALUES (?, ?, ?, CAST(now() AS TIMESTAMP))
                """,
                [day, table, row_count],
            )

            con.execute("COMMIT")

        except Exception:
            con.execute("ROLLBACK")
            raise

        processed_dates.add(day)
        logger.info(
            "Successfully ingested source batch: "
            "source_table=%s batch_date=%s rows_loaded=%s",
            table,
            day,
            row_count,
        )

    return sorted(processed_dates)



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, help="process at most N pending batches")
    parser.add_argument("--batch-date", help="process one batch date (YYYY-MM-DD)")
    args = parser.parse_args()

    try:
        validate_ingest_options(args.limit, args.batch_date)
    except ValueError as exc:
        parser.error(str(exc))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    con = duckdb.connect(DB_PATH)

    try:
        done = ingest(con, LANDING, args.limit, args.batch_date)

        if done:
            logger.info("Ingestion completed: %d batch date(s) processed", len(done))
        else:
            logger.info("No pending source batches")

    finally:
        con.close()


if __name__ == "__main__":
    main()