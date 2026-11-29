.PHONY: setup load dbt validate test build

setup:
	pip install -r requirements.txt
	pip install -e .

load:
	python -m ai_platform.ingestion.load_raw

dbt:
	cd transform && dbt seed --profiles-dir . && dbt run --profiles-dir . && dbt test --profiles-dir .

validate:
	python -m ai_platform.validation.validate_marts

test:
	pytest

build: load dbt validate

.PHONY: simulate ingest

simulate:
	python scripts/simulate_batches.py

ingest:
	python -m ai_platform.ingestion.ingest_batch
