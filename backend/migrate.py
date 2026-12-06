"""Apply database/migrations/*.sql in order, and optionally the sample seed.

    python migrate.py              # pending migrations
    python migrate.py --seed       # migrations, then database/seed_sample_data.sql
    python migrate.py --status     # list applied / pending

Reads DATABASE_URL (any postgres:// / postgresql:// form, e.g. straight from Supabase or
Neon). Applied files are recorded in schema_migrations; the migrations are idempotent
anyway, so re-running one is harmless. An advisory lock stops two deploys migrating at once.
"""

import argparse
import asyncio
import hashlib
import os
import sys
from pathlib import Path

import asyncpg

from app.dburl import to_asyncpg_dsn

DB_DIR = Path(os.environ.get("DATABASE_DIR", Path(__file__).resolve().parent.parent / "database"))
MIGRATIONS = DB_DIR / "migrations"
SEED = DB_DIR / "seed_sample_data.sql"
LOCK_KEY = 727_001  # arbitrary, app-wide advisory lock id


async def run(seed: bool, status: bool) -> int:
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    conn = await asyncpg.connect(to_asyncpg_dsn(url), timeout=30)
    try:
        await conn.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                   filename TEXT PRIMARY KEY,
                   checksum TEXT NOT NULL,
                   applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"""
        )
        applied = {
            r["filename"]: r["checksum"]
            for r in await conn.fetch("SELECT * FROM schema_migrations")
        }
        files = sorted(MIGRATIONS.glob("*.sql"))
        pending = [f for f in files if f.name not in applied]

        if status:
            for f in files:
                print(f"{'applied' if f.name in applied else 'PENDING'}  {f.name}")
            return 0

        await conn.execute("SELECT pg_advisory_lock($1)", LOCK_KEY)
        try:
            for f in files:
                sql = f.read_text()
                digest = hashlib.sha256(sql.encode()).hexdigest()
                if f.name in applied:
                    if applied[f.name] != digest:
                        print(f"warning: {f.name} changed since it was applied; not re-running")
                    continue
                print(f"applying {f.name}")
                await conn.execute(sql)  # each file wraps itself in BEGIN/COMMIT
                await conn.execute(
                    "INSERT INTO schema_migrations (filename, checksum) VALUES ($1, $2) "
                    "ON CONFLICT (filename) DO NOTHING",
                    f.name,
                    digest,
                )
            if not pending:
                print("database is up to date")
            if seed:
                print(f"loading {SEED.name}")
                await conn.execute(SEED.read_text())
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", LOCK_KEY)
    finally:
        await conn.close()
    return 0


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--seed", action="store_true", help="also load the sample data (idempotent)")
    p.add_argument("--status", action="store_true", help="list migrations without applying")
    a = p.parse_args()
    sys.exit(asyncio.run(run(a.seed, a.status)))


if __name__ == "__main__":
    main()
