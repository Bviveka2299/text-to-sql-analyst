from ai_platform.ingestion.ingest_batch import available_batches


def test_available_batches_skips_invalid_calendar_dates(tmp_path):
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