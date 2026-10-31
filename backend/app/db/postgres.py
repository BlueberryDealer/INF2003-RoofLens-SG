"""PostgreSQL connection pool and the two ways the API talks to Postgres.

Why a pool: opening a Postgres connection costs a few milliseconds (TCP, auth,
backend process start). A pool keeps ~10 open and lends them out, so a request
only pays for its query. psycopg also prepares a query on the server after 5
uses per connection; benchmarks/FINDINGS.md (A6) measured that this makes the
live building lookup about 3x faster, and pooled connections keep that benefit.

    read()         a query on public data (silver/gold): no user involved
    as_user(id)    a transaction that tells Postgres who the user is, so the
                   row-level security policies of migration 018 apply
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from psycopg import Connection, errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import settings

# When Postgres is down or restarts (tests/05_resilience.py):
#   timeout=3          a request waits at most 3 s for a connection, then gets HTTP 503
#                      (errors.py), instead of psycopg_pool's default 30 s hang;
#   connect_timeout=3  the same bound on opening a new connection;
#   check=...          before lending a connection, ping it (one empty round trip).
#                      After a restart every pooled connection is dead; without the
#                      check the first request on each would fail. With it, dead
#                      ones are replaced and the API recovers on its own.
#   reconnect_timeout  the pool keeps trying to reconnect in the background, with
#                      exponential backoff, for up to 5 minutes per attempt.
pool = ConnectionPool(
    conninfo=(f"host={settings.pg_host} port={settings.pg_port} dbname={settings.pg_db} "
              f"user={settings.pg_user} password={settings.pg_password} application_name=rooflens-api "
              f"connect_timeout=3"),
    min_size=1,
    max_size=10,                     # below the role's CONNECTION LIMIT 20 (migration 018)
    kwargs={"row_factory": dict_row, "autocommit": True},
    timeout=3.0,
    check=ConnectionPool.check_connection,
    reconnect_timeout=300.0,
    open=False,                      # opened in main.py when the app starts
)


@contextmanager
def read() -> Iterator[Connection]:
    """A connection for read-only queries on silver/gold."""
    with pool.connection() as conn:
        yield conn


@contextmanager
def as_user(user_id: int | None) -> Iterator[Connection]:
    """One transaction, run as this user.

    set_config(..., true) scopes the setting to THIS transaction only, so a
    pooled connection never carries one user's identity into the next request.
    Every query inside is then filtered by row-level security: a missing WHERE
    clause can at worst return the user's own rows, never someone else's."""
    with pool.connection() as conn, conn.transaction():
        conn.execute("SELECT set_config('app.user_id', %s, true)",
                     ("" if user_id is None else str(user_id),))
        yield conn


T = TypeVar("T")


def retrying(fn: Callable[[], T], attempts: int = 4) -> T:
    """Run a whole transaction again if Postgres aborted it to resolve a conflict.

    A deadlock (40P01) or serialization failure (40001) means "you lost a race,
    nothing was written, try again" - the standard response is to retry. Found in
    benchmarks/concurrency.py: when many buyers book the SAME slot at once, the
    exclusion constraint (which inserts, then checks) can make two of them wait
    for each other. On the retry the winner has committed, so the loser gets the
    clean answer: 409 slot taken. fn must open its own transaction."""
    for attempt in range(attempts):
        try:
            return fn()
        except (errors.DeadlockDetected, errors.SerializationFailure):
            if attempt == attempts - 1:
                raise
            time.sleep(random.uniform(0, 0.02 * (attempt + 1)))      # back off a little, randomly
    raise AssertionError("unreachable")
