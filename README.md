# FloodGuard

Flood hazard warning and prediction on a $0 infrastructure stack: two React apps sharing one
FastAPI backend and one PostgreSQL + PostGIS database, with an XGBoost model trained from
operator ground truth.

```
database/        PostGIS migration + sample seed data (Supabase-compatible SQL)
backend/         FastAPI + SQLAlchemy/GeoAlchemy2 (asyncpg) + APScheduler
apps/citizen-pwa      Driver PWA (English/Arabic): hazard + AI risk map, color filter, one-tap
                      reports, confirm/dry/deny, confirmed-flood alerts, audio geofence alerts,
                      offline tile + hazard cache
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

# 2. Backend on :8000 (with the flood model package)
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]" -e ../ml-pipeline
(cd ../ml-pipeline && python train_model.py --bootstrap-synthetic)   # first model
uvicorn app.main:app --reload

# 3. Frontends (from the repo root); both proxy /api to :8000
npm install
npm run dev:citizen                  # http://localhost:5173
npm run dev:admin                    # http://localhost:5174
```

## Database

Migrations in `database/migrations/` are the schema's source of truth, run in order, and are
idempotent (re-running is a no-op). `001` creates the core tables; `002` adds the weather log,
the ML retraining flag on verifications, and the timestamp used by confidence decay; `003`
adds the 24-hour rainfall total; `004` stores retrained models so they survive restarts on
hosts without a persistent disk; `005` supports the OpenStreetMap road import; `006` adds the
3-hour rainfall total. `python backend/migrate.py` applies pending files and records
them in `schema_migrations` (`--status` lists them, `--seed` also loads the sample data). Tables:

| table | purpose |
| --- | --- |
| `road_segments` | LineString network with elevation profile, basin risk (0-100), AI flood probability (0-1) |
| `flood_reports` | Point hazards from crowd, traffic anomaly, historical basin or AI sources |
| `user_telemetry` | Anonymous per-segment speed samples for slowdown detection |
| `ai_field_verifications` | Operator ground truth: the model's training labels |
| `weather_observations` | One row per Open-Meteo poll; the latest fresh row decides "is it raining" |
| `ml_models` | Retrained flood models (latest 5); the newest is restored at startup |

Later migrations: `007` the rain forecast, `008` lingering floods and known flood spots, `009`
the Mawasim feed, and `010` persistent flood spots: a spot that retires (whoever confirmed the
water gone) is counted into its road's `known_flood_count`, once, so the road is flagged as a
known flood spot in future storms. Unconfirmed machine signals, false alarms (cleared within
an hour of filing with no other confirmation, or found dry by an operator within 6 hours)
and spots an operator already counted are left out.

Every geometry column has a GIST index (plus a partial GIST index on active reports).
`database/seed_sample_data.sql` loads six illustrative road segments in Misrata, Libya
(including a 5.7 m deep coastal-highway underpass sag and a wadi ford), seven reports, an hour of telemetry showing a slowdown at the underpass, and
eight verifications. It is safe to re-run.

## API (prefix `/api`)

