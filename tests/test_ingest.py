from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from internet_usage.ingest import app, ingest

from .conftest import CSV, write_csv

runner = CliRunner()


def rows(db: Path) -> list[tuple]:
    with duckdb.connect(db, read_only=True) as con:
        return con.execute("SELECT * FROM sessions").fetchall()


def test_ingest_parses_and_sorts(tmp_path: Path) -> None:
    with duckdb.connect(tmp_path / "u.duckdb") as con:
        assert ingest(con, write_csv(tmp_path)) == 8
        data = con.execute("SELECT * FROM sessions").fetchall()
    assert [r[2] for r in data] == sorted(r[2] for r in data)  # ordered by start_time
    alice_old = data[0]
    assert alice_old[0] == "alice"  # header/value whitespace trimmed
    assert alice_old[3] == 25 * 3600 + 1  # usage_time over 24h parsed to seconds
    assert alice_old[4:] == (1000.0, 1000.0, 2000.0)  # upload, download, computed total kb


def test_ingest_replaces_existing_data(tmp_path: Path) -> None:
    db = tmp_path / "u.duckdb"
    with duckdb.connect(db) as con:
        ingest(con, write_csv(tmp_path))
        small = tmp_path / "small.csv"
        small.write_text(CSV.splitlines()[0] + "\nzed,ZZ,2022-11-01 00:00:00,0:00:01,1,2\n")
        assert ingest(con, small) == 1


def test_ingest_header_only_csv(tmp_path: Path) -> None:
    with duckdb.connect(tmp_path / "u.duckdb") as con:
        assert ingest(con, write_csv(tmp_path, CSV.splitlines()[0] + "\n")) == 0


def test_cli_run(tmp_path: Path) -> None:
    db = tmp_path / "u.duckdb"
    result = runner.invoke(app, [str(write_csv(tmp_path)), "--db-path", str(db)])
    assert result.exit_code == 0, result.output
    assert "Ingested 8 rows" in result.output
    assert len(rows(db)) == 8


def test_cli_db_path_from_env(tmp_path: Path) -> None:
    db = tmp_path / "env.duckdb"
    result = runner.invoke(app, [str(write_csv(tmp_path))], env={"USAGE_DB": str(db)})
    assert result.exit_code == 0, result.output
    assert len(rows(db)) == 8


def test_cli_missing_file(tmp_path: Path) -> None:
    result = runner.invoke(app, [str(tmp_path / "nope.csv")])
    assert result.exit_code == 2
    assert "does not exist" in result.output


@pytest.mark.parametrize(
    "bad_row",
    [
        "eve,EE,2022-11-01 00:00:00,0:00:01,not-a-number,1",  # bad number
        "eve,EE,yesterday,0:00:01,1,1",  # bad timestamp
        "eve,EE,2022-11-01 00:00:00,abc,1,1",  # bad duration
        ",EE,2022-11-01 00:00:00,0:00:01,1,1",  # missing username
    ],
)
def test_cli_bad_data_fails_and_keeps_previous_data(tmp_path: Path, bad_row: str) -> None:
    db = tmp_path / "u.duckdb"
    assert runner.invoke(app, [str(write_csv(tmp_path)), "--db-path", str(db)]).exit_code == 0

    bad = tmp_path / "bad.csv"
    bad.write_text(CSV + bad_row + "\n")
    result = runner.invoke(app, [str(bad), "--db-path", str(db)])

    assert result.exit_code == 1
    assert "Ingestion failed" in result.output
    assert len(rows(db)) == 8  # rolled back


def test_cli_missing_column(tmp_path: Path) -> None:
    bad = write_csv(tmp_path, "username,start_time\nalice,2022-11-01 00:00:00\n")
    result = runner.invoke(app, [str(bad), "--db-path", str(tmp_path / "u.duckdb")])
    assert result.exit_code == 1
    assert "Ingestion failed" in result.output
