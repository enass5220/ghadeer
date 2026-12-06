import { type StyleSpecification, setWorkerUrl } from 'maplibre-gl'
// MapLibre loads its worker from a file next to its own module, which no longer exists
// once Vite bundles the library. Point it at the worker file Vite emits instead.
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'

setWorkerUrl(workerUrl)

/** Free OpenStreetMap raster tiles. Attribution is required by the OSM tile policy. */
export const osmRasterStyle: StyleSpecification = {
  version: 8,
  sources: {
    osm: {
      type: 'raster',
      tiles: ['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],
      tileSize: 256,
      maxzoom: 19,
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    },
  },
  layers: [{ id: 'osm', type: 'raster', source: 'osm' }],
}

export const DEFAULT_CENTER: [number, number] = [
  Number(import.meta.env.VITE_MAP_CENTER_LON ?? -95.3698),
  Number(import.meta.env.VITE_MAP_CENTER_LAT ?? 29.7604),
]
