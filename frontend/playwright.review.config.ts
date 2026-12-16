import { defineConfig } from '@playwright/test'
import { apiPort, backend, ui, uiPort } from './e2e/ports'

// The backend starts after tests/e2e_seed.py has run the scripted report through the real graph up to
// the reviewer's decision (no API key, no model calls), in its own data folder.
export default defineConfig({
  testDir: './e2e', testMatch: 'review.spec.ts', workers: 1, timeout: 90000,
  outputDir: './test-results/review',
  use: { baseURL: `http://127.0.0.1:${uiPort}`, headless: true, viewport: { width: 1440, height: 1000 } },
  webServer: [
    { command: `uv run --cache-dir .cache/uv --frozen python tests/e2e_seed.py data/e2e-review && ${backend}`, cwd: '..', url: `http://127.0.0.1:${apiPort}/health`,
      reuseExistingServer: false, timeout: 180000,
      // No gateway on port 9, whatever .env says: the Timeline's LiteLLM panel shows the gateway as stopped.
      env: { BURSA_DATA_DIR: './data/e2e-review', BURSA_WORKFLOW_MODE: 'evidence', BURSA_EXTRACTION_BACKEND: 'native', BURSA_LLM_PROVIDER: 'haiku', ANTHROPIC_API_KEY: '',
             BURSA_GATEWAY_URL: 'http://127.0.0.1:9' } },
    ui,
  ],
})
