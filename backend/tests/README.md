# Backend Tests

## Run the tests

The tests need PostgreSQL and Redis. From the repository root, `make hybrid-up`
starts both. The suite uses its own database (`TEST_DATABASE_URL`, default
`hnf1b_phenopackets_test`), never the development database.

```bash
# From backend/
make test             # All tests except benchmarks and live-network tests
make test-network     # Tests that call external services (HPO)
make test-benchmark   # Performance benchmarks
make check            # Lint, type check and tests

uv run pytest tests/test_variant_search.py -v   # One file
uv run pytest -k "test_hgvs" -v                 # Tests that match a name
uv run pytest --cov=app --cov-report=html       # Coverage report in htmlcov/
```

Markers are listed in [`pytest.ini`](../pytest.ini). CI
([`ci.yml`](../../.github/workflows/ci.yml)) runs the suite with a coverage
minimum.

To check a complete corpus against the write-path validator, name a database that
holds one:

```bash
PHENOPACKET_CORPUS_DATABASE_URL=postgresql+asyncpg://user:password@host/database \
  uv run pytest tests/test_corpus_schema_conformance.py
```

## Fixtures

[`conftest.py`](conftest.py) provides the shared fixtures:

- `db_session`: a database session. All mutable tables are emptied between tests.
- `async_client`: an HTTP client for the API.
- `test_user`, `viewer_user`, `curator_user`, `admin_user`, and the matching
  `*_headers` for authenticated requests.
- `draft_record`, `published_record`, `clone_in_progress_record`: phenopackets in
  the main workflow states.

## Write a test that can fail

- Seed the data that the test needs. The database starts empty, so an assertion
  inside `if results:` or a loop over the response passes without checking
  anything.
- Assert exact values where the seeded data determines them.
- Do not catch exceptions in a test, and do not call external services. Mock them,
  or mark the test `network`.
- Use `xfail` only for a known defect. An `xfail` test that passes fails the suite
  (`xfail_strict`), so the marker must be removed with the fix.
- Put a new test next to the ones for the same feature, and name it after the
  behaviour it checks.
