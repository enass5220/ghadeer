"""Historical rain at the time of each flood observation, from the keyless Open-Meteo APIs.

A citizen report says "this road is flooded now"; to learn from it the model needs the rain
that caused it. For each event time this module returns, at the event's location:

    precipitation_1h_mm   rain in the hour that contains the event
    precipitation_3h_mm   that hour and the two before it
    precipitation_24h_mm  that hour and the 23 before it
    precipitation_72h_mm  that hour and the 71 before it (water lingers for days)
    soil_moisture_m3m3    topsoil moisture in that hour

Open-Meteo stamps an hourly value T with the rain of the hour ending at T, so an event at
14:20 UTC falls in the value stamped 15:00 (rain from 14:00 to 15:00).

Recent days come from the forecast API (it serves about three months back, with the same
soil layer the backend reads live); older days from the ERA5 archive API. Events are grouped
by 0.1-degree cell (about 11 km, Open-Meteo's own grid scale) and by endpoint, so a whole
storm's reports cost one request per cell.
"""

import logging
import math
import os
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
import pandas as pd

log = logging.getLogger("floodml")

FORECAST_URL = os.environ.get("OPEN_METEO_FORECAST_URL", "https://api.open-meteo.com/v1/forecast")
ARCHIVE_URL = os.environ.get(
    "OPEN_METEO_ARCHIVE_URL", "https://archive-api.open-meteo.com/v1/archive"
)
# The forecast API serves up to 92 past days; leave a margin.
FORECAST_MAX_PAST_DAYS = 85
FORECAST_SOIL = "soil_moisture_0_to_1cm"  # the layer the backend polls live
ARCHIVE_SOIL = "soil_moisture_0_to_7cm"  # ERA5's top layer
CELL_DEGREES = 0.1

WEATHER_COLUMNS = (
    "precipitation_1h_mm",
    "precipitation_3h_mm",
    "precipitation_24h_mm",
    "precipitation_72h_mm",
    "soil_moisture_m3m3",
)


@dataclass(frozen=True)
class EventWeather:
    precipitation_1h_mm: float
    precipitation_3h_mm: float
    precipitation_24h_mm: float
    soil_moisture_m3m3: float | None
    precipitation_72h_mm: float | None = None


Hourly = dict[datetime, tuple[float | None, float | None]]  # hour stamp -> (precip, soil)


def event_hour(ts: datetime) -> datetime:
    """The hourly stamp whose value covers `ts`: the next full hour (or `ts` if on the hour)."""
    ts = _utc(ts)
    floor = ts.replace(minute=0, second=0, microsecond=0)
    return floor if ts == floor else floor + timedelta(hours=1)


def totals_at(hourly: Hourly, hour: datetime) -> EventWeather | None:
    """1h / 3h / 24h / 72h totals ending at `hour`. None if the event's own hour is missing;
    other missing hours count as dry."""
    own = hourly.get(hour)
    if own is None or own[0] is None:
        return None

    def total(hours: int) -> float:
        vals = (hourly.get(hour - timedelta(hours=h), (None, None))[0] for h in range(hours))
        return round(sum(v or 0.0 for v in vals), 2)

    return EventWeather(
        precipitation_1h_mm=round(float(own[0]), 2),
        precipitation_3h_mm=total(3),
        precipitation_24h_mm=total(24),
        soil_moisture_m3m3=None if own[1] is None else float(own[1]),
        precipitation_72h_mm=total(72),
    )


def cell_of(lat: float, lon: float) -> tuple[float, float]:
    return (
        round(round(lat / CELL_DEGREES) * CELL_DEGREES, 4),
        round(round(lon / CELL_DEGREES) * CELL_DEGREES, 4),
    )


def uses_archive(hour: datetime, now: datetime) -> bool:
    return (now.date() - hour.date()).days > FORECAST_MAX_PAST_DAYS


