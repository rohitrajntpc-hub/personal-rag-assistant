import { expect, test } from '@playwright/test';
import path from 'path';
import { fileURLToPath } from 'url';

const __e2eDir = path.dirname(fileURLToPath(import.meta.url));

const email = () => `platform-${Date.now()}-${Math.floor(Math.random() * 10000)}@example.com`;

const DOC_A =
  'Network Access Policy: All staff must connect through the company VPN when working remotely. ' +
  'VPN credentials expire every 90 days and are renewed through the IT helpdesk. ' +
  'Multi-factor authentication is mandatory for every VPN login.\n\n' +
  'Travel Policy: Domestic travel requires manager approval at least 5 business days ahead. ' +
  'Receipts must be uploaded within 14 days of the trip.';

const DOC_B =
  'Network Access Policy: Contractors may access internal systems using a scoped VPN account valid for 30 days. ' +
  'Contractor VPN access is reviewed weekly by the security team.\n\n' +
  'Hardware Policy: Laptops are replaced every 3 years. ' +
  'Security incidents must be reported within one hour of discovery.';

async function uploadDoc(page: import('@playwright/test').Page, name: string, content: string) {
  void content;
  const filePath = path.join(__e2eDir, 'fixtures', name); // relative to e2e spec
  await page.getByTestId('nav-library').click();
  await page.getByTestId('library-file-input').setInputFiles(filePath);
  const row = page.getByTestId(`doc-row-${name}`);
  await expect(row).toBeVisible();
  await expect(row).toContainText('Ready', { timeout: 60_000 });
}

test('platform: graph, research, study, briefing, voice, compare, memory lifecycle and privacy', async ({ page }) => {
  await page.goto('/register');
  await page.getByLabel('Email').fill(email());
  await page.getByLabel('Password (min 8 characters)').fill('Platform123!');
  await page.getByTestId('register-submit').click();
  await expect(page.getByRole('heading', { name: 'What would you like to know?' })).toBeVisible();

  await uploadDoc(page, 'network-policy.txt', DOC_A);
  await uploadDoc(page, 'contractor-policy.txt', DOC_B);

  // Cited chat + source verification panel
  await page.getByTestId('new-chat-button').click();
  await page.getByTestId('chat-input').fill('How often do VPN credentials expire?');
  await page.getByTestId('send-button').click();
  const assistant = page.getByTestId('message-assistant').first();
  await expect(assistant).toContainText(/90 days|VPN/i, { timeout: 45_000 });
  await assistant.getByTestId('verification-toggle').click();
  await expect(assistant).toContainText(/Coverage:|No stored verification/, { timeout: 15_000 });

  // Memory 2.0 lifecycle: create, archive, restore, history
  await page.getByTestId('nav-memory').click();
  await page.getByTestId('memory-content-input').fill('I prefer concise answers with citations.');
  await page.getByTestId('memory-add-button').click();
  await expect(page.getByTestId('memory-list')).toContainText('concise answers with citations');
  await page.getByRole('button', { name: 'Archive memory' }).first().click();
  await expect(page.getByText('concise answers with citations')).toHaveCount(0);
  await page.getByLabel('Status filter').selectOption('archived');
  await expect(page.getByTestId('memory-list')).toContainText('concise answers with citations');
  await page.getByRole('button', { name: 'Restore memory' }).first().click();
  await page.getByLabel('Status filter').selectOption('');
  await expect(page.getByTestId('memory-list')).toContainText('concise answers with citations');
  await page.getByRole('button', { name: 'Memory history' }).first().click();
  await expect(page.getByRole('heading', { name: 'Memory history' })).toBeVisible();
  await expect(page.getByText('created', { exact: true }).first()).toBeVisible();
  await page.keyboard.press('Escape');

  // Knowledge graph build + provenance
  await page.getByTestId('nav-graph').click();
  await page.getByRole('button', { name: /Build \/ Refresh/ }).click();
  await expect(page.getByRole('heading', { name: 'Entities', exact: true })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Relationships', exact: true })).toBeVisible();
  await expect(page.getByText(/No entities yet/)).toBeHidden({ timeout: 45_000 });

  // Autonomous research agent
  await page.getByTestId('nav-research').click();
  await page.getByPlaceholder('Ask a research question across your documents...').fill('What are the VPN access rules?');
  await page.getByRole('button', { name: 'Run research' }).click();
  await expect(page.getByText('Status: completed', { exact: false })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText('Saved reports')).toBeVisible();

  // Study mode: generate deck, show answer, record review
  await page.getByTestId('nav-study').click();
  await page.getByPlaceholder('e.g. VPN policy').fill('VPN policy');
  await page.getByRole('button', { name: 'Generate', exact: true }).click();
  await expect(page.getByText('Study material generated')).toBeVisible({ timeout: 45_000 });
  await expect(page.getByText('Show answer').first()).toBeVisible();
  await page.getByText('Show answer').first().click();
  await page.getByRole('button', { name: 'I knew it' }).first().click();
  await expect(page.getByText('Progress saved')).toBeVisible();

  // Productivity briefing & action item completion
  await page.getByTestId('nav-briefing').click();
  await page.getByRole('button', { name: 'Generate daily' }).click();
  await expect(page.getByText('Briefing generated')).toBeVisible({ timeout: 45_000 });
  await expect(page.getByText('Open action items')).toBeVisible();

  // Voice assistant: typed question then navigation command
  await page.getByTestId('nav-voice').click();
  await page.getByPlaceholder('Or type a voice command/question...').fill('What does the VPN policy say?');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect(page.getByText('Assistant', { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/VPN|policy|documents/i).last()).toBeVisible();
  await page.getByPlaceholder('Or type a voice command/question...').fill('open memory');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect(page).toHaveURL(/\/memory$/);

  // Document comparison + protected Markdown export
  await page.getByTestId('nav-compare').click();
  await page.getByRole('button', { name: 'network-policy.txt' }).click();
  await page.getByRole('button', { name: 'contractor-policy.txt' }).click();
  await page.getByRole('button', { name: 'Compare selected' }).click();
  await expect(page.getByText(/Similarities|Contradictions/).first()).toBeVisible({ timeout: 45_000 });
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export comparison' }).click();
  expect((await download).suggestedFilename()).toBe('comparison.md');

  // Settings: data export, provider health, purge + reindex
  await page.getByTestId('nav-settings').click();
  const exportDownload = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Export my data' }).click();
  expect((await exportDownload).suggestedFilename()).toMatch(/personal-rag-export-.*\.json/);
  await expect(page.getByText(/Providers \(7 days\)/)).toBeVisible();
  page.once('dialog', (d) => d.accept());
  await page.getByRole('button', { name: 'Purge derived data' }).click();
  await expect(page.getByText(/are re-indexing from their originals/)).toBeVisible({ timeout: 60_000 });
  await page.getByTestId('nav-library').click();
  await expect(page.getByTestId('doc-row-network-policy.txt')).toContainText('Ready', { timeout: 60_000 });
});
