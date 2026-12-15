import path from 'node:path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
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
