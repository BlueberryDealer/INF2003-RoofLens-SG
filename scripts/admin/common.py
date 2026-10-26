"""Shared helpers for the admin scripts (backup, restore drill, point-in-time recovery).

Every database command runs INSIDE the database containers with `docker exec`,
so the host needs nothing but Docker and Python (same on Mac and Windows), and
no password is ever put on a command line: the containers already have their
credentials in their environment (POSTGRES_USER, MONGO_INITDB_ROOT_USERNAME, ...
from docker-compose.yml), and the scripts refer to those variables inside the
container ("$POSTGRES_USER").

Backups are written OUTSIDE the repository (default ~/rooflens-backups, or
BACKUP_DIR in .env), so a dump can never be committed by accident.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def env() -> dict:
    """os.environ, plus anything in the repo's .env that the environment doesn't set."""
    out = dict(os.environ)
    f = REPO / ".env"
    if f.exists():
        for line in f.read_text().splitlines():
            m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
            if m and m.group(1) not in out:
                out[m.group(1)] = m.group(2).strip('"').strip("'")
    return out


ENV = env()
PG = ENV.get("PG_CONTAINER", "rooflens-postgres")
MONGO = ENV.get("MONGO_CONTAINER", "rooflens-mongodb")


def backup_root() -> Path:
    root = Path(ENV.get("BACKUP_DIR") or Path.home() / "rooflens-backups").expanduser().resolve()
    if root == REPO or REPO in root.parents:
        sys.exit(f"BACKUP_DIR {root} is inside the repository; choose a folder outside it.")
    root.mkdir(parents=True, exist_ok=True)
    return root


def dexec(container: str, script: str, *, user: str | None = None, stdin=None, stdout=None,
          check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    """Run a bash script inside a container."""
    cmd = ["docker", "exec"] + (["-i"] if stdin is not None else []) + (["-u", user] if user else []) \
        + [container, "bash", "-c", script]
    r = subprocess.run(cmd, stdin=stdin, stdout=stdout if stdout is not None else (subprocess.PIPE if capture else None),
                       stderr=subprocess.PIPE, check=False)
    if check and r.returncode != 0:
        err = r.stderr.decode(errors="replace").strip()
        raise RuntimeError(f"command failed in {container} (exit {r.returncode}):\n  {script[:300]}\n  {err[-1500:]}")
    return r


# psql against the live database, as the owner role, from inside the container.
# -X: ignore any psqlrc; ON_ERROR_STOP: a failing statement fails the script.
PSQL = 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "{db}" -At'


def sql(query: str, db: str = '$POSTGRES_DB', *, extra: str = "") -> str:
    """One query on the live Postgres; returns stdout (unaligned, tuples only)."""
    q = query.replace("'", "'\"'\"'")                    # embed in a single-quoted bash string
    r = dexec(PG, f"{PSQL.format(db=db)} {extra} -c '{q}'", user="postgres", capture=True)
    return r.stdout.decode().strip()


def sql_json(query: str, db: str = '$POSTGRES_DB'):
    out = sql(query, db)
    return json.loads(out) if out else None


# Exact row counts of every table and materialised view in our schemas, in ONE
# query (query_to_xml runs a count(*) per relation inside the server).
COUNT_TABLES = """
SELECT json_object_agg(n.nspname || '.' || c.relname,
       (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname),
                                            false, true, '')))[1]::text::bigint ORDER BY 1)
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname IN ('bronze', 'silver', 'gold', 'app') AND c.relkind IN ('r', 'p', 'm') AND NOT c.relispartition
"""

MONGO_SHELL = 'mongosh --quiet -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin'


def mongo_eval(js: str, db: str = '$MONGO_INITDB_DATABASE') -> str:
    q = js.replace("'", "'\"'\"'")
    r = dexec(MONGO, f'{MONGO_SHELL} "{db}" --eval \'{q}\'', capture=True)
    return r.stdout.decode().strip()


MONGO_COUNTS = ("JSON.stringify(Object.fromEntries(db.getCollectionNames().filter(n => !n.startsWith('system.'))"
                ".sort().map(n => [n, db.getCollection(n).countDocuments({})])))")


@contextmanager
def step(label: str, timings: dict):
    """Print a step, time it, and keep the time for the summary."""
    print(f"  {label} ...", end="", flush=True)
    t0 = time.perf_counter()
    yield
    timings[label] = time.perf_counter() - t0
    print(f" {timings[label]:.1f} s")


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)
