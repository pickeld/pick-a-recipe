import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { VitePWA } from 'vite-plugin-pwa'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    VitePWA({
      registerType: 'prompt',
      injectRegister: false,
      includeAssets: ['favicon.ico', 'favicon-96x96.png', 'apple-touch-icon.png', 'icons/*.png'],
      manifest: {
        id: 'pick-a-recipe-pwa',
        name: 'Pick-a-Recipe',
        short_name: 'Pick-a-Recipe',
        description: 'Extract and save recipes from social media videos',
        start_url: '/?source=pwa',
        scope: '/',
        display: 'standalone',
        display_override: ['standalone', 'minimal-ui'],
        background_color: '#0a0a0a',
        theme_color: '#0a0a0a',
        orientation: 'portrait-primary',
        prefer_related_applications: false,
        categories: ['food', 'lifestyle', 'utilities'],
        icons: [
          { src: '/icons/icon-72x72.png',   sizes: '72x72',   type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-96x96.png',   sizes: '96x96',   type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-128x128.png', sizes: '128x128', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-144x144.png', sizes: '144x144', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-152x152.png', sizes: '152x152', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-192x192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-192x192.png', sizes: '192x192', type: 'image/png', purpose: 'maskable' },
          { src: '/icons/icon-384x384.png', sizes: '384x384', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
          { src: '/icons/icon-512x512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
        share_target: {
          action: '/share',
          method: 'POST',
          enctype: 'application/x-www-form-urlencoded',
          params: {
            title: 'title',
            text: 'text',
            url: 'url',
          },
        },
        shortcuts: [
          {
            name: 'New Recipe',
            short_name: 'New',
            description: 'Extract a new recipe from video',
            url: '/',
            icons: [{ src: '/icons/icon-192x192.png', sizes: '192x192' }],
          },
        ],
      },
      workbox: {
        // Adds the push / notificationclick listeners and the per-user recipe
        // image cache to the generated worker. Kept as imports so everything
        // below stays stock Workbox output.
        importScripts: ['/push-sw.js', '/offline-sw.js'],
        clientsClaim: true,
        globPatterns: ['**/*.{js,css,html,ico,png,svg,woff,woff2}'],
        navigateFallback: 'index.html',
        navigateFallbackDenylist: [
          /^\/api\//,
          /^\/socket\.io\//,
          /^\/auth\//,
          /^\/login/,
          /^\/logout/,
          /^\/share/,
          /^\/healthz/,
          /^\/ics\//,
          // Server-rendered public pages; the SPA shell has no such routes.
          /^\/account-deletion/,
          /^\/privacy(?:[/?#]|$)/,
          // The operator's admin console is served by another service under this path.
          /^\/_manage(?:[/?#]|$)/,
        ],
        // No runtimeCaching: API answers, /auth and /socket.io go straight to the
        // network. Cache Storage cannot vary on the session cookie, so the worker
        // keeps no account's data; the per-user IndexedDB cache does that.
      },
    }),
  ],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api': { target: 'http://localhost:5006', changeOrigin: true },
      // Socket.IO needs WebSocket upgrade passthrough
      '/socket.io': {
        target: 'http://localhost:5006',
        changeOrigin: true,
        ws: true,
      },
      // Auth + session endpoints stay on Flask
      '/login': { target: 'http://localhost:5006', changeOrigin: true },
      '/auth': { target: 'http://localhost:5006', changeOrigin: true },
      '/logout': { target: 'http://localhost:5006', changeOrigin: true },
      '/share': { target: 'http://localhost:5006', changeOrigin: true },
      '/healthz': { target: 'http://localhost:5006', changeOrigin: true },
      '/ics': { target: 'http://localhost:5006', changeOrigin: true },
      '/account-deletion': { target: 'http://localhost:5006', changeOrigin: true },
      '/privacy': { target: 'http://localhost:5006', changeOrigin: true },
    },
  },
  // The Playwright browser project reaches the preview as lan.test (see playwright.config.ts).
  preview: { allowedHosts: ['lan.test'] },
  build: {
    outDir: 'dist',
    sourcemap: false,
    rolldownOptions: {
      // Pinned to the names _HASHED_ASSET in ui/app.py caches as immutable;
      // scripts/check-dist-assets.mjs fails CI if they drift apart.
      output: {
        entryFileNames: 'assets/[name]-[hash:8].js',
        chunkFileNames: 'assets/[name]-[hash:8].js',
        assetFileNames: 'assets/[name]-[hash:8].[ext]',
      },
    },
  },
})
