import { defineConfig, devices } from '@playwright/test'

const BASE_URL = 'http://127.0.0.1:4173'
const APP_UA_SUFFIX = ' PickARecipeApp/100 (android; bridge 1)'

// Runs against the built dist (npm run build first), as the server ships it.
export default defineConfig({
  testDir: './e2e',
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: BASE_URL, locale: 'en-US', trace: 'retain-on-failure' },
  projects: [
    { name: 'browser', testMatch: 'browser.spec.ts', use: { ...devices['Desktop Chrome'] } },
    {
      name: 'app-mode',
      testMatch: 'app-mode.spec.ts',
      use: { ...devices['Pixel 7'], userAgent: devices['Pixel 7'].userAgent + APP_UA_SUFFIX },
    },
  ],
  webServer: {
    command: 'npm run preview -- --host 127.0.0.1 --port 4173 --strictPort',
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
  },
})
