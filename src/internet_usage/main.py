"""Internet Usage Monitoring HTTP API. `*_kb` fields are kilobits; companion fields are human-readable."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from functools import cache
from typing import Annotated

import duckdb
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

DB_PATH = os.environ.get("USAGE_DB", "usage.duckdb")

app = FastAPI(
    title="Internet Usage Monitoring Service",
    version="1.0.0",
    description="Internet usage analytics per user.",
)


def _naive_utc(ts: datetime | None) -> datetime | None:
    """Dataset timestamps are naive; express aware inputs as naive UTC so comparisons are correct."""
    if ts is None or ts.tzinfo is None:
        return ts
    return ts.astimezone(UTC).replace(tzinfo=None)


_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")


def human_bytes(kilobits: float) -> str:
    """Kilobits as decimal (SI) bytes, e.g. 969597574.06 -> '121.20 GB'."""
    size = kilobits * 125  # 1 kilobit = 1000 bits = 125 bytes
    for unit in _UNITS[:-1]:
        if round(abs(size), 2) < 1000:  # compare the rounded value so 999.999 B shows as 1.00 KB
            return f"{size:.2f} {unit}"
        size /= 1000
    return f"{size:.2f} {_UNITS[-1]}"


class TopUsersQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    page: int = Field(1, ge=1)
    size: int = Field(10, ge=1, le=100)
    as_of: datetime | None = Field(
        None, description="End of the 30-day window. Defaults to the latest session in the data."
    )

    _utc = field_validator("as_of")(_naive_utc)


class UserDetailsQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamp: datetime = Field(description="Usage is reported for windows ending at this time.")

    _utc = field_validator("timestamp")(_naive_utc)


class TopUser(BaseModel):
    username: str
    usage_1d_kb: float
    usage_7d_kb: float
    usage_30d_kb: float

    @computed_field
    @property
    def usage_1d(self) -> str:
        return human_bytes(self.usage_1d_kb)

    @computed_field
    @property
    def usage_7d(self) -> str:
        return human_bytes(self.usage_7d_kb)

    @computed_field
    @property
    def usage_30d(self) -> str:
        return human_bytes(self.usage_30d_kb)


class TopUsersPage(BaseModel):
    as_of: datetime | None
    page: int
    size: int
    total: int
    items: list[TopUser]


class WindowUsage(BaseModel):
    sessions: int
    upload_kb: float
    download_kb: float
    total_kb: float

    @computed_field
    @property
    def upload(self) -> str:
        return human_bytes(self.upload_kb)

    @computed_field
    @property
    def download(self) -> str:
        return human_bytes(self.download_kb)

    @computed_field
    @property
    def total(self) -> str:
        return human_bytes(self.total_kb)


class UserDetails(BaseModel):
    username: str
    timestamp: datetime
    last_1d: WindowUsage
    last_7d: WindowUsage
    last_30d: WindowUsage


class Error(BaseModel):
    detail: str


@cache
def _connection() -> duckdb.DuckDBPyConnection:
    # shortcut: one read-only handle per process; stop the server to re-ingest.
    return duckdb.connect(DB_PATH, read_only=True)


def get_db() -> Iterator[duckdb.DuckDBPyConnection]:
    cursor = _connection().cursor()  # per-request cursor: safe across threadpool workers
    try:
        yield cursor
    finally:
        cursor.close()


Db = Annotated[duckdb.DuckDBPyConnection, Depends(get_db)]


@app.exception_handler(duckdb.IOException)
@app.exception_handler(duckdb.CatalogException)
async def db_unavailable(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Usage database unavailable; run the ingestion script first."},
    )


def _since(ts: str, days: int) -> str:
    return f"start_time > {ts} - INTERVAL {days} DAY"


def _sum(col: str, ts: str, days: int) -> str:
    return f"round(coalesce(sum({col}) FILTER (WHERE {_since(ts, days)}), 0), 2)"


def _window(ts: str, days: int) -> str:
    return (
        f"{{'sessions': count(*) FILTER (WHERE {_since(ts, days)}), "
        f"'upload_kb': {_sum('upload_kb', ts, days)}, "
        f"'download_kb': {_sum('download_kb', ts, days)}, "
        f"'total_kb': {_sum('total_kb', ts, days)}}}"
    )


# One round trip: reference time, total user count and the requested page.
TOP_USERS_SQL = f"""
WITH ref AS (SELECT coalesce($as_of::TIMESTAMP, (SELECT max(start_time) FROM sessions)) AS ts),
agg AS (
    SELECT username,
           {_sum("total_kb", "ref.ts", 1)} AS usage_1d_kb,
           {_sum("total_kb", "ref.ts", 7)} AS usage_7d_kb,
           round(sum(total_kb), 2) AS usage_30d_kb
    FROM sessions, ref
    WHERE {_since("ref.ts", 30)} AND start_time <= ref.ts
    GROUP BY username
),
page AS (SELECT * FROM agg ORDER BY usage_30d_kb DESC, username LIMIT $size OFFSET $offset)
SELECT (SELECT ts FROM ref),
       (SELECT count(*) FROM agg),
       coalesce((SELECT list(p ORDER BY p.usage_30d_kb DESC, p.username) FROM page p), [])
"""

# One round trip: existence check plus the three windows.
USER_DETAILS_SQL = f"""
SELECT EXISTS (SELECT 1 FROM sessions WHERE username = $username),
       {_window("$ts", 1)}, {_window("$ts", 7)}, {_window("$ts", 30)}
FROM sessions
WHERE username = $username AND {_since("$ts", 30)} AND start_time <= $ts
"""


@app.get("/top-users", response_model=TopUsersPage, responses={503: {"model": Error}})
def top_users(db: Db, q: Annotated[TopUsersQuery, Query()]) -> TopUsersPage:
    """Users ranked by total usage over the last 30 days, with 1/7/30-day usage."""
    row = db.execute(
        TOP_USERS_SQL, {"as_of": q.as_of, "size": q.size, "offset": (q.page - 1) * q.size}
    ).fetchone()
    assert row is not None  # scalar-only SELECT always returns one row
    ts, total, items = row
    return TopUsersPage(as_of=ts, page=q.page, size=q.size, total=total, items=items)


@app.get(
    "/users/{username}",
    response_model=UserDetails,
    responses={404: {"model": Error}, 503: {"model": Error}},
)
def user_details(db: Db, username: str, q: Annotated[UserDetailsQuery, Query()]) -> UserDetails:
    """Usage of the user with exactly this name in the 1, 7 and 30 days up to `timestamp`."""
    row = db.execute(USER_DETAILS_SQL, {"username": username, "ts": q.timestamp}).fetchone()
    assert row is not None  # aggregate without GROUP BY always returns one row
    found, d1, d7, d30 = row
    if not found:
        raise HTTPException(404, f"User '{username}' not found")
    return UserDetails(username=username, timestamp=q.timestamp, last_1d=d1, last_7d=d7, last_30d=d30)
