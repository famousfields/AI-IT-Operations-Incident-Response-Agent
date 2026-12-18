import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// The dev server proxies /api and /health to the FastAPI backend, so the browser
// only ever talks to one origin (no CORS setup needed).
const backend = process.env.VITE_BACKEND_URL ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': backend,
      '/health': backend,
    },
  },
})
