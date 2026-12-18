"""Benchmark ingestion, storage and API query latency at increasing data sizes.

Usage: uv run python scripts/benchmark.py [--rows 1000000 --rows 10000000] [--svg docs/benchmark.svg]

Synthetic data mimics the real dataset: ~100 sessions per user over 60 days. Queries are the exact SQL the
API runs, timed against a read-only connection like the server uses (HTTP overhead excluded).
"""

import os
import platform
import statistics
import tempfile
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Annotated

import duckdb
import typer
from rich.console import Console
from rich.table import Table

from internet_usage.ingest import SCHEMA, ingest
from internet_usage.main import TOP_USERS_SQL, USER_DETAILS_SQL

GENERATE = """
INSERT INTO sessions (username, mac_address, start_time, usage_seconds, upload_kb, download_kb)
SELECT 'user' || (hash(i) % $users),
       'AA:BB:CC:DD:EE:FF',
       TIMESTAMP '2022-11-01' + to_seconds((hash(i * 7) % (60 * 86400))::BIGINT),
       (hash(i * 3) % 20000)::INTEGER,
       10000 + (hash(i * 5) % 10000000) / 1.0,
       10000 + (hash(i * 11) % 10000000) / 1.0
FROM range($rows) t(i)
ORDER BY 3
"""
TS = datetime(2022, 12, 15)
THREADS = 16


def median_ms(fn: Callable[[], object], runs: int = 15) -> float:
    fn()  # warm-up
    times = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        times.append(time.perf_counter() - start)
    return statistics.median(times) * 1000


def throughput(con: duckdb.DuckDBPyConnection, users: int, requests: int = 400) -> float:
    """User-details requests/second with THREADS concurrent cursors (like the threadpool server)."""

    def one(i: int) -> object:
        cursor = con.cursor()
        try:
            return cursor.execute(USER_DETAILS_SQL, {"username": f"user{i % users}", "ts": TS}).fetchone()
        finally:
            cursor.close()

    with ThreadPoolExecutor(THREADS) as pool:
        start = time.perf_counter()
        list(pool.map(one, range(requests)))
        return requests / (time.perf_counter() - start)


def measure(db: Path, users: int, load_s: float) -> list[str]:
    with duckdb.connect(db, read_only=True) as con:
        rows = con.execute("SELECT count(*) FROM sessions").fetchone() or (0,)
        user = con.execute("SELECT username FROM sessions LIMIT 1").fetchone() or ("",)
        last_page = max(users - 10, 0)

        def q(sql: str, params: dict) -> Callable[[], object]:
            return lambda: con.execute(sql, params).fetchone()

        top = median_ms(q(TOP_USERS_SQL, {"as_of": None, "size": 10, "offset": 0}))
        deep = median_ms(q(TOP_USERS_SQL, {"as_of": None, "size": 10, "offset": last_page}))
        detail = median_ms(q(USER_DETAILS_SQL, {"username": user[0], "ts": TS}))
        rps = throughput(con, users)
    return [
        f"{rows[0]:,}",
        f"{users:,}",
        f"{db.stat().st_size / 2**20:,.1f} MiB",
        f"{load_s:.1f} s",
        f"{top:.1f} ms",
        f"{deep:.1f} ms",
        f"{detail:.1f} ms",
        f"{rps:,.0f}",
    ]


def main(
    rows: Annotated[list[int] | None, typer.Option(help="Synthetic sizes to test (repeatable).")] = None,
    dataset: Annotated[Path, typer.Option(help="Real dataset, ingested from CSV.")] = Path("dataset.csv"),
    svg: Annotated[Path, typer.Option(help="Where to save the results image.")] = Path("docs/benchmark.svg"),
) -> None:
    """Run the benchmark, print a table and save it as an SVG image."""
    table = Table(title="Internet Usage Service benchmark", title_style="bold")
    for col in ("rows", "users", "db size", "load", "top-users p1", "top-users last", "user details"):
        table.add_column(col, justify="right")
    table.add_column(f"user details req/s ({THREADS} threads)", justify="right")

    console = Console(record=True, width=130)
    with tempfile.TemporaryDirectory() as tmp:
        if dataset.exists():
            db = Path(tmp) / "real.duckdb"
            start = time.perf_counter()
            with duckdb.connect(db) as con:
                ingest(con, dataset)
                (users,) = con.execute("SELECT count(DISTINCT username) FROM sessions").fetchone() or (0,)
            table.add_row(*measure(db, users, time.perf_counter() - start), end_section=True)
            console.log(f"measured {dataset} (CSV ingest)")

        for n in rows or [1_000_000, 10_000_000, 50_000_000]:
            db = Path(tmp) / f"synthetic_{n}.duckdb"
            start = time.perf_counter()
            with duckdb.connect(db) as con:
                con.execute(SCHEMA)
                con.execute(GENERATE, {"rows": n, "users": max(n // 100, 1)})
                con.execute("CHECKPOINT")
            table.add_row(*measure(db, max(n // 100, 1), time.perf_counter() - start))
            console.log(f"measured {n:,} synthetic rows")
            db.unlink()

    machine = (
        f"{platform.machine()}, {os.cpu_count()} CPUs, {platform.system()} · DuckDB {duckdb.__version__}"
    )
    table.caption = f"median of 15 runs, query time excluding HTTP · {machine}"
    console.print(table)
    svg.parent.mkdir(parents=True, exist_ok=True)
    console.save_svg(str(svg), title="make benchmark")
    console.print(f"saved {svg}")


if __name__ == "__main__":
    typer.run(main)
