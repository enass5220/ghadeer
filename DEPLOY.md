# Deploying FloodGuard for $0

| Part | Free host | What runs there |
| --- | --- | --- |
| Database | **Supabase** or **Neon** (free plan) | PostgreSQL + PostGIS |
| API | **Render** free web service (Docker) | FastAPI, the scheduler jobs and the XGBoost model |
| Driver app and operator app | **Cloudflare Pages** (or Vercel) | Two static Vite builds |

Only two values are secret: `DATABASE_URL` and `ADMIN_API_KEY`. Enter them in the host
dashboards. Never put them in a file in this repository.

Do the steps in this order: database, API, apps, then CORS.

---

## 1. Database

Pick one. Both work with the API and the migration runner without code changes: plain
`postgresql://` URLs and `?sslmode=require` are converted for asyncpg automatically.

### Option A: Supabase

1. Create a free project. Pick the region closest to your users (e.g. Frankfurt, `eu-central-1`).
2. Open **Connect** on the project page and copy the **Session pooler** connection string.
   It looks like
   `postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres`.
   Add `?sslmode=require` at the end.
   - Use the session pooler on port **5432**. The direct connection (`db.<ref>.supabase.co`)
     is IPv6-only and Render can't reach it. The transaction pooler (port 6543) breaks
     asyncpg's prepared statements.
3. You don't need to enable PostGIS by hand: migration `001` runs `CREATE EXTENSION IF NOT EXISTS postgis`.

Free projects pause after about a week with no database activity. The scheduler queries the
database every few minutes while the API is awake, so a kept-awake API (step 2.4) also keeps
the project active.

### Option B: Neon

1. Create a free project in a European region.
2. On the dashboard, copy the connection string with **Connection pooling turned off** (the
   host must not contain `-pooler`). It looks like
   `postgresql://<user>:<password>@ep-<name>.<region>.aws.neon.tech/neondb?sslmode=require`.
   Neon's pooler runs in transaction mode, which breaks asyncpg's prepared statements.

Neon suspends idle compute after 5 minutes and wakes it in about a second on the next query.

---

## 2. API on Render

1. Push this repository to GitHub (already done: `enass5220/ghadeer`).
2. In Render: **New > Blueprint**, connect the repository. Render reads [`render.yaml`](render.yaml)
   and proposes one free web service, `floodguard-api`, built from `backend/Dockerfile`.
3. Render asks for the values marked `sync: false`:
   - `DATABASE_URL`: the URL from step 1.
   - `CORS_ORIGINS`: leave it as `http://localhost:5173` for now; you set the real value in step 4.

   `ADMIN_API_KEY` is generated for you. Open the service's **Environment** tab to copy it:
   operators type it into the admin app's sign-in screen.
4. Deploy. The first build takes a few minutes (it installs XGBoost and trains a bootstrap
   model into the image). On start the container:
   1. applies any pending `database/migrations/*.sql` (`RUN_MIGRATIONS=true`),
   2. loads the Misrata demo data if `SEED_SAMPLE_DATA=true`,
   3. starts uvicorn with **one worker** (the scheduler runs inside the API process).
5. Check `https://<service>.onrender.com/api/health`. It should answer
   `{"status":"ok","postgis":"3.x"}`.
6. **Demo data (optional):** set `SEED_SAMPLE_DATA=true`, let it redeploy once, then set it back
   to `false`. The seed is idempotent, so leaving it on is harmless.

### Keeping the free API awake

