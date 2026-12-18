# Internet Usage Monitoring Service

HTTP service that returns internet usage analytics per user, built on **FastAPI + DuckDB**, with a
**Typer** ingestion script. Usage is stored in **kilobits (kb)**, as in the source dataset. API responses
return each value both as a `*_kb` number and as a human-readable string.

## Tech choices

| Concern | Choice | Why |
|---|---|---|
| API | FastAPI + pydantic | Typed request/response models, validation, auto-generated OpenAPI docs |
| Database | DuckDB (embedded file `usage.duckdb`) | Columnar, vectorised aggregation over time windows; no server to run |
| Ingestion | Typer CLI | `typer ingest.py run <file>` as required |
| Tooling | uv, ruff, ty, pytest + pytest-cov | Lint, type-check, 100% statement + branch coverage enforced |

### Database model

```sql
CREATE TABLE sessions (
    username      VARCHAR   NOT NULL,
    mac_address   VARCHAR   NOT NULL,
    start_time    TIMESTAMP NOT NULL,
    usage_seconds INTEGER   NOT NULL,   -- "H:MM:SS" parsed to seconds
    upload_kb     DOUBLE    NOT NULL,
    download_kb   DOUBLE    NOT NULL,
    total_kb      DOUBLE    GENERATED ALWAYS AS (upload_kb + download_kb) VIRTUAL  -- not stored
);
```

### Storage

DuckDB stores the table compressed, column by column: usernames and MAC addresses use dictionary + FSST,
timestamps and durations are bit-packed, and upload/download use ALP float compression. The 7.9 MB CSV
becomes a **2.3 MB** `usage.duckdb`. `total_kb` is a virtual column computed when read, and there is no
username index: the index more than doubled the file size, and benchmarks showed no speed gain at this
data size (both endpoints answer in about 2–3 ms either way).

Performance notes:
- Rows are stored **sorted by `start_time`**, so DuckDB zone maps skip row groups outside the queried
  window.
- **One database round trip per request.** `/top-users` computes the reference time, total count and the
  page in a single query using conditional aggregates (`sum(...) FILTER (WHERE ...)`), so the 1/7/30-day
  figures come from one scan. `/users/{username}` returns the existence check plus all three windows in one
  query.
- The API holds one read-only connection per process and opens a cursor per request.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) (Python 3.15 is installed automatically) and `make`.

```bash
make install      # install dependencies
make ingest       # load dataset.csv into usage.duckdb
make run          # serve the API on http://localhost:8000
```

Then try it:

```bash
curl 'http://localhost:8000/top-users?page=1&size=5'
curl 'http://localhost:8000/users/gutturalTuna3?timestamp=2022-11-30T00:00:00'
```

Interactive docs: http://localhost:8000/docs. The OpenAPI spec is in [`openapi.json`](openapi.json).

## Make targets

Run `make` (or `make help`) to list them.

| Target | What it does |
|---|---|
| `make install` | Install dependencies (`uv sync`) |
| `make ingest` | Load `DATA` (default `dataset.csv`) into `DB` (default `usage.duckdb`) |
| `make run` | Start the API in production mode on `PORT` (default 8000) |
| `make dev` | Start the API with auto-reload |
| `make test` | Run the tests; fails below 100% statement + branch coverage; refreshes the HTML report in `htmlcov/` |
| `make lint` | `ruff check` + `ruff format --check` |
| `make format` | Auto-fix lint issues and format the code |
| `make typecheck` | `ty check` |
| `make check` | lint + typecheck + test (run this before committing) |
| `make openapi` | Regenerate `openapi.json` after changing the API |
| `make benchmark` | Benchmark real + synthetic data (1M/10M/50M rows) and save `docs/benchmark.svg` |
| `make clean` | Delete the database and caches |

Variables can be overridden per command:

```bash
make ingest DATA=other.csv DB=other.duckdb
make run DB=other.duckdb PORT=9000
```

## Ingestion details

`make ingest` runs `uv run typer src/internet_usage/ingest.py run dataset.csv`. The script is also
installed as `uv run internet-usage-ingest <file> [--db-path PATH]`; the database path can be set with
the `USAGE_DB` environment variable.

Ingestion is atomic: it replaces the `sessions` table in one transaction. Any malformed row (bad number,
timestamp or duration, missing value, missing column) aborts it with exit code 1 and keeps the previous
data. **Stop the API before re-ingesting**, because the running API keeps the database file open.

## API

### `GET /top-users`: top users by usage in the last 30 days (paginated)

| Query param | Default | Description |
|---|---|---|
| `page` | 1 | ≥ 1 |
| `size` | 10 | 1–100 |
| `as_of` | latest session in the data | End of the window (ISO 8601; timezone-aware values are converted to UTC) |

