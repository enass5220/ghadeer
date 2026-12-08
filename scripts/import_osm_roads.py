"""Import Misrata's real roads from OpenStreetMap (Overpass) with Open-Meteo elevations.

    DATABASE_URL=postgresql://... python scripts/import_osm_roads.py --replace-placeholders
    python scripts/import_osm_roads.py --no-db --geojson misrata-roads.geojson   # dry run

A shortcut from the repository root to the importer that lives with the backend
(backend/scripts/import_osm_roads.py, also run by the "Import OSM roads" GitHub Action):
it fetches every drivable way in Misrata's bounding box from the free Overpass API
(roundabouts and underpasses included: they are ordinary highway ways in OSM), cuts them
into segments of at most 250 m, scores each one's basin depth from the free Open-Meteo
Elevation API and upserts them into road_segments. All options are the importer's own;
run with --help to list them. Needs the backend's requirements installed.
"""

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"

if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))
    from scripts.import_osm_roads import main

    main()
