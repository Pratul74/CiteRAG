import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e',
  timeout: 20000,
  use: { baseURL: 'http://127.0.0.1:4173/app/', ...devices['Desktop Chrome'] },
  webServer: {
    command: 'npm run dev -- --port 4173',
    url: 'http://127.0.0.1:4173/app/',
    reuseExistingServer: !process.env.CI,
    timeout: 30000,
  },
});
