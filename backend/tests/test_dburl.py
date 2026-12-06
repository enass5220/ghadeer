import pytest

from app.dburl import to_asyncpg_dsn, to_sqlalchemy_asyncpg


def test_supabase_pooler_url():
    url = "postgresql://postgres.abc:pw@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
    assert to_sqlalchemy_asyncpg(url) == (
        "postgresql+asyncpg://postgres.abc:pw@aws-0-eu-central-1.pooler.supabase.com:5432/postgres"
    )


def test_neon_url_with_libpq_params():
    url = "postgres://u:pw@ep-x.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"
    assert to_sqlalchemy_asyncpg(url) == (
        "postgresql+asyncpg://u:pw@ep-x.eu-central-1.aws.neon.tech/neondb?ssl=require"
    )
    assert (
        to_asyncpg_dsn(url)
        == "postgresql://u:pw@ep-x.eu-central-1.aws.neon.tech/neondb?sslmode=require"
    )


def test_already_asyncpg_and_unix_socket_untouched():
    url = "postgresql+asyncpg://postgres@/floodguard?host=/tmp/pg&port=5433"
    assert to_sqlalchemy_asyncpg(url) == url
    assert to_asyncpg_dsn(url) == "postgresql://postgres@/floodguard?host=/tmp/pg&port=5433"


def test_rejects_non_postgres():
    with pytest.raises(ValueError):
        to_sqlalchemy_asyncpg("mysql://u@h/db")
