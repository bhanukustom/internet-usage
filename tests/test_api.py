from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from internet_usage.ingest import ingest
from internet_usage.main import human_bytes

from .conftest import CSV, write_csv

# ---- /top-users ---------------------------------------------------------------


def test_top_users_default_reference_time(client: TestClient) -> None:
    r = client.get("/top-users")
    assert r.status_code == 200
    assert r.json() == {
        "as_of": "2022-11-30T12:00:00",
        "page": 1,
        "size": 10,
        "total": 3,  # dave's only session is exactly 30 days old: excluded
        "items": [
            {
                "username": "alice",
                "usage_1d_kb": 150.0,
                "usage_7d_kb": 170.0,
                "usage_30d_kb": 172.0,
                "usage_1d": "18.75 KB",
                "usage_7d": "21.25 KB",
                "usage_30d": "21.50 KB",
            },
            # bob and carol tie on 30 days: ordered by username
            {
                "username": "bob",
                "usage_1d_kb": 50.0,
                "usage_7d_kb": 50.0,
                "usage_30d_kb": 150.0,
                "usage_1d": "6.25 KB",
                "usage_7d": "6.25 KB",
                "usage_30d": "18.75 KB",
            },
            {
                "username": "carol",
                "usage_1d_kb": 0.0,
                "usage_7d_kb": 0.0,
                "usage_30d_kb": 150.0,
                "usage_1d": "0.00 B",
                "usage_7d": "0.00 B",
                "usage_30d": "18.75 KB",
            },
        ],
    }


def test_top_users_pagination(client: TestClient) -> None:
    pages = [client.get("/top-users", params={"page": p, "size": 2}).json() for p in (1, 2, 3)]
    assert [[u["username"] for u in p["items"]] for p in pages] == [["alice", "bob"], ["carol"], []]
    assert {p["total"] for p in pages} == {3}


def test_top_users_explicit_as_of(client: TestClient) -> None:
    body = client.get("/top-users", params={"as_of": "2022-11-01T00:00:00"}).json()
    assert body["as_of"] == "2022-11-01T00:00:00"
    assert [(u["username"], u["usage_30d_kb"]) for u in body["items"]] == [("dave", 10.0)]


def test_top_users_timezone_aware_as_of(client: TestClient) -> None:
    # 2022-11-30 17:30+05:30 == 12:00 UTC, so alice's 12:00 session is included
    body = client.get("/top-users", params={"as_of": "2022-11-30T17:30:00+05:30"}).json()
    assert body["as_of"] == "2022-11-30T12:00:00"
    assert body["items"][0]["usage_1d_kb"] == 150.0


def test_top_users_no_usage_in_window(client: TestClient) -> None:
    body = client.get("/top-users", params={"as_of": "2000-01-01T00:00:00"}).json()
    assert body["total"] == 0
    assert body["items"] == []


def test_top_users_empty_database(tmp_path: Path, make_client) -> None:
    db = tmp_path / "empty.duckdb"
    with duckdb.connect(db) as con:
        ingest(con, write_csv(tmp_path, CSV.splitlines()[0] + "\n"))
    body = make_client(db).get("/top-users").json()
    assert body == {"as_of": None, "page": 1, "size": 10, "total": 0, "items": []}


def test_top_users_validation(client: TestClient) -> None:
    for params in ({"page": 0}, {"size": 0}, {"size": 101}, {"as_of": "garbage"}, {"unknown": 1}):
        assert client.get("/top-users", params=params).status_code == 422, params


# ---- /users/{username} --------------------------------------------------------


def test_user_details(client: TestClient) -> None:
    r = client.get("/users/alice", params={"timestamp": "2022-11-30T12:00:00"})
    assert r.status_code == 200
    assert r.json() == {
        "username": "alice",
        "timestamp": "2022-11-30T12:00:00",
        "last_1d": {
            "sessions": 1,
            "upload_kb": 100.0,
            "download_kb": 50.0,
            "total_kb": 150.0,
            "upload": "12.50 KB",
            "download": "6.25 KB",
            "total": "18.75 KB",
        },
        "last_7d": {
            "sessions": 2,
            "upload_kb": 110.0,
            "download_kb": 60.0,
            "total_kb": 170.0,
            "upload": "13.75 KB",
            "download": "7.50 KB",
            "total": "21.25 KB",
        },
        "last_30d": {
            "sessions": 3,
            "upload_kb": 111.0,
            "download_kb": 61.0,
            "total_kb": 172.0,
            "upload": "13.88 KB",
            "download": "7.62 KB",
            "total": "21.50 KB",
        },
    }


def test_user_details_excludes_sessions_after_timestamp(client: TestClient) -> None:
    body = client.get("/users/alice", params={"timestamp": "2022-11-30T11:59:59"}).json()
    assert body["last_1d"]["sessions"] == 0
    assert body["last_30d"]["total_kb"] == 22.0


def test_user_details_timezone_aware(client: TestClient) -> None:
    body = client.get("/users/alice", params={"timestamp": "2022-11-30T07:00:00-05:00"}).json()
    assert body["timestamp"] == "2022-11-30T12:00:00"
    assert body["last_1d"]["total_kb"] == 150.0


def test_user_details_known_user_without_usage(client: TestClient) -> None:
    body = client.get("/users/dave", params={"timestamp": "2022-11-30T12:00:00"}).json()
    zero = {
        "sessions": 0,
        "upload_kb": 0.0,
        "download_kb": 0.0,
        "total_kb": 0.0,
        "upload": "0.00 B",
        "download": "0.00 B",
        "total": "0.00 B",
    }
    assert (body["last_1d"], body["last_7d"], body["last_30d"]) == (zero, zero, zero)


def test_user_details_exact_name_only(client: TestClient) -> None:
    for name in ("Alice", "ali", "nobody"):
        r = client.get(f"/users/{name}", params={"timestamp": "2022-11-30T12:00:00"})
        assert r.status_code == 404
        assert r.json() == {"detail": f"User '{name}' not found"}


def test_user_details_validation(client: TestClient) -> None:
    assert client.get("/users/alice").status_code == 422
    assert client.get("/users/alice", params={"timestamp": "nope"}).status_code == 422


# ---- database errors ----------------------------------------------------------


UNAVAILABLE = {"detail": "Usage database unavailable; run the ingestion script first."}


def test_missing_database_file(tmp_path: Path, make_client) -> None:
    client = make_client(tmp_path / "missing.duckdb")
    r = client.get("/top-users")
    assert (r.status_code, r.json()) == (503, UNAVAILABLE)


def test_database_without_sessions_table(tmp_path: Path, make_client) -> None:
    db = tmp_path / "blank.duckdb"
    duckdb.connect(db).close()
    client = make_client(db)
    for url in ("/top-users", "/users/alice?timestamp=2022-11-30T12:00:00"):
        r = client.get(url)
        assert (r.status_code, r.json()) == (503, UNAVAILABLE)


# ---- human-readable units -----------------------------------------------------


@pytest.mark.parametrize(
    ("kilobits", "expected"),
    [
        (0, "0.00 B"),
        (0.008, "1.00 B"),  # 1 kilobit = 125 bytes
        (8, "1.00 KB"),
        (7.99996, "1.00 KB"),  # 999.995 B rounds up into the next unit
        (969_597_574.06, "121.20 GB"),
        (8e9, "1.00 TB"),
        (8e12, "1.00 PB"),
        (8e15, "1000.00 PB"),  # largest unit keeps growing
    ],
)
def test_human_bytes(kilobits: float, expected: str) -> None:
    assert human_bytes(kilobits) == expected
