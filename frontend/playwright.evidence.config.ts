import { defineConfig } from '@playwright/test'
import { apiPort, backend, ui, uiPort } from './e2e/ports'

export default defineConfig({
  testDir: './e2e', testMatch: 'evidence.spec.ts', workers: 1, timeout: 60000,
  outputDir: './test-results/evidence',
  use: { baseURL: `http://127.0.0.1:${uiPort}`, headless: true, viewport: {width:1440,height:1000} },
  webServer: [
    {command:backend,cwd:'..',url:`http://127.0.0.1:${apiPort}/health`,reuseExistingServer:false,env:{BURSA_DATA_DIR:'./data/e2e-evidence',BURSA_WORKFLOW_MODE:'evidence',BURSA_EXTRACTION_BACKEND:'native',BURSA_LLM_PROVIDER:'haiku',ANTHROPIC_API_KEY:''}},
    ui,
  ],
})
