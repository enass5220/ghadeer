from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str = "postgresql+asyncpg://floodguard:change-me@localhost:5432/floodguard"
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    # Admin endpoints require this value in the X-Admin-Key header.
    # Left empty, every admin request is refused.
    admin_api_key: str = ""

    # City centre polled for weather: Misrata, Libya.
    city_center_lat: float = 32.3754
    city_center_lon: float = 15.0925

    # Map matching: reports and telemetry link to the nearest segment within this distance.
    snap_distance_m: float = 50.0

    # Street names for flood pins (OpenStreetMap only, never a paid geocoder): the nearest
    # named imported road within this distance, else Nominatim's free reverse geocoder
    # (1 request/second, cached). Set NOMINATIM_ENABLED=false to stay fully offline.
    street_name_search_m: float = 60.0
    nominatim_enabled: bool = True
    nominatim_reverse_url: str = "https://nominatim.openstreetmap.org/reverse"
    street_name_language: str = "ar"

    scheduler_enabled: bool = True
    weather_poll_minutes: int = 15
    anomaly_check_minutes: int = 5
    decay_minutes: int = 15
    # Roads are rescored on the rain forecast for the next 24 hours this often.
    forecast_poll_minutes: int = 60
    # Retrain automatically once a storm is over and enough new field checks are queued.
    auto_retrain_enabled: bool = True
    auto_retrain_min_samples: int = 3
    auto_retrain_min_hours_between: float = 12.0
    # A weather observation older than this no longer counts as "currently raining".
    weather_stale_minutes: int = 45

    # Flood reports from Mawasim (mawasim-ly.netlify.app), read with its owner's agreement.
    mawasim_enabled: bool = True
    mawasim_poll_minutes: int = 5
    mawasim_firestore_project: str = "mawasim-ly"
    # Optional: the site's public Firebase web key. Not needed while its reads are public.
    mawasim_firestore_api_key: str = ""
    # Reports located farther than this from the city centre are ignored.
    mawasim_max_distance_km: float = 40.0
    # At startup, load older Mawasim reports (up to this many days back) as past hazards.
    # 0 turns the backfill off. Already-stored reports are skipped, so restarts are cheap.
    mawasim_backfill_days: float = 60.0

    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_elevation_url: str = "https://api.open-meteo.com/v1/elevation"
    # The ml-pipeline project: train_model.py is run from here on retrain.
    ml_pipeline_dir: Path = REPO_ROOT / "ml-pipeline"
    model_path: Path = REPO_ROOT / "ml-pipeline" / "models" / "flood_xgb_latest.json"
    retrain_timeout_seconds: int = 600

    @property
    def cors_origin_list(self) -> list[str]:
        # A trailing slash never matches the browser Origin header, so drop it.
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
