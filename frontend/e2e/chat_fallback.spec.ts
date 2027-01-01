import { expect, test } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';

const __e2eDir = path.dirname(fileURLToPath(import.meta.url));
const FIXTURE = path.join(__e2eDir, 'fixtures', 'employee-handbook.txt');

test('fallback banner shows actual reason and badge survives reload', async ({ page }) => {
  await page.goto('/register');
  await page.getByLabel('Email').fill(`fallback-${Date.now()}@example.com`);
  await page.getByLabel('Password (min 8 characters)').fill('Fallback123!');
  await page.getByTestId('register-submit').click();

  await page.getByTestId('nav-library').click();
  await page.getByTestId('library-file-input').setInputFiles(FIXTURE);
  const row = page.getByTestId('doc-row-employee-handbook.txt');
  await expect(row).toContainText('Ready', { timeout: 60_000 });

  await page.getByTestId('new-chat-button').click();
  await page.getByTestId('chat-input').fill('How many days of annual leave do employees get?');
  await page.getByTestId('send-button').click();

  const signal = page.getByTestId('chat-fallback-signal');
  await expect(signal).toBeVisible({ timeout: 45_000 });
  // Isolated E2E env has no LLM keys, so the real reason must be shown (not a hardcoded rate-limit message).
  await expect(signal).toContainText(/No LLM API key is configured/i);
  const assistant = page.getByTestId('message-assistant').first();
  await expect(assistant.getByTestId('fallback-badge')).toBeVisible();

  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+$/);
  await page.reload();
  await expect(page.getByTestId('message-assistant').first().getByTestId('fallback-badge')).toBeVisible();
});
