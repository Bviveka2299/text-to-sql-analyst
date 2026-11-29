import duckdb

from ai_platform.ingestion.ingest_batch import ingest


def test_ingest_is_idempotent(tmp_path):
    batch = tmp_path / "orders" / "batch_date=2018-01-01"
    batch.mkdir(parents=True)
    (batch / "data_0.csv").write_text("order_id,order_status\no1,delivered\no2,shipped\n")

    con = duckdb.connect(":memory:")
    con.execute("""
        CREATE TABLE raw_orders (
            order_id VARCHAR, order_status VARCHAR,
            _batch_id VARCHAR, _ingested_at TIMESTAMP
        )
    """)

    first = ingest(con, tmp_path)
    second = ingest(con, tmp_path)

    assert first == ["2018-01-01"]
    assert second == []
    assert con.execute("SELECT count(*) FROM raw_orders").fetchone()[0] == 2
    log = con.execute("SELECT source_table, rows_loaded FROM ingestion_log").fetchall()
    assert log == [("raw_orders", 2)]