A free Render service sleeps after 15 minutes without traffic and takes about a minute to
wake. While it sleeps, the weather poll, traffic-anomaly check and confidence decay don't run.
Confidence decay catches up correctly on waking: it fetches Open-Meteo's hourly rain history
for the hours it slept, so a rainy night does not retire reports at the dry rate. Hours whose
weather is still unknown decay at the slow rain rate.
To keep it awake, create a free job at [cron-job.org](https://cron-job.org) (or UptimeRobot)
that requests `https://<service>.onrender.com/api/health` **every 10 minutes**.

One service running all month uses about 744 of the 750 free instance hours, so keep only
one free Render service running on the account.

### Without Render

The image runs on any Docker host (Koyeb, Fly.io, a VM):

```bash
docker build -f backend/Dockerfile -t floodguard-api .
docker run -p 8000:8000 -e DATABASE_URL=... -e ADMIN_API_KEY=... -e CORS_ORIGINS=... floodguard-api
```

Build from the **repository root**: the image also needs `ml-pipeline/` and `database/`.

---

## 3. The two apps on Cloudflare Pages

Create two Pages projects from the same repository (**Workers & Pages > Create > Pages >
Connect to Git**):

| Setting | Driver app | Operator app |
| --- | --- | --- |
| Project name (becomes the URL) | `floodguard` | `floodguard-admin` |
| Framework preset | None | None |
| Build command | `npm ci && npm run build -w apps/citizen-pwa` | `npm ci && npm run build -w apps/admin-dashboard` |
| Build output directory | `apps/citizen-pwa/dist` | `apps/admin-dashboard/dist` |
| Root directory | *(leave empty)* | *(leave empty)* |
| Env var `VITE_API_BASE_URL` | `https://<service>.onrender.com/api` | same |
| Env var `NODE_VERSION` | `22` | `22` |

`VITE_API_BASE_URL` is read at **build time**. After changing it, retry the deployment.

The apps have no client-side routes (each is a single screen), so they need no SPA rewrite
rules. Each app's `public/_headers` file stops browsers from caching `index.html` and the
service worker, so new builds reach users, and caches the hashed files in `/assets/` for a
year.

### Vercel instead (one project, both apps)

Import the repository once with the **Root Directory** left at the repository root. The root
`vercel.json` builds both apps into one static site on one domain: the driver app at `/` and
the operator app at `/admin`. Requests to `/api/*` are proxied to the Render API, so the apps
need no `VITE_API_BASE_URL` and the API needs no CORS entry for this domain.

**Update the `/api/(.*)` rewrite in `vercel.json`** if your Render service URL is not
`https://floodguard-api-q254.onrender.com`.

### Vercel instead (two projects)

Import the repository twice. For each project, set **Root Directory** to `apps/citizen-pwa` or
`apps/admin-dashboard` and add `VITE_API_BASE_URL`. Each app's `vercel.json` sets the install
command (run from the repository root, for the npm workspace), the build and the cache headers.

---

## 4. Allow the apps to call the API (CORS)

In Render, set `CORS_ORIGINS` to both app URLs, comma-separated, with no trailing slash:

```
https://floodguard.pages.dev,https://floodguard-admin.pages.dev
```

Add your custom domains here too if you attach any. Saving the variable redeploys the API.
Then open the driver app: hazards should load on the Misrata map, and the admin app should
accept the `ADMIN_API_KEY`.

---

## Real roads from OpenStreetMap

The sample seed has six illustrative roads. [`backend/scripts/import_osm_roads.py`](backend/scripts/import_osm_roads.py)
replaces them with Misrata's real drivable road network from OpenStreetMap (free Overpass API),
split at junctions into segments of at most 250 m, each scored with the basin formula from
free Copernicus GLO-30 elevations (30 m, decimal heights). The two 1-degree tiles around
Misrata (~32 MB) are downloaded once from the AWS open-data bucket: no key, no limits.
It is safe to re-run: rows are keyed by OSM way and piece, so a re-run updates them in place
and keeps `ai_flood_probability`, reports and verifications.

GLO-30 needs `pip install rasterio`. Without it (or with `--dem open-meteo`) heights come from
Open-Meteo instead (90 m, whole metres), whose free tier allows about 10,000 lookups a day,
so a full city may take two runs. Every elevation is cached in the `elevation_cells` table;
when a run stops at the limit, the remaining roads are saved unscored and the next run
finishes them.

**After migration 013** the old 90 m elevation cache is emptied: run the import (and the
terrain step) once more so every road is rescored on the 30 m data, then retrain the model
so it learns the new scores.

**Option 1: GitHub Actions (nothing to install).**

1. GitHub repo > **Settings > Secrets and variables > Actions > New repository secret**:
   name `DATABASE_URL`, value the same Supabase URL Render uses.
2. **Actions > Import OSM roads > Run workflow**. Try `mode = dry-run` first: it writes no
   database and attaches `misrata-roads.geojson` plus a score summary to the run.
   `roads` picks the classes: `main` (motorway to tertiary, ~7,500 segments, ~730 km in
   Misrata), `main+unclassified` (~11,900) or `all` (~35,500, adds 2,300 km of residential
   streets). Both apps download every segment on each refresh, so start with `main`.
   Don't tick *prune* with a smaller class set than an earlier import: it deletes the rest.
3. Run again with `mode = import` (leave *replace placeholders* ticked). It applies pending
   migrations, imports, deletes the six sample roads and relinks their reports to the
   nearest real road. If the summary says it stopped at the elevation limit, run it again
   the next day.

**Option 2: from your computer.**

```bash
cd backend
pip install -r requirements.txt rasterio
export DATABASE_URL='postgresql://...?sslmode=require'     # PowerShell: $env:DATABASE_URL='...'
python migrate.py                                          # adds 005_osm_road_import.sql
python -m scripts.import_osm_roads --replace-placeholders
python -m scripts.import_osm_roads --help                  # bbox, road classes, budget, --prune
```

From the repository root, `python scripts/import_osm_roads.py ...` runs the same importer.

### Terrain, drainage and coastal features

After the roads are in, [`backend/scripts/enrich_terrain.py`](backend/scripts/enrich_terrain.py)
adds the flood model's drainage and coastal features (migration 011), all from free sources.
The GitHub Action runs it after every `import`; from your computer:

```bash
cd backend
python -m scripts.enrich_terrain                 # Overpass + GLO-30 elevations
python -m scripts.enrich_terrain --offline       # fetch no elevations; use the cache as it is
python -m scripts.enrich_terrain --overpass-file saved.json   # no Overpass call either
```

It fills, on every road segment:

| Column | From |
|---|---|
| `highway_type`, `surface_type` | OSM `highway`, `surface` (normalised: asphalt, concrete, paved, unpaved, gravel, sand) |
| `is_underpass_or_ford` | OSM `tunnel`, `layer < 0`, `ford=yes` on the road or a ford node on it |
| `distance_to_coast_km` | PostGIS distance to the nearest OSM `natural=coastline` |
| `near_lowland_or_sabkha` | within 500 m of a sabkha (`wetland=saltmarsh/tidalflat`, `landuse=salt_pond`, or a wetland named sabkha/سبخة), other wetland, or `landuse=basin` |
| `upstream_catchment_score` | 0-100: the average slope from the Open-Meteo DEM cells within 250 m down to the road's lowest point (2% saturates) |

The coastline and wet-ground polygons are kept in `coastal_features`. Re-running recomputes
everything in place. If Overpass is down, it keeps the stored features and recomputes the rest.
Then retrain the model (dashboard > Retrain, or wait for the automatic retrain).

Keep `SEED_SAMPLE_DATA=false` on Render afterwards, or the next deploy re-adds the sample roads.

---

## Running migrations

Migrations are plain SQL files in `database/migrations/`, applied in name order by
[`backend/migrate.py`](backend/migrate.py). It records each applied file in a
`schema_migrations` table and takes a database lock, so it is safe to run on every deploy.

- **Automatically:** every container start (turn off with `RUN_MIGRATIONS=false`).
- **By hand**, from your computer against any database:

  ```bash
  cd backend
  pip install -r requirements.txt
  DATABASE_URL='postgresql://...?...sslmode=require' python migrate.py           # apply pending
  DATABASE_URL='...' python migrate.py --status                               # list applied/pending
  DATABASE_URL='...' python migrate.py --seed                                 # also load demo data
  ```

To change the schema, add the next numbered file (e.g. `005_add_x.sql`). Never edit a file
that has already been applied: the runner warns when an applied file's checksum changes.

---

## Free-tier limits to know

- **No persistent disk on Render.** The model baked into the image is trained on synthetic
  data. When an operator presses **Retrain AI Model**, the new model is also saved to the
  `ml_models` table (the last 5 are kept) and restored automatically after every restart or
  redeploy.
- **Cold starts.** Without the keep-awake ping, the first request after a quiet period waits
  about a minute.
- **Map tiles.** The apps use `tile.openstreetmap.org`, whose usage policy allows light use only.
  Before a public launch, switch `lib/mapStyle.ts` in both apps to a self-hosted or other free
  tile source.
- **Weather** comes from Open-Meteo's free, keyless API (non-commercial use). **Elevation** is
  Copernicus GLO-30 (free, attribution: "produced using Copernicus WorldDEM-30 © DLR e.V.
  2010-2014 and © Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS by the
  European Union and ESA").
- **Secrets** stay in the Render and Pages dashboards. `.env.example` lists every variable
  with placeholder values only.
