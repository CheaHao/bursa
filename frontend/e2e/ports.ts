/** Ports for the browser tests. Set BURSA_E2E_API_PORT / BURSA_E2E_UI_PORT to run them while the app is open on 8000 / 5173. */
export const apiPort = Number(process.env.BURSA_E2E_API_PORT ?? 8000)
export const uiPort = Number(process.env.BURSA_E2E_UI_PORT ?? 5173)
export const backend = `uv run --cache-dir .cache/uv --frozen uvicorn bursa.app:app --host 127.0.0.1 --port ${apiPort}`
export const ui = { command: 'npm run dev', url: `http://127.0.0.1:${uiPort}`, reuseExistingServer: false, env: { BURSA_UI_PORT: String(uiPort), BURSA_API_PORT: String(apiPort) } }