def parse_hourly(body: dict, soil_key: str) -> Hourly:
    h = body["hourly"]
    soil = h.get(soil_key) or [None] * len(h["time"])
    out: Hourly = {}
    for stamp, mm, sm in zip(h["time"], h["precipitation"], soil, strict=True):
        out[datetime.fromisoformat(stamp).replace(tzinfo=UTC)] = (mm, sm)
    return out


def fetch_hourly(
    client: httpx.Client, lat: float, lon: float, start: date, end: date, archive: bool
) -> Hourly:
    soil = ARCHIVE_SOIL if archive else FORECAST_SOIL
    resp = client.get(
        ARCHIVE_URL if archive else FORECAST_URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "hourly": f"precipitation,{soil}",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "timezone": "UTC",
        },
    )
    resp.raise_for_status()
    return parse_hourly(resp.json(), soil)


def backfill(
    events: Iterable[tuple[datetime, float, float]],
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> list[EventWeather | None]:
    """Weather for each (event_time, lat, lon). An event whose request fails, or whose hour
    Open-Meteo has no value for yet, gets None; the caller falls back to stored weather."""
    events = list(events)
    now = _utc(now or datetime.now(UTC))
    groups: dict[tuple[tuple[float, float], bool], list[int]] = defaultdict(list)
    hours = [event_hour(t) for t, _, _ in events]
    for i, (_, lat, lon) in enumerate(events):
        groups[(cell_of(lat, lon), uses_archive(hours[i], now))].append(i)

    out: list[EventWeather | None] = [None] * len(events)
    own_client = client is None
    client = client or httpx.Client(timeout=30, headers={"User-Agent": "FloodGuard-ml/1.0"})
    try:
        for ((lat, lon), archive), idx in groups.items():
            start = min(hours[i] for i in idx) - timedelta(hours=72)
            end = max(hours[i] for i in idx)
            try:
                hourly = fetch_hourly(client, lat, lon, start.date(), end.date(), archive)
            except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
                log.warning("Open-Meteo history failed for cell %s,%s: %s", lat, lon, exc)
                continue
            for i in idx:
                out[i] = totals_at(hourly, hours[i])
    finally:
        if own_client:
            client.close()
    return out


def apply_backfill(
    df: pd.DataFrame,
    time_col: str = "event_at",
    prefer_existing: Sequence[str] = (),
    fetch: Callable[[list[tuple[datetime, float, float]]], list[EventWeather | None]] = backfill,
) -> pd.DataFrame:
    """Fill WEATHER_COLUMNS from Open-Meteo history.

    Backfilled values win over what is already in the frame (the nearest stored poll), except
    for the columns in `prefer_existing` (e.g. rain an operator logged with a verification),
    which are only filled where missing. Adds `weather_backfilled` (bool).
    """
    df = df.copy()
    for c in WEATHER_COLUMNS:
        if c not in df:
            df[c] = float("nan")
    df["weather_backfilled"] = False
    usable = df[time_col].notna() & df["latitude"].notna() & df["longitude"].notna()
    if not usable.any():
        return df
    rows = df.index[usable]
    got = fetch(
        [
            (
                pd.Timestamp(df.at[i, time_col]).to_pydatetime(),
                float(df.at[i, "latitude"]),
                float(df.at[i, "longitude"]),
            )
            for i in rows
        ]
    )
    for i, w in zip(rows, got, strict=True):
        if w is None:
            continue
        df.at[i, "weather_backfilled"] = True
        for c in WEATHER_COLUMNS:
            new = getattr(w, c)
            if new is None:
                continue
            old = df.at[i, c]
            if c in prefer_existing and old is not None and not _isnan(old):
                continue
            df.at[i, c] = new
    return df


def _isnan(v) -> bool:
    return isinstance(v, float) and math.isnan(v)


def _utc(ts: datetime) -> datetime:
    if isinstance(ts, pd.Timestamp):
        ts = ts.to_pydatetime()
    return ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
