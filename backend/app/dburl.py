"""Accept database URLs exactly as Supabase, Neon or a local Postgres print them.

Hosts hand out libpq-style URLs (postgres://..., ?sslmode=require&channel_binding=...).
The backend needs SQLAlchemy + asyncpg form, and the migration runner needs a plain
asyncpg DSN, so both are derived here from whatever DATABASE_URL holds.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_SCHEMES = ("postgresql+asyncpg", "postgresql+psycopg", "postgresql", "postgres")
# libpq-only parameters asyncpg rejects or does not need.
_DROP = {"channel_binding", "pgbouncer", "options", "connect_timeout", "application_name"}


def _split(url: str):
    parts = urlsplit(url.strip())
    if parts.scheme not in _SCHEMES:
        raise ValueError("DATABASE_URL must be a PostgreSQL URL (postgres:// or postgresql://)")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    return parts, query


def to_sqlalchemy_asyncpg(url: str) -> str:
    """postgresql+asyncpg://... with sslmode mapped to asyncpg's ssl parameter."""
    parts, q = _split(url)
    if "sslmode" in q:
        q.setdefault("ssl", q.pop("sslmode"))
    q = {k: v for k, v in q.items() if k not in _DROP}
    return urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(q, safe="/"), ""))


def to_asyncpg_dsn(url: str) -> str:
    """postgresql://... for asyncpg.connect(), which understands sslmode itself."""
    parts, q = _split(url)
    if "ssl" in q:
        q.setdefault("sslmode", q.pop("ssl"))
    q = {k: v for k, v in q.items() if k not in _DROP}
    return urlunsplit(("postgresql", parts.netloc, parts.path, urlencode(q, safe="/"), ""))
