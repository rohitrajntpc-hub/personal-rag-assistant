import { existsSync } from 'node:fs';
import { defineConfig, devices } from '@playwright/test';

function assertSafeE2EDatabase(url: string): void {
  let parsed: URL;
  try {
    parsed = new URL(url);
  } catch {
    throw new Error('E2E_DATABASE_URL must be a valid PostgreSQL URL');
  }
  const dbName = parsed.pathname.replace(/^\//, '');
  const ok = dbName === 'rag_assistant_test' || dbName.startsWith('rag_assistant_test_');
  if (!/^postgresql(?:\+asyncpg|\+psycopg)?:$/.test(parsed.protocol) || !ok) {
    throw new Error(
      `Refusing to run Playwright against non-test database "${dbName}". Use a dedicated rag_assistant_test* database.`,
    );
  }
}

const windowsBrowserCache = 'D:\\dev-cache\\playwright';
if (process.platform === 'win32' && !process.env.PLAYWRIGHT_BROWSERS_PATH && existsSync(windowsBrowserCache)) {
  process.env.PLAYWRIGHT_BROWSERS_PATH = windowsBrowserCache;
}
const python = process.env.E2E_PYTHON ?? (
  process.platform === 'win32' ? '..\\.venv\\Scripts\\python.exe' : '../.venv/bin/python'
);

const apiPort = Number(process.env.E2E_API_PORT || 8101);
const webPort = Number(process.env.E2E_WEB_PORT || 5176);
const apiOrigin = `http://127.0.0.1:${apiPort}`;
const webOrigin = `http://127.0.0.1:${webPort}`;
const e2eDbUrl =
  process.env.E2E_DATABASE_URL ||
  'postgresql+asyncpg://rag:rag@127.0.0.1:5433/rag_assistant_test_e2e';
const e2eDbUrlSync =
  process.env.E2E_DATABASE_URL_SYNC || e2eDbUrl.replace('postgresql+asyncpg://', 'postgresql+psycopg://');
const e2eRedisUrl = process.env.E2E_REDIS_URL || 'redis://127.0.0.1:6379/15';
const e2eUploadDir = process.env.E2E_UPLOAD_DIR || '../uploads/qa_e2e';

assertSafeE2EDatabase(e2eDbUrl);
assertSafeE2EDatabase(e2eDbUrlSync);

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  reporter: [['list']],
  use: {
    baseURL: webOrigin,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    headless: true,
    ...devices['Desktop Chrome'],
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `"${python}" -m alembic upgrade head && "${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: '../backend',
      url: `${apiOrigin}/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      stdout: 'ignore',
      stderr: 'pipe',
      env: {
        ...process.env,
        DATABASE_URL: e2eDbUrl,
        DATABASE_URL_SYNC: e2eDbUrlSync,
        REDIS_URL: e2eRedisUrl,
        ENVIRONMENT: 'test',
        DEBUG: 'false',
        ALLOW_DEBUG_RESET_TOKEN: 'true',
        JWT_SECRET: process.env.E2E_JWT_SECRET || 'e2e-test-jwt-secret-key-at-least-32-chars-long',
        GROQ_API_KEY: '',
        GEMINI_API_KEY: '',
        GROQ_BACKUP_MODEL: '',
        GEMINI_CHAT_ENABLED: 'false',
        UPLOAD_DIR: e2eUploadDir,
        CORS_ORIGINS: webOrigin,
        APP_BASE_URL: webOrigin,
        TRUSTED_PROXY_IPS: '',
      },
    },
    {
      command: `npm run dev -- --mode e2e --host 127.0.0.1 --port ${webPort} --strictPort`,
      cwd: '.',
      url: webOrigin,
      env: {
        ...process.env,
        VITE_API_TARGET: apiOrigin,
      },
      reuseExistingServer: false,
      timeout: 60_000,
      stdout: 'ignore',
      stderr: 'pipe',
    },
  ],
});
