"""SQLite-backed cache for MCP pricing responses."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from rich.console import Console
from sqlalchemy import select

from tfcost.config import CACHE_TTL_SECONDS
from tfcost.db.models import PriceCache, get_session

console = Console(stderr=True)


def _make_key(cloud: str, service: str, region: str, filters: dict[str, Any]) -> str:
    filters_hash = hashlib.sha256(
        json.dumps(filters, sort_keys=True).encode()
    ).hexdigest()[:16]
    return f"{cloud}:{service}:{region}:{filters_hash}"


def cache_get(
    cloud: str,
    service: str,
    region: str,
    filters: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Return cached payload if fresh. Returns stale value with warning if
    MCP is unreachable (caller must pass allow_stale=True in that case).
    """
    key = _make_key(cloud, service, region, filters)
    now = datetime.now(timezone.utc)

    with get_session() as session:
        row = session.scalar(select(PriceCache).where(PriceCache.cache_key == key))
        if row is None:
            return None
        if row.expires_at.replace(tzinfo=timezone.utc) > now:
            return json.loads(row.payload)
        # stale — return None so caller fetches fresh
        return None


def cache_get_stale(
    cloud: str,
    service: str,
    region: str,
    filters: dict[str, Any],
) -> dict[str, Any] | None:
    """Return most recent cached value regardless of TTL (fallback on MCP failure)."""
    key = _make_key(cloud, service, region, filters)
    with get_session() as session:
        row = session.scalar(select(PriceCache).where(PriceCache.cache_key == key))
        if row:
            console.print(
                f"[yellow]⚠ Using stale cache for {service}/{region} "
                f"(fetched {row.fetched_at.date()})[/yellow]"
            )
            return json.loads(row.payload)
    return None


def cache_set(
    cloud: str,
    service: str,
    region: str,
    filters: dict[str, Any],
    payload: dict[str, Any],
) -> None:
    """Store a fresh pricing response in cache."""
    key = _make_key(cloud, service, region, filters)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=CACHE_TTL_SECONDS)

    with get_session() as session:
        row = session.scalar(select(PriceCache).where(PriceCache.cache_key == key))
        if row:
            row.payload = json.dumps(payload)
            row.fetched_at = now
            row.expires_at = expires
        else:
            session.add(PriceCache(
                cache_key=key,
                service=service,
                region=region,
                payload=json.dumps(payload),
                fetched_at=now,
                expires_at=expires,
            ))
        session.commit()