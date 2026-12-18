from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from internet_usage import main
from internet_usage.ingest import ingest

# Latest session (the default reference time) is 2022-11-30 12:00:00.
CSV = """\
username, mac_address, start_time, usage_time, upload, download
alice,AA:AA:AA:AA:AA:01,2022-11-30 12:00:00,1:00:00,100,50
alice,AA:AA:AA:AA:AA:01,2022-11-25 10:00:00,0:30:00,10,10
alice,AA:AA:AA:AA:AA:01,2022-11-05 00:00:00,0:10:00,1,1
alice,AA:AA:AA:AA:AA:01,2022-10-01 00:00:00,25:00:01,1000,1000
bob,BB:BB:BB:BB:BB:02,2022-11-29 13:00:00,2:00:00,30,20
bob,BB:BB:BB:BB:BB:02,2022-11-10 00:00:00,0:05:00,100,0
carol,CC:CC:CC:CC:CC:03,2022-11-20 08:00:00,0:01:00,75,75
dave,DD:DD:DD:DD:DD:04,2022-10-31 12:00:00,0:01:00,5,5
"""


def write_csv(tmp_path: Path, content: str = CSV) -> Path:
    path = tmp_path / "data.csv"
    path.write_text(content)
    return path


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "usage.duckdb"
    with duckdb.connect(path) as con:
        ingest(con, write_csv(tmp_path))
    return path


def _client(monkeypatch: pytest.MonkeyPatch, path: Path) -> Iterator[TestClient]:
    monkeypatch.setattr(main, "DB_PATH", str(path))
    main._connection.cache_clear()
    with TestClient(main.app) as client:
        yield client
    main._connection.cache_clear()  # release the file handle


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> Iterator[TestClient]:
    yield from _client(monkeypatch, db_path)


@pytest.fixture
def make_client(monkeypatch: pytest.MonkeyPatch):
    gens = []

    def make(path: Path) -> TestClient:
        gen = _client(monkeypatch, path)
        gens.append(gen)
        return next(gen)

    yield make
    for gen in gens:
        next(gen, None)