| method | path | |
| --- | --- | --- |
| GET | `/health` | DB + PostGIS check |
| GET | `/hazards/active?vehicle_tier=1\|2\|3` | Active reports, plus segments with basin risk > 75 or AI probability >= 0.70 while it rains, plus (at any time) segments the 24 h rain forecast scores >= 0.70 (`risk_reason: "forecast"`, "possible flooding"). The tier hides reports that vehicle can pass |
| GET | `/hazards/ai-risk` | The AI's risk per road from 0.15: `forecast_risk` (next 24 h), `now_risk` (while raining) and `confirmed` (people report water there now). Read-only; no operator fields |
| POST | `/reports` | `{lat, lng, severity_level, segment_id?}`; any point on the map, with no distance limit from the driver. Links to the nearest segment within 50 m (`segment_id` wins when it is within 50 m), confidence 75, vehicle tier = severity. Stores the OSM street name at the pin (`road_name`, `road_name_source`) |
| GET | `/reports/street-name?lat=&lng=` | OpenStreetMap street name at a point: the nearest named imported road within 60 m (Arabic name first), else Nominatim reverse geocoding (1 request/s, cached, generic User-Agent; `NOMINATIM_ENABLED=false` turns it off). No Google or other paid geocoder |
| POST | `/reports/{id}/verify` | `{action: "confirm" \| "dry" \| "deny"}`: +15 / -25 / -25 confidence; closes below 15. Only `deny` counts as a denial for ML training |
| POST | `/segments/{id}/feedback` | `{action: "dry" \| "deny"}` on an AI-flagged road with no report; two drivers agreeing within 6 h make a "not flooded" training label |
| POST | `/telemetry` | Anonymous `{lat, lng, speed_kmh}` ping, matched to the nearest segment |
| GET | `/segments?bbox=&min_probability=` | GeoJSON road network for the risk overlay |
| GET | `/admin/overview` | Counters, reports, unconfirmed anomalies, needs-verification queue, the field-check list (top 30 roads by forecast or live risk >= 0.15, not checked in 6 h), the latest rain forecast, weather, model info. Needs `X-Admin-Key` |
| POST | `/admin/forecast/refresh` | Fetch the 24 h rain forecast now and rescore every road on it. Needs `X-Admin-Key` |
| GET | `/admin/verifications?limit=&offset=` | Verification history (paged). Needs `X-Admin-Key` |
| POST | `/admin/reports/{id}/close` | Force close / archive a report. Needs `X-Admin-Key` |
| POST | `/admin/retrain-model` | Retrain on verified labels + synthetic bootstrap, hot-reload, rescore if raining. Needs `X-Admin-Key` |
| GET | `/admin/model` | Loaded model's metrics and training date. Needs `X-Admin-Key` |
| POST | `/admin/field-verify` | Logs a site check, confirms or closes linked reports (a flooded road with no report gets a confirmed one, `severity_level` default 2, so drivers are warned), queues the row for retraining. Needs `X-Admin-Key` |

Set `ADMIN_API_KEY` in `.env`; with it empty every admin request is refused.

### Background jobs (`backend/services/scheduler.py`)

