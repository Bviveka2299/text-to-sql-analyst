def test_package_imports():
    from ai_platform.ingestion import load_raw
    from ai_platform.validation import validate_marts

    assert callable(load_raw.main)
    assert callable(validate_marts.main)
