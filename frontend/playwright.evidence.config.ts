import { defineConfig } from '@playwright/test'

export default defineConfig({
  testDir: './e2e', testMatch: 'evidence.spec.ts', workers: 1, timeout: 60000,
  outputDir: './test-results/evidence',
  use: { baseURL: 'http://127.0.0.1:5173', headless: true, viewport: {width:1440,height:1000} },
  webServer: [
    {command:'uv run --cache-dir .cache/uv --frozen uvicorn bursa.app:app --host 127.0.0.1 --port 8000',cwd:'..',url:'http://127.0.0.1:8000/health',reuseExistingServer:false,env:{BURSA_DATA_DIR:'./data/e2e-evidence',BURSA_WORKFLOW_MODE:'evidence',BURSA_EXTRACTION_BACKEND:'native',ANTHROPIC_API_KEY:''}},
    {command:'npm run dev',url:'http://127.0.0.1:5173',reuseExistingServer:false},
  ],
})
