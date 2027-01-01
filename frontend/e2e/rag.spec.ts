import { expect, test } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';

const __e2eDir = path.dirname(fileURLToPath(import.meta.url));
const DOC_FIXTURE = path.join(__e2eDir, 'fixtures', 'employee-handbook.txt');

const email = () => `rag-${Date.now()}-${Math.floor(Math.random() * 10000)}@example.com`;
const DOC_TEXT =
  'Annual Leave Policy: Full-time employees receive 24 days of paid annual leave per calendar year. ' +
  'Leave requests must be submitted at least 7 days in advance using the HR portal. ' +
  'Unused leave up to 5 days may be carried into the next year. ' +
  'Emergency leave is available on the same day with manager notification.\n\n' +
  'Remote Work Policy: Employees may work remotely up to 3 days per week. ' +
  'Core collaboration hours are 10:00 to 16:00 local time. ' +
  'Security requires a VPN connection when accessing internal systems from outside the office.';

test('upload, search, cited chat, memory, agents and stats end-to-end', async ({ page }) => {
  await page.goto('/register');
  await page.getByLabel('Email').fill(email());
  await page.getByLabel('Password (min 8 characters)').fill('RagPass123!');
  await page.getByTestId('register-submit').click();
  await expect(page.getByRole('heading', { name: 'What would you like to know?' })).toBeVisible();

  // Create a collection and upload a document
  await page.getByTestId('nav-library').click();
  await page.getByPlaceholder('New collection name').fill('HR Policies');
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(page.getByRole('button', { name: /HR Policies/ })).toBeVisible();
  await page.getByLabel('Upload into collection').selectOption({ label: 'Into: HR Policies' });

  await page.getByTestId('library-file-input').setInputFiles(DOC_FIXTURE);
  const row = page.getByTestId('doc-row-employee-handbook.txt');
  await expect(row).toBeVisible();
  await expect(row).toContainText('Ready', { timeout: 60_000 });

  // Preview chunks
  await row.getByRole('button', { name: 'Preview chunks' }).click();
  await expect(page.getByText(/Annual Leave Policy/).first()).toBeVisible();
  await page.keyboard.press('Escape');

  // Search: keyword + hybrid with highlighted snippet
  await page.getByTestId('nav-search').click();
  await page.getByTestId('search-input').fill('remote work VPN');
  await page.getByTestId('search-submit').click();
  await expect(page.getByTestId('search-results')).toContainText('employee-handbook.txt', { timeout: 30_000 });
  await expect(page.getByTestId('search-results')).toContainText('VPN');
  await page.getByTestId('search-mode-select').selectOption('semantic');
  await expect(page.getByTestId('search-results')).toContainText('employee-handbook.txt', { timeout: 30_000 });

  // Cited chat with streaming
  await page.getByTestId('new-chat-button').click();
  await page.getByTestId('chat-input').fill('How many days of annual leave do employees get?');
  await page.getByTestId('send-button').click();
  const assistant = page.getByTestId('message-assistant').first();
  await expect(assistant).toBeVisible({ timeout: 45_000 });
  await expect(assistant).toContainText(/24 days|annual leave/i);
  await expect(assistant).toContainText('1 source');
  await assistant.getByRole('button', { name: '1 source' }).click();
  await expect(page.getByRole('heading', { name: 'Sources (1)' })).toBeVisible();
  await expect(page.getByText('employee-handbook.txt').first()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Close sources' })).toBeVisible();

  // Reload chat and verify persistence
  await expect(page).toHaveURL(/\/chat\/[0-9a-f-]+$/);
  await page.reload();
  await expect(page.getByTestId('message-user').first()).toContainText('annual leave');
  await expect(page.getByTestId('message-assistant').first()).toBeVisible();

  // Memory CRUD
  await page.getByTestId('nav-memory').click();
  await page.getByTestId('memory-content-input').fill('I prefer concise answers with bullet points.');
  await page.getByTestId('memory-add-button').click();
  await expect(page.getByTestId('memory-list')).toContainText('concise answers with bullet points');
  await page.getByRole('button', { name: 'Edit memory' }).first().click();
  await expect(page.getByRole('heading', { name: 'Edit memory' })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading', { name: 'Edit memory' })).toBeHidden();

  // Agent run with tool logs
  await page.getByTestId('nav-agents').click();
  await page.getByTestId('agent-task-input').fill('Summarize the annual leave policy');
  await page.getByTestId('agent-run-button').click();
  await expect(page.getByTestId('agent-result')).toBeVisible({ timeout: 45_000 });
  await expect(page.getByTestId('agent-status')).toContainText('completed');
  await expect(page.getByTestId('agent-result')).toContainText('Tool logs');

  // Stats overview shows real activity
  await page.goto('/stats');
  await expect(page.getByText('Ready documents')).toBeVisible();
  await expect(page.getByText('Conversations')).toBeVisible();
});
