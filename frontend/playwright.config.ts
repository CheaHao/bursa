import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results/mock',
  testMatch: 'workflow.spec.ts',
  workers: 1,
  use: { baseURL: 'http://127.0.0.1:5173', headless: true },
  webServer: [
    { command: 'uv run --cache-dir .cache/uv --frozen uvicorn bursa.app:app --host 127.0.0.1 --port 8000', cwd: '..', url: 'http://127.0.0.1:8000/health', reuseExistingServer: false, env: { BURSA_DATA_DIR: './data/e2e', BURSA_WORKFLOW_MODE: 'mock' } },
    { command: 'npm run dev', url: 'http://127.0.0.1:5173', reuseExistingServer: false },
  ],
})
