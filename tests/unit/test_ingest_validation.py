import pytest

from ai_platform.ingestion.ingest_batch import validate_ingest_options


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