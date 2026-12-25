
import datetime
import duckdb
import pytest

from ai_platform.ingestion.ingest_batch import (
    available_batches,
    ingest,
    validate_ingest_options,
)


def create_raw_tables(con):
    """Create the raw tables required by ingestion tests."""

    con.execute("""
        CREATE TABLE raw_orders (
            order_id VARCHAR,
            order_status VARCHAR,
            _batch_id VARCHAR,
            _ingested_at TIMESTAMP
        )
    """)

    con.execute("""
        CREATE TABLE raw_order_payments (
            order_id VARCHAR,
            payment_sequential BIGINT,
            payment_type VARCHAR,
            payment_installments BIGINT,
            payment_value DOUBLE CHECK (payment_value > 0),
            _batch_id VARCHAR,
            _ingested_at TIMESTAMP
        )
    """)


def create_batch_file(landing, source, batch_date, filename, content):
    """Create a CSV file inside a source-specific batch directory."""

    batch_dir = landing / source / f"batch_date={batch_date}"
    batch_dir.mkdir(parents=True, exist_ok=True)

    (batch_dir / filename).write_text(content)


def test_ingest_is_idempotent(tmp_path):
    landing = tmp_path

    create_batch_file(
        landing,
        "orders",
        "2018-01-01",
        "data_0.csv",
        "order_id,order_status\no1,delivered\no2,shipped\n",
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        first = ingest(con, landing)
        second = ingest(con, landing)

        assert first == ["2018-01-01"]
        assert second == []

        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 2

        log = con.execute("""
            SELECT source_table, rows_loaded
            FROM ingestion_log
        """).fetchall()

        assert log == [("raw_orders", 2)]

    finally:
        con.close()


def test_late_arriving_source_is_ingested(tmp_path):
    landing = tmp_path
    batch_date = "2018-01-01"

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        # First, only the orders source is available.
        create_batch_file(
            landing,
            "orders",
            batch_date,
            "data_0.csv",
            "order_id,order_status\no1,delivered\n",
        )

        ingest(con, landing)

        # The payments source arrives later with the same batch date.
        create_batch_file(
            landing,
            "order_payments",
            batch_date,
            "data_0.csv",
            "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
            "o1,1,credit_card,1,100.0\n",
        )

        ingest(con, landing)

        orders_count = con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0]

        payments_count = con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0]

        assert orders_count == 1
        assert payments_count == 1

        log = con.execute("""
            SELECT source_table
            FROM ingestion_log
            ORDER BY source_table
        """).fetchall()

        assert log == [
            ("raw_order_payments",),
            ("raw_orders",),
        ]

    finally:
        con.close()


def test_failed_source_can_be_retried_without_duplicate_records(tmp_path):
    landing = tmp_path
    batch_date = "2018-01-01"

    create_batch_file(
        landing,
        "orders",
        batch_date,
        "data_0.csv",
        "order_id,order_status\no1,delivered\n",
    )

    create_batch_file(
        landing,
        "order_payments",
        batch_date,
        "data_0.csv",
        "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
        "o1,1,credit_card,1,-5.0\n",
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        # Orders should succeed, but payments should fail the CHECK constraint.
        with pytest.raises(duckdb.ConstraintException):
            ingest(con, landing)

        # The successful orders transaction must remain committed.
        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 1

        # The failed payments transaction must leave no records.
        assert con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0] == 0

        successful_logs = con.execute("""
            SELECT source_table
            FROM ingestion_log
        """).fetchall()

        assert successful_logs == [("raw_orders",)]

        # Correct the failed CSV and retry.
        create_batch_file(
            landing,
            "order_payments",
            batch_date,
            "data_0.csv",
            "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
            "o1,1,credit_card,1,100.0\n",
        )

        ingest(con, landing)

        # Orders must not be duplicated during retry.
        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 1

        assert con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0] == 1

    finally:
        con.close()

@pytest.mark.parametrize("limit", [-1, -5, -100])
def test_rejects_negative_limit(limit):
    with pytest.raises(ValueError):
        validate_ingest_options(limit=limit)


@pytest.mark.parametrize(
    "batch_date",
    ["2026-15-45", "2026-1-05", "2026/01/05", "invalid"],
)
def test_rejects_invalid_batch_date(batch_date):
    with pytest.raises(ValueError):
        validate_ingest_options(batch_date=batch_date)


@pytest.mark.parametrize(
    "batch_date",
    ["2026-01-05", "2024-02-29"],
)
def test_accepts_valid_batch_date(batch_date):
    validate_ingest_options(batch_date=batch_date)