Users are ranked by 30-day usage, descending, with ties broken by username. A window of *N days* is
`(as_of − N days, as_of]`, matched on session `start_time`. The default `as_of` is the latest session
because the dataset is historical (2022), so a window ending "now" would be empty.

```json
{
  "as_of": "2022-12-29T14:29:37", "page": 1, "size": 2, "total": 998,
  "items": [
    {"username": "gutturalTuna3", "usage_1d_kb": 0.0, "usage_7d_kb": 0.0, "usage_30d_kb": 969597574.06,
     "usage_1d": "0.00 B", "usage_7d": "0.00 B", "usage_30d": "121.20 GB"},
    {"username": "eagerWigeon4", "usage_1d_kb": 0.0, "usage_7d_kb": 16111627.06, "usage_30d_kb": 876808144.54,
     "usage_1d": "0.00 B", "usage_7d": "2.01 GB", "usage_30d": "109.60 GB"}
  ]
}
```

### `GET /users/{username}?timestamp=...`: one user's usage up to a timestamp

Exact, case-sensitive name match. `timestamp` is required. The response covers the 1, 7 and 30 days
ending at `timestamp`.

```json
{
  "username": "gutturalTuna3", "timestamp": "2022-11-30T00:00:00",
  "last_1d":  {"sessions": 4,   "upload_kb": 15372195.73,  "download_kb": 25163517.0,   "total_kb": 40535712.73,
               "upload": "1.92 GB",  "download": "3.15 GB",  "total": "5.07 GB"},
  "last_7d":  {"sessions": 23,  "upload_kb": 120052672.72, "download_kb": 145707090.19, "total_kb": 265759762.91,
               "upload": "15.01 GB", "download": "18.21 GB", "total": "33.22 GB"},
  "last_30d": {"sessions": 109, "upload_kb": 577793418.83, "download_kb": 584942250.64, "total_kb": 1162735669.47,
               "upload": "72.22 GB", "download": "73.12 GB", "total": "145.34 GB"}
}
```

### Units

`*_kb` fields are raw kilobits (numbers, for sorting and arithmetic). Each has a human-readable companion
(`usage_30d`, `upload`, `total`, ...) in decimal bytes: 1 kilobit = 125 bytes, and units step by 1000
(`B`, `KB`, `MB`, `GB`, `TB`, `PB`) with two decimals, as ISPs bill. Example: 969,597,574 kb = `121.20 GB`.

### Errors

| Status | When |
|---|---|
| 404 | `/users/{username}`: no user with that exact name |
| 422 | Invalid or unknown query parameters (pydantic validation) |
| 503 | Database file or `sessions` table missing (run the ingestion first) |

## Benchmark and scale

![Benchmark results](docs/benchmark.svg)

Reproduce with `make benchmark` (about 2 minutes; `uv run python scripts/benchmark.py --rows 1000000` for a
single size). [`scripts/benchmark.py`](scripts/benchmark.py) ingests the real `dataset.csv`, then generates
synthetic data shaped like it (about 100 sessions per user over 60 days). It times the exact SQL the API
runs against a read-only connection, as the server does (HTTP overhead not included), and measures
user-details throughput with 16 concurrent cursors.

What the numbers mean:

| Scale | Verdict |
|---|---|
| Up to ~1M sessions / 10k users | Comfortable: every request under 10 ms, thousands of requests/s |
| ~10M sessions / 100k users | Fine for internal or dashboard traffic: `/top-users` ~80 ms, user details ~11 ms, but only ~70 req/s |
| ~50M sessions / 500k users | Works, but `/top-users` takes ~400 ms per request and throughput is low |

Why it slows down, and what to change when you get there:
- **`/top-users` re-aggregates the whole 30-day window on every request** (cost grows with sessions in the
  window), and later pages cost the same as page 1. The data only changes on ingest, so the next step is to
  precompute per-user daily totals, or cache each `(as_of, page, size)` response until the next ingest.
- **User details scans the 30-day window** because there is no username index (it doubled the file size and
  didn't help at 100k rows). At 10M+ rows, add the index back or store rows sorted by `(username, start_time)`.
- **Concurrency is limited by CPU, not threads:** DuckDB already runs each query on all cores, so parallel
  requests compete for the same cores. Scale reads with more processes (`fastapi run --workers N`; each opens
  its own read-only connection) or more machines sharing a copy of the database file.
- **Writes:** ingestion replaces the whole table and needs the API stopped. Continuous or real-time
  ingestion would need an append path or a server database (for example Postgres or ClickHouse).

## Coverage report

Every test run prints a per-file coverage table and rewrites the HTML report in [`htmlcov/`](htmlcov/index.html),
which is committed so the latest coverage can be browsed without running anything. Open it with
`open htmlcov/index.html`: green lines ran, red lines were missed, yellow branches went only one way.
Commit the refreshed `htmlcov/` along with code changes.