| job | every | |
| --- | --- | --- |
| Weather poll | 15 min | Open-Meteo precipitation, rain and soil moisture at the city centre; `is_raining = precipitation > 0` |
| Traffic anomaly detector | 5 min, only while raining | Segment speed over the last 10 min at most 15% of baseline, at least 3 pings, no active report: adds a `traffic_anomaly` report (severity 2, confidence 55) |
| "Still there" decay | 15 min | Flood spots stay on the map until someone confirms the water gone (a driver's "water gone" votes, an operator's dry check or removal, or Mawasim's "road reopened"). Time only dims them: `C = C0 * e^(-lambda * t)`, lambda 0.002 raining / 0.01 dry (0.001 / 0.005 for water an operator saw), never below 20%. Unconfirmed traffic anomalies keep the fast 0.05 / 0.35 and close below 15 |
| Forecast flood risk | 60 min, and at startup | Open-Meteo hourly rain + soil moisture for the next 24 h; the model scores every segment on each wet hour and keeps its worst (`forecast_flood_probability`, `forecast_peak_at`) |
| Auto-retrain | 60 min | Not raining, no rain in the next 3 h, at least 3 new field checks, last training 12+ h ago: retrain, store the model, rescore the forecast |

### Basin scoring (`backend/services/elevation.py`)

`rescore_segment(session, segment_id)` samples the segment every 20 m and a 150 m ring around
its lowest point via the Open-Meteo Elevation API, then stores the profile, min/max elevation and
`B = clamp(16 * D + 300 * delta_h / max(L, 30 m), 0, 100)` where `D` is depression depth in metres
(a sag about 5 m below its surroundings passes the 75 hazard cutoff, about the deepest 1.7% of
main roads; 30 m is the DEM resolution).

The importer reads heights from Copernicus GLO-30 (30 m cells, decimal metres), free from the AWS
open-data tiles with no key or limits (`services/elevation.py`, `Glo30`; needs `pip install rasterio`).
Without rasterio it falls back to the Open-Meteo Elevation API (GLO-90, 90 m, whole metres).
Road facts that never change (elevation profile, basin score, length, coast distance, sabkha,
catchment) are computed once on import and stored on `road_segments`; the scheduler only reads them.
On dry days (no wet hour in the 24 h forecast) the model is not run at all.

`backend/scripts/import_osm_roads.py` loads the real road network from OpenStreetMap and
scores every segment the same way, in bulk; see DEPLOY.md, "Real roads from OpenStreetMap".
`backend/scripts/enrich_terrain.py` then adds underpass/ford, surface, upstream catchment,
distance to the coast and nearness to sabkha/wetland for every segment (DEPLOY.md, "Terrain,
drainage and coastal features").

### Known flood spots (`known_flood_spots`, migration 011)

Every place a driver or Mawasim reported water, or an operator confirmed flooded, is recorded
for good: same road or within 50 m updates one spot (`times_reported`,
`times_confirmed_flooded`, `max_severity`, `last_flooded_at`). Clearing a report only takes it
off the live map. Human reports are never retired by the decay job; only a clear does that.
`GET /api/hazards/known-spots` serves them (the admin overview and `/api/admin/known-spots`
add notes); both apps can show them as a reference layer, and the ML dataset uses corroborated
spots on roads with no other flood record as positives and never samples a road near one as a
"no flood" example.

## ML pipeline

```bash
cd ml-pipeline
pip install -e .                                    # the backend installs this package too
python build_dataset.py --bootstrap-synthetic       # optional: inspect the training table as CSV
python train_model.py --bootstrap-synthetic         # works out of the box, no database needed
python train_model.py --bootstrap-synthetic --database-url "$DATABASE_URL" --mark-trained
python build_dataset.py --bootstrap-synthetic --database-url "$DATABASE_URL"  # real + synthetic
```

- **Features** (`floodml/features.py`, shared with the backend): basin score, min/max elevation,
  relief, slope, rainfall in the last 1, 3 and 24 hours, soil moisture, and storm flashiness.
- **Real Misrata data** (`floodml/dataset.py`, read-only queries in `floodml/data.py`):
  - operator field verifications (flooded or clear);
  - citizen crowd reports, active or already retired, whose vote-based confidence is at
    least 60 (filed at 75, +15 per confirmation, -25 per denial) and that no operator marked a
    false alarm. The stored `confidence_score` (the "still there" percentage) is not used
    for this: it fades while nobody checks a spot, which says nothing about whether the
    report was right. Each report is matched to its road (or the nearest within 100 m);
  - 4 hard negatives per flood: random roads with no flood evidence, under the same rain.
  Each flood gets the rain of its own hour from Open-Meteo's free history APIs
  (`floodml/weather_history.py`), falling back to the nearest stored weather poll. Real rows
  weigh 5.0, synthetic rows 1.0.
- **Synthetic bootstrap**: hydrology-rule data (heavy rain + deep basin + low ground + wet soil =
  flood) so the model works before real storms are verified.
- **Training**: `XGBClassifier` kept small for tiny real data (depth 3, `min_child_weight` 2,
  `reg_lambda` 2.0, 80% subsampling), with a stratified split and `scale_pos_weight` class
  balancing.
  Logs precision, recall, F1 and feature importances. Writes `models/flood_xgb_latest.json` and
  `models/flood_xgb_latest.meta.json` (`training_samples_count`, `trained_at`, `f1_score`, ...).
- **Calibration**: class balancing inflates raw scores, so `floodml/predict.py` converts them
  back to real flood probabilities before they become `ai_flood_probability`.
- **Terrain similarity** (`floodml/similarity.py`): every road that really flooded becomes a
  terrain prototype (basin score, low point, relief, slope, standardised). While it rains, a
  road's probability is raised to `0.9 x similarity x rain match`, where rain match compares
  the current 3-hour rain with the storm that flooded its twin. A near-identical road in a
  comparable storm crosses the 0.70 hazard line even if no one has reported it yet.

The backend (`backend/services/ml_predictor.py`) loads the model at startup, rescores every
segment on each rainy weather poll, scores every segment ahead of the rain on each wet hour of
the next 24 h of Open-Meteo forecast (keeping its worst hour in `forecast_flood_probability` /
`forecast_peak_at`), retrains itself after a storm once enough new field checks are queued, and `POST /api/admin/retrain-model` (the dashboard's
**Retrain AI Model** button) reruns `train_model.py` on all verified labels and hot-reloads it.

## Apps

**Citizen PWA** (English and right-to-left Arabic, Arabic by default on Arabic phones):
full-screen map with semi-transparent yellow/orange/red hazard pins, pulsing purple pins for
unconfirmed traffic anomalies, and the AI's forecast and live risk as light road lines (dashed
until people confirm water there), a color filter for which of those show, a rain banner,
one-tap reporting with a draggable pin, "Flooded / Dry / Never flooded" answers on reports and
AI roads, a pop-up, voice and (opt-in) browser notification when an AI-flagged road is
confirmed flooded, spoken 400 m warnings for hazards ahead a sedan cannot pass (mute toggle), anonymous speed pings every 30 s while moving, and offline
support (service worker caches the app, tiles and hazards; the last hazards and chronic basins
are kept in localStorage so warnings keep working without signal).

**Admin Command Center**: access-key gate (sessionStorage), live counters (rainfall, active
hazards, unverified AI alerts, ground-truth samples), a map with four toggleable layers (citizen
reports, pulsing anomaly segments, AI risk overlay, chronic basins), triage tabs (Needs
Verification, Active Reports with Force Close, Verification History), a phone-friendly field
verification form, and the Retrain AI Model button.

## Verification

```bash
cd backend && ruff check . && pytest      # integration tests need TEST_DATABASE_URL (seeded DB)
cd ml-pipeline && ruff check . && pytest
npm run build                             # type-checks and builds both apps
npm test -w apps/citizen-pwa              # geofence, color and offline-cache logic
```

## External reports: Mawasim

[Mawasim](https://mawasim-ly.netlify.app/) is a free Libyan citizen flood site; its owner
agreed to FloodGuard reading its reports. Every 5 minutes (`MAWASIM_POLL_MINUTES`) the
scheduler reads its last 24 hours of reports (the same public Firestore query its page runs),
keeps the Misrata ones, and locates each from its coordinates or its Google Maps link (short
`maps.app.goo.gl` links are resolved once, by following their redirect). Each becomes a
`flood_reports` row with `source_type = 'external_feed'`, snapped to the nearest road, and
later syncs update the same row: Mawasim confirmations count as confirmations, "road
reopened" votes as denials, and a road Mawasim marks reopened is retired. A report that
leaves Mawasim's 24-hour window stays on the map like any flood spot until someone clears it. Reports of water on
a road (not drainage complaints) also train the flood model like citizen reports. Turn it off
with `MAWASIM_ENABLED=false`. See `backend/services/mawasim.py`.

Mawasim's page shows only the last 24 hours, but its database keeps older reports. Once at
each startup the backend loads those, up to `MAWASIM_BACKFILL_DAYS` (60) back, as past,
inactive hazards: training data and flood history that never alert a driver. Reports already
stored are skipped, so restarts stay cheap. An operator can also run it on demand with
`POST /api/admin/mawasim/backfill?days=N` (X-Admin-Key header).

## Deploying for $0

[DEPLOY.md](DEPLOY.md) walks through Supabase or Neon (PostGIS), Render (the API in
`backend/Dockerfile`, described by `render.yaml`) and Cloudflare Pages or Vercel (both apps).

## Notes

- `tile.openstreetmap.org` is fine for development and light use; its usage policy forbids heavy
  traffic, so point `mapStyle.ts` at a self-hosted or other free tile source before a public launch.
- Secrets live only in `.env` (git-ignored); `.env.example` lists every variable.