def test_accepts_zero_limit():
    validate_ingest_options(limit=0)

def test_available_batches_skips_invalid_calendar_dates(tmp_path):
    from ai_platform.ingestion.ingest_batch import available_batches

    invalid_folder = (
        tmp_path / "orders" / "batch_date=2026-15-45"
    )
    invalid_folder.mkdir(parents=True)

    valid_folder = (
        tmp_path / "orders" / "batch_date=2026-12-20"
    )
    valid_folder.mkdir(parents=True)

    batches = available_batches(tmp_path)

    assert batches == [
        ("2026-12-20", "orders", "raw_orders")
    ]

def test_available_batches_ignores_files(tmp_path):
    from ai_platform.ingestion.ingest_batch import available_batches

    orders_dir = tmp_path / "orders"
    orders_dir.mkdir()

    # Create a file that looks like a batch directory.
    fake_batch = orders_dir / "batch_date=2026-12-20"
    fake_batch.touch()

    # Create a genuine batch directory.
    valid_batch = orders_dir / "batch_date=2026-12-21"
    valid_batch.mkdir()

    batches = available_batches(tmp_path)

    assert batches == [
        ("2026-12-21", "orders", "raw_orders")
    ]

def test_empty_batch_folder_is_skipped(tmp_path):

    landing = tmp_path / "landing"
    empty_batch = landing / "orders" / "batch_date=2026-12-20"
    empty_batch.mkdir(parents=True)

    con = duckdb.connect(":memory:")

    try:
        processed = ingest(con, landing)

        assert processed == []

        logged_batches = con.execute(
            "SELECT COUNT(*) FROM ingestion_log"
        ).fetchone()[0]

        assert logged_batches == 0

    finally:
        con.close()

def test_header_only_csv_is_not_ingested_and_can_be_retried(tmp_path):
    landing = tmp_path
    batch_date = "2026-12-20"

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        # Create a CSV containing headers but no data records.
        create_batch_file(
            landing,
            "orders",
            batch_date,
            "data_0.csv",
            "order_id,order_status\n",
        )

        first = ingest(con, landing)

        assert first == []

        # No records should be inserted.
        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 0

        # The unsuccessful batch must not be logged.
        assert con.execute(
            "SELECT count(*) FROM ingestion_log"
        ).fetchone()[0] == 0

        # Correct the CSV by adding one data record.
        create_batch_file(
            landing,
            "orders",
            batch_date,
            "data_0.csv",
            "order_id,order_status\no1,delivered\n",
        )

        second = ingest(con, landing)

        assert second == [batch_date]

        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 1

        assert con.execute("""
            SELECT rows_loaded
            FROM ingestion_log
            WHERE source_table = 'raw_orders'
        """).fetchone()[0] == 1

    finally:
        con.close()

def test_multiple_csv_files_are_ingested_as_one_batch(tmp_path):
    landing = tmp_path
    batch_date = "2026-12-20"

    create_batch_file(
        landing,
        "orders",
        batch_date,
        "data_0.csv",
        "order_id,order_status\no1,delivered\n",
    )

    create_batch_file(
        landing,
        "orders",
        batch_date,
        "data_1.csv",
        "order_id,order_status\no2,shipped\n",
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        processed = ingest(con, landing)

        assert processed == [batch_date]

        row_count = con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0]

        assert row_count == 2

        logged_count = con.execute("""
            SELECT rows_loaded
            FROM ingestion_log
            WHERE source_table = 'raw_orders'
        """).fetchone()[0]

        assert logged_count == 2

    finally:
        con.close()

