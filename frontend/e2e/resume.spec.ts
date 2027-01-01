import { expect, test } from '@playwright/test';

test('generates a resume from the authenticated builder', async ({ page }) => {
  await page.goto('/register');
  await page.getByLabel('Email').fill(`resume-${Date.now()}@example.com`);
  await page.getByLabel('Password (min 8 characters)').fill('RagPass123!');
  await page.getByTestId('register-submit').click();
  await page.getByTestId('nav-resume').click();
  await page.getByLabel('Full name').fill('Sam Patel');
  await page.getByLabel('Job title').fill('Developer');
  await page.getByLabel('Company').fill('Example');
  await page.getByLabel('Achievements, one per line').fill('Built a search index');
  await page.getByLabel('Template').selectOption('modern');
  await page.getByRole('button', { name: 'Generate resume' }).click();
  const preview = page.frameLocator('iframe[title="Generated resume"]');
  await expect(preview.getByRole('heading', { name: 'Sam Patel' })).toBeVisible();
  await expect(preview.getByText('Built a search index')).toBeVisible();
  const download = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Download HTML' }).click();
  expect((await download).suggestedFilename()).toBe('resume.html');
});
