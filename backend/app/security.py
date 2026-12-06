import secrets

from fastapi import Header, HTTPException, status

from app.config import get_settings


async def require_admin_key(x_admin_key: str | None = Header(default=None)) -> None:
    """Simple shared-secret check for admin routes. Fails closed when no key is configured."""
    expected = get_settings().admin_api_key
    if not expected or not x_admin_key or not secrets.compare_digest(x_admin_key, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing X-Admin-Key")
