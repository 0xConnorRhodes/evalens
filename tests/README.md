# Tests

This directory contains all tests for the Verkada Equivalent Matcher project.

## Test Organization

- `test_calculate_verkada_equivalents.py` - Unit tests and property-based tests for the matcher module
- `test_integration.py` - Integration tests for the CSV generator with matcher module

## Running Tests

### Run all unit tests and property-based tests:
```bash
uv run tests/test_calculate_verkada_equivalents.py
```

### Run integration tests:
```bash
uv run tests/test_integration.py
```

### Run all tests:
```bash
uv run tests/test_calculate_verkada_equivalents.py && uv run tests/test_integration.py
```

## Test Coverage

The test suite includes:
- 28 unit tests covering all functions
- Property-based tests using hypothesis (100+ iterations each)
- Integration tests verifying end-to-end workflow
- Tests for error handling, edge cases, and correctness properties

All tests validate the requirements and design specifications for the Verkada Equivalent Matcher feature.
