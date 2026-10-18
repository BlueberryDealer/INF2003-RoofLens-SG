"""Set the password of the API's database role from .env (run once per machine).

Usage (repo root, Postgres running, migration 018 applied, venv active):
    python scripts/setup/set_app_password.py

Why a script and not the migration: migrations are committed to git, and a
password in git is a leaked password. The role is created by migration 018
without a password (so it cannot log in yet); this sets APP_PG_PASSWORD from
the git-ignored .env. Roles are not part of pg_dump, so a database restored on
another machine needs migration 018 and this script run there too.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from psycopg import sql

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "etl"))
from load_bronze_resale import connect  # noqa: E402

load_dotenv(REPO_ROOT / ".env")
user = os.getenv("APP_PG_USER", "rooflens_app")
password = os.getenv("APP_PG_PASSWORD")
if not password or password.startswith("change_me"):
    sys.exit("Set APP_PG_PASSWORD in .env to a real password first.")

with connect() as pg:                       # as the admin user from .env
    pg.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(user), sql.Literal(password)))
    pg.commit()
print(f"Password set for role {user}. The API connects with APP_PG_USER / APP_PG_PASSWORD.")
