from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    database_url: str = "postgresql+asyncpg://floodguard:change-me@localhost:5432/floodguard"
    cors_origins: str = "http://localhost:5173,http://localhost:5174"

    # Admin endpoints require this value in the X-Admin-Key header.
    # Left empty, every admin request is refused.
    admin_api_key: str = ""

    # City centre polled for weather.
    city_center_lat: float = 29.7604
    city_center_lon: float = -95.3698

    # Map matching: reports and telemetry link to the nearest segment within this distance.
    snap_distance_m: float = 50.0

    scheduler_enabled: bool = True
    weather_poll_minutes: int = 15
    anomaly_check_minutes: int = 5
    decay_minutes: int = 15
    # A weather observation older than this no longer counts as "currently raining".
    weather_stale_minutes: int = 45

    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_elevation_url: str = "https://api.open-meteo.com/v1/elevation"
    model_path: str = "../ml-pipeline/artifacts/flood_model.json"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
