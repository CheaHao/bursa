import { defineConfig } from '@playwright/test'
import { apiPort, backend, ui, uiPort } from './e2e/ports'

export default defineConfig({
  testDir: './e2e',
  outputDir: './test-results/mock',
  testMatch: 'workflow.spec.ts',
  workers: 1,
  use: { baseURL: `http://127.0.0.1:${uiPort}`, headless: true },
  webServer: [
    { command: backend, cwd: '..', url: `http://127.0.0.1:${apiPort}/health`, reuseExistingServer: false, env: { BURSA_DATA_DIR: './data/e2e', BURSA_WORKFLOW_MODE: 'mock' } },
    ui,
  ],
})
