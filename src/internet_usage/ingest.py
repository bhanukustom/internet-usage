"""Load the usage CSV into DuckDB.

Usage: uv run typer src/internet_usage/ingest.py run dataset.csv
"""

from pathlib import Path
from typing import Annotated

import duckdb
import typer

DEFAULT_DB = Path("usage.duckdb")

SCHEMA = """
CREATE OR REPLACE TABLE sessions (
    username      VARCHAR   NOT NULL,
    mac_address   VARCHAR   NOT NULL,
    start_time    TIMESTAMP NOT NULL,
    usage_seconds INTEGER   NOT NULL,
    upload_kb     DOUBLE    NOT NULL,  -- kilobits
    download_kb   DOUBLE    NOT NULL,  -- kilobits
    -- computed on read: not stored, so it costs no disk space
    total_kb      DOUBLE    GENERATED ALWAYS AS (upload_kb + download_kb) VIRTUAL
)
"""

# DuckDB compresses every column on disk (dictionary/FSST strings, bit-packed times, ALP doubles).
# Rows sorted by start_time give tight zone maps, so time-window scans skip row groups.
# No username index: it doubled the file size, and a scan of the compressed column is as fast.
LOAD = """
INSERT INTO sessions (username, mac_address, start_time, usage_seconds, upload_kb, download_kb)
SELECT
    trim(username),
    trim(mac_address),
    start_time::TIMESTAMP,
    split_part(usage_time, ':', 1)::INTEGER * 3600
        + split_part(usage_time, ':', 2)::INTEGER * 60
        + split_part(usage_time, ':', 3)::INTEGER,
    upload::DOUBLE,
    download::DOUBLE
FROM read_csv($path, header = true, normalize_names = true, all_varchar = true)
ORDER BY start_time
"""


def ingest(con: duckdb.DuckDBPyConnection, csv_path: Path) -> int:
    """Replace the sessions table with the CSV contents atomically; return the row count."""
    con.begin()
    try:
        con.execute(SCHEMA)
        con.execute(LOAD, {"path": str(csv_path)})
        (rows,) = con.execute("SELECT count(*) FROM sessions").fetchone() or (0,)
        con.commit()
    except duckdb.Error:
        con.rollback()  # keep the previous data on any failure
        raise
    con.execute("CHECKPOINT")  # write compressed blocks now and drop space left by the old table
    return rows


app = typer.Typer()


@app.command()
def run(
    file_path: Annotated[
        Path,
        typer.Argument(exists=True, dir_okay=False, readable=True, resolve_path=True),
    ],
    db_path: Annotated[Path, typer.Option(envvar="USAGE_DB")] = DEFAULT_DB,
) -> None:
    """Ingest FILE_PATH (CSV) into the service database."""
    try:
        with duckdb.connect(db_path) as con:
            rows = ingest(con, file_path)
    except duckdb.Error as e:
        typer.echo(f"Ingestion failed: {e}", err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Ingested {rows} rows into {db_path}")