def test_limit_processes_only_one_batch(tmp_path):
    landing = tmp_path / "landing"

    create_batch_file(
        landing, "orders", "2026-12-20",
        "data.csv", "order_id,order_status\no1,delivered\n"
    )
    create_batch_file(
        landing, "orders", "2026-12-21",
        "data.csv", "order_id,order_status\no2,shipped\n"
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    processed = ingest(con, landing, limit=1)

    assert len(processed) == 1

    loaded_count = con.execute(
        "SELECT count(*) FROM raw_orders"
    ).fetchone()[0]

    assert loaded_count == 1

    log_count = con.execute(
        "SELECT count(*) FROM ingestion_log"
    ).fetchone()[0]

    assert log_count == 1

    con.close()

def test_batch_date_filter_processes_only_requested_date(tmp_path):
    landing = tmp_path / "landing"

    create_batch_file(
        landing, "orders", "2026-12-20",
        "data.csv", "order_id,order_status\no1,delivered\n"
    )
    create_batch_file(
        landing, "orders", "2026-12-21",
        "data.csv", "order_id,order_status\no2,shipped\n"
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    processed = ingest(
        con, landing, batch_date="2026-12-20"
    )

    assert processed == ["2026-12-20"]

    loaded_orders = con.execute(
        "SELECT order_id FROM raw_orders"
    ).fetchall()

    assert loaded_orders == [("o1",)]

    log_count = con.execute(
        "SELECT count(*) FROM ingestion_log"
    ).fetchone()[0]

    assert log_count == 1

    con.close()


def test_multiple_sources_and_dates_are_ingested_independently(tmp_path):
    landing = tmp_path / "landing"

    # Orders: two different dates
    create_batch_file(
        landing, "orders", "2026-12-20",
        "data.csv", "order_id,order_status\no1,delivered\n"
    )
    create_batch_file(
        landing, "orders", "2026-12-21",
        "data.csv", "order_id,order_status\no2,shipped\n"
    )

    # Payments: one date shared with orders
    create_batch_file(
        landing, "order_payments", "2026-12-20",
        "data.csv",
        "order_id,payment_sequential,payment_type,"
        "payment_installments,payment_value\n"
        "o1,1,credit_card,1,100.0\n"
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        processed = ingest(con, landing)

        assert processed == ["2026-12-20", "2026-12-21"]

        orders_count = con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0]

        payments_count = con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0]

        assert orders_count == 2
        assert payments_count == 1

        log = con.execute("""
            SELECT batch_date, source_table, rows_loaded
            FROM ingestion_log
            ORDER BY batch_date, source_table
        """).fetchall()

        assert log == [
            (datetime.date(2026, 12, 20), "raw_order_payments", 1),
            (datetime.date(2026, 12, 20), "raw_orders", 1),
            (datetime.date(2026, 12, 21), "raw_orders", 1),
        ]

    finally:
        con.close()


def test_invalid_payment_value_is_rolled_back_and_can_be_retried(tmp_path):
    landing = tmp_path / "landing"
    batch_date = "2026-12-22"

    create_batch_file(
        landing,
        "order_payments",
        batch_date,
        "data.csv",
        "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
        "o1,1,credit_card,1,not-a-number\n",
    )

    con = duckdb.connect(":memory:")
    create_raw_tables(con)

    try:
        with pytest.raises(duckdb.Error):
            ingest(con, landing)

        assert con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0] == 0

        assert con.execute(
            "SELECT count(*) FROM ingestion_log"
        ).fetchone()[0] == 0

        # Correct the invalid payment value.
        create_batch_file(
            landing,
            "order_payments",
            batch_date,
            "data.csv",
            "order_id,payment_sequential,payment_type,payment_installments,payment_value\n"
            "o1,1,credit_card,1,100.0\n",
        )

        processed = ingest(con, landing)

        assert processed == [batch_date]

        assert con.execute(
            "SELECT count(*) FROM raw_order_payments"
        ).fetchone()[0] == 1

    finally:
        con.close()

def test_multiple_csv_files_rollback_together_on_failure(tmp_path):
    landing = tmp_path
    batch_date = "2026-12-23"

    # First CSV: valid data
    create_batch_file(
        landing,
        "orders",
        batch_date,
        "data_0.csv",
        "order_id,order_status\no1,delivered\n",
    )

    # Second CSV: unexpected column
    create_batch_file(
        landing,
        "orders",
        batch_date,
        "data_1.csv",
        "order_id,order_status\no2,invalid_status\n",
        )

    con = duckdb.connect(":memory:")

    con.execute("""
        CREATE TABLE raw_orders (
        order_id VARCHAR,
        order_status VARCHAR
            CHECK (order_status IN ('delivered', 'shipped')),
        _batch_id VARCHAR,
        _ingested_at TIMESTAMP
        )
    """)

    try:
        with pytest.raises(duckdb.Error):
            ingest(con, landing)

        # Neither CSV file should have been committed.
        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 0

        # No success log should exist.
        assert con.execute(
            "SELECT count(*) FROM ingestion_log"
        ).fetchone()[0] == 0

        # Correct the second CSV.
        create_batch_file(
            landing,
            "orders",
            batch_date,
            "data_1.csv",
            "order_id,order_status\no2,shipped\n",
        )

        processed = ingest(con, landing)

        assert processed == [batch_date]

        assert con.execute(
            "SELECT count(*) FROM raw_orders"
        ).fetchone()[0] == 2

    finally:
        con.close()