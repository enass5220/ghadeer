import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'
import { VitePWA } from 'vite-plugin-pwa'

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['icon.svg'],
      manifest: {
        name: 'FloodGuard',
        short_name: 'FloodGuard',
        description: 'Live flooded-road alerts for drivers',
        theme_color: '#0b3d91',
        background_color: '#0f172a',
        display: 'standalone',
        orientation: 'portrait',
        start_url: '/',
        icons: [{ src: 'icon.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any maskable' }],
      },
      workbox: {
        globPatterns: ['**/*.{js,mjs,css,html,svg}'],
        navigateFallback: '/index.html',
        // /admin is the operator app when both are served from one domain (root vercel.json).
        navigateFallbackDenylist: [/^\/api\//, /^\/admin(\/|$)/],
        // MapLibre is large; let it into the precache.
        maximumFileSizeToCacheInBytes: 3 * 1024 * 1024,
        runtimeCaching: [
          {
            // OSM raster tiles: keep recently viewed areas available offline.
            urlPattern: /^https:\/\/tile\.openstreetmap\.org\/.*/,
            handler: 'CacheFirst',
            options: {
              cacheName: 'osm-tiles',
              expiration: { maxEntries: 800, maxAgeSeconds: 7 * 24 * 3600 },
              cacheableResponse: { statuses: [0, 200] },
            },
          },
          {
            // Hazards and AI risk: fresh when online, last known copy when offline. The app also keeps
            // its own copy in localStorage so geofence warnings work without the network.
            urlPattern: ({ url }) => /^\/api\/hazards\/(active|ai-risk)/.test(url.pathname),
            handler: 'NetworkFirst',
            options: {
              cacheName: 'hazards',
              networkTimeoutSeconds: 4,
              expiration: { maxEntries: 5, maxAgeSeconds: 24 * 3600 },
            },
          },
          {
            // Road network (chronic basins for offline warnings): changes rarely.
            urlPattern: ({ url }) => url.pathname.startsWith('/api/segments'),
            handler: 'StaleWhileRevalidate',
            options: { cacheName: 'segments', expiration: { maxEntries: 5, maxAgeSeconds: 7 * 24 * 3600 } },
          },
        ],
      },
    }),
  ],
  server: {
    proxy: { '/api': 'http://localhost:8000' },
  },
  test: {
    environment: 'node',
  },
})
