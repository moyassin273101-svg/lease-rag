import react from '@vitejs/plugin-react'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

// The browser always calls the API on its own origin under /api (ADR-0011). In production the
// reverse proxy forwards /api to the API and removes the prefix; the dev server below does the
// same. The target comes from LEASE_DEV_API_TARGET and falls back to the local API.
const LOCAL_API = 'http://127.0.0.1:8000'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', 'LEASE_DEV_')
  const apiTarget = env['LEASE_DEV_API_TARGET'] ?? LOCAL_API

  return {
    plugins: [react()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: apiTarget,
          changeOrigin: false,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
    build: {
      sourcemap: false,
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      restoreMocks: true,
      unstubGlobals: true,
    },
  }
})
