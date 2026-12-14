import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

// Ports can be moved with BURSA_UI_PORT / BURSA_API_PORT (for example to run the browser tests beside
// a running copy of the app); the defaults are the ones in the README.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, '.', 'BURSA_')
  const uiPort = Number(env.BURSA_UI_PORT ?? 5173)
  const apiPort = Number(env.BURSA_API_PORT ?? 8000)
  return {
    plugins: [react()],
    server: {
      port: uiPort,
      strictPort: true,
      proxy: { '/api': { target: `http://127.0.0.1:${apiPort}`, rewrite: (path: string) => path.replace(/^\/api/, '') } },
    },
  }
})
