# FloodGuard

Flood hazard warning and prediction on a $0 infrastructure stack: two React apps sharing one
FastAPI backend and one PostgreSQL + PostGIS database, with an XGBoost model trained from
operator ground truth.

```
database/        PostGIS migration + sample seed data (Supabase-compatible SQL)
backend/         FastAPI + SQLAlchemy/GeoAlchemy2 (asyncpg) + APScheduler
apps/citizen-pwa      Driver PWA: hazard map, one-tap reports, confirm/deny, audio geofence alerts,
                      vehicle-clearance filter, offline tile + hazard cache
apps/admin-dashboard  Command center: AI risk overlay, live reports, traffic anomaly alerts,
                      field verification (ground-truth) logging
ml-pipeline/     Feature engineering, XGBoost training, model export
```

Free services only: OpenStreetMap raster tiles through `maplibre-gl`, the keyless Open-Meteo API
for rainfall and elevation, and the browser's `speechSynthesis` for audio alerts.

## Quick start

```bash
cp .env.example .env                 # then edit the password

# 1. Database: local PostGIS (runs the migration and seed on first start)
docker compose up -d db
#    ...or against any Postgres with PostGIS (e.g. Supabase):
npm run db:migrate && npm run db:seed    # runs every migration in order; uses DATABASE_URL_PSQL

# 2. Backend on :8000
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload

# 3. Frontends (from the repo root); both proxy /api to :8000
npm install
npm run dev:citizen                  # http://localhost:5173
npm run dev:admin                    # http://localhost:5174
```

## Database

Migrations in `database/migrations/` are the schema's source of truth, run in order, and are
idempotent (re-running is a no-op). `001` creates the core tables; `002` adds the weather log,
the ML retraining flag on verifications, and the timestamp used by confidence decay. Tables:

| table | purpose |
| --- | --- |
| `road_segments` | LineString network with elevation profile, basin risk (0-100), AI flood probability (0-1) |
| `flood_reports` | Point hazards from crowd, traffic anomaly, historical basin or AI sources |
| `user_telemetry` | Anonymous per-segment speed samples for slowdown detection |
| `ai_field_verifications` | Operator ground truth: the model's training labels |
| `weather_observations` | One row per Open-Meteo poll; the latest fresh row decides "is it raining" |

Every geometry column has a GIST index (plus a partial GIST index on active reports).
`database/seed_sample_data.sql` loads six Houston road segments (including a 5.7 m deep
underpass sag), seven reports, an hour of telemetry showing a slowdown at the underpass, and
eight verifications. It is safe to re-run.

## API (prefix `/api`)

| method | path | |
| --- | --- | --- |
| GET | `/health` | DB + PostGIS check |
| GET | `/hazards/active?vehicle_tier=1\|2\|3` | Active reports, plus segments with basin risk > 75 or AI probability >= 0.70 while it rains. The tier hides reports that vehicle can pass |
| POST | `/reports` | `{lat, lng, severity_level}`; links to the nearest segment within 50 m, confidence 75, vehicle tier = severity |
| POST | `/reports/{id}/verify` | `{action: "confirm" \| "deny"}`: +15 / -25 confidence; closes below 15 |
| POST | `/telemetry` | Anonymous `{lat, lng, speed_kmh}` ping, matched to the nearest segment |
| GET | `/segments?bbox=&min_probability=` | GeoJSON road network for the risk overlay |
| GET | `/admin/overview` | Reports, traffic anomalies, high-probability segments, weather, recent verifications. Needs `X-Admin-Key` |
| POST | `/admin/field-verify` | Logs a site check, confirms or closes linked reports, queues the row for retraining. Needs `X-Admin-Key` |

Set `ADMIN_API_KEY` in `.env`; with it empty every admin request is refused.

### Background jobs (`backend/services/scheduler.py`)

| job | every | |
| --- | --- | --- |
| Weather poll | 15 min | Open-Meteo precipitation, rain and soil moisture at the city centre; `is_raining = precipitation > 0` |
| Traffic anomaly detector | 5 min, only while raining | Segment speed over the last 10 min at most 15% of baseline, at least 3 pings, no active report: adds a `traffic_anomaly` report (severity 2, confidence 55) |
| Confidence decay | 15 min | `C = C0 * e^(-lambda * t)`, lambda 0.05 raining / 0.35 dry; reports below 15 close |

### Basin scoring (`backend/services/elevation.py`)

`rescore_segment(session, segment_id)` samples the segment every 20 m and a 150 m ring around
its lowest point via the Open-Meteo Elevation API, then stores the profile, min/max elevation and
`B = clamp(0.7 * D + 0.3 * S * 100, 0, 100)` where `D` is depression depth and `S = delta_h / L`.

## ML pipeline

```bash
cd ml-pipeline
pip install -r requirements.txt
python train.py --source synthetic                      # bootstrap, no DB needed
python train.py --source both --database-url "$DATABASE_URL"   # add real verifications
```

Writes `artifacts/flood_model.json` (XGBoost native JSON, no pickle) and a metadata file with
the feature list and metrics. Synthetic data is a stand-in until enough real verifications exist.

## Verification

```bash
cd backend && ruff check . && pytest      # integration tests need TEST_DATABASE_URL (seeded DB)
cd ml-pipeline && ruff check . && pytest
npm run build                             # type-checks and builds both apps
```

## Notes

- `tile.openstreetmap.org` is fine for development and light use; its usage policy forbids heavy
  traffic, so point `mapStyle.ts` at a self-hosted or other free tile source before a public launch.
- Secrets live only in `.env` (git-ignored); `.env.example` lists every variable.
