import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// `npm run dev` serves the app on http://localhost:5173 and forwards /api to the Python server
// (start it with `python -m stormrisk serve`). `npm run build` writes web/dist, which the
// Python server then serves on http://127.0.0.1:8000 by itself.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api': 'http://127.0.0.1:8000' } },
  build: { outDir: 'dist', chunkSizeWarningLimit: 1600 },
})
