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
npm run db:migrate && npm run db:seed    # uses DATABASE_URL_PSQL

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

`database/migrations/001_init_postgis.sql` is the schema's source of truth and is idempotent
(re-running it is a no-op). Tables:

| table | purpose |
| --- | --- |
| `road_segments` | LineString network with elevation profile, basin risk (0-100), AI flood probability (0-1) |
| `flood_reports` | Point hazards from crowd, traffic anomaly, historical basin or AI sources |
| `user_telemetry` | Anonymous per-segment speed samples for slowdown detection |
| `ai_field_verifications` | Operator ground truth: the model's training labels |

Every geometry column has a GIST index (plus a partial GIST index on active reports).
`database/seed_sample_data.sql` loads six Houston road segments (including a 5.7 m deep
underpass sag), seven reports, an hour of telemetry showing a slowdown at the underpass, and
eight verifications. It is safe to re-run.

## API (prefix `/api`)

| method | path | |
| --- | --- | --- |
| GET | `/health` | DB + PostGIS check |
| GET | `/segments?bbox=&min_probability=` | GeoJSON risk overlay |
| GET | `/reports/active?lon=&lat=&radius_m=&vehicle_clearance=` | GeoJSON hazards; clearance hides hazards the vehicle can pass |
| POST | `/reports` | Crowd report, snapped to the nearest segment within 30 m |
| POST | `/reports/{id}/vote` | Confirm / deny; enough denials retire the report |
| GET/POST | `/verifications` | Field verification log |

Scheduler jobs: Open-Meteo rainfall refresh (every `WEATHER_POLL_MINUTES`) and expiry of
crowd/traffic reports unconfirmed for `STALE_REPORT_HOURS`.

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
