from collections.abc import Iterable, Mapping
from typing import Any

from app.schemas import Feature, FeatureCollection


def rows_to_feature_collection(rows: Iterable[Mapping[str, Any]]) -> FeatureCollection:
    """Turn rows with a `geometry` GeoJSON column into a FeatureCollection."""
    features = []
    for row in rows:
        props = {k: v for k, v in row.items() if k != "geometry"}
        features.append(Feature(geometry=row["geometry"], properties=props))
    return FeatureCollection(features=features)
