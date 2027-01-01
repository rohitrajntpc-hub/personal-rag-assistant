import { expect, test } from '@playwright/test';

const uniqueEmail = (prefix: string) => `${prefix}-${Date.now()}-${Math.floor(Math.random() * 10000)}@example.com`;

async function register(page: import('@playwright/test').Page, email: string, password: string, name = 'Tester') {
  await page.goto('/register');
  await page.getByLabel('Display name (optional)').fill(name);
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password (min 8 characters)').fill(password);
  await page.getByTestId('register-submit').click();
  await expect(page.getByRole('heading', { name: 'What would you like to know?' })).toBeVisible();
}

test('registration, theme toggle, Hindi locale, logout, password reset and login', async ({ page }) => {
  const email = uniqueEmail('auth');
  const password = 'StrongPass123!';
  await register(page, email, password, 'Rohit');

  // Light/dark theme toggles without reload, with calm content-first design tokens
  await expect(page.locator('html')).not.toHaveClass(/dark/);
  const lightStyles = await page.evaluate(() => {
    const root = getComputedStyle(document.documentElement);
    const body = getComputedStyle(document.body);
    return {
      accent: root.getPropertyValue('--accent').trim(),
      font: body.fontFamily,
      weight: body.fontWeight,
      bgImage: body.backgroundImage,
    };
  });
  expect(lightStyles.accent).toBe('175 84% 25%'); // #0F766E
  expect(lightStyles.font).toContain('Inter');
  expect(lightStyles.font).toContain('Noto Sans Devanagari');
  expect(lightStyles.weight).toBe('400');
  expect(lightStyles.bgImage).toBe('none');

  await page.getByTestId('theme-toggle').click();
  await expect(page.locator('html')).toHaveClass(/dark/);
  const darkAccent = await page.evaluate(() =>
    getComputedStyle(document.documentElement).getPropertyValue('--accent').trim(),
  );
  expect(darkAccent).toBe('172 66% 50%'); // #2DD4BF
  await page.getByTestId('theme-toggle').click();
  await expect(page.locator('html')).not.toHaveClass(/dark/);

  // Settings: switch UI language to Hindi
  await page.getByTestId('nav-settings').click();
  await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();
  await page.getByRole('button', { name: 'हिंदी', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'सेटिंग्स' })).toBeVisible();
  await page.getByRole('button', { name: 'English', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Settings' })).toBeVisible();

  // Logout
  await page.getByTestId('user-menu-trigger').click();
  await page.getByRole('menuitem', { name: /Log out/ }).click();
  await expect(page.getByTestId('login-form')).toBeVisible();

  // Invalid login shows real error
  await page.getByLabel('Email').fill(email);
  await page.getByLabel('Password').fill('WrongPassword123');
  await page.getByTestId('login-submit').click();
  await expect(page.getByRole('alert')).toContainText('Invalid email or password');

  // Forgot password -> dev reset link -> new password (or clear SMTP warning in production)
  await page.getByRole('link', { name: 'Forgot password?' }).click();
  await page.getByPlaceholder('you@example.com').fill(email);
  await page.getByRole('button', { name: 'Generate reset token' }).click();
  const resetLink = page.getByRole('link', { name: 'Open reset page with token' });
  const smtpWarning = page.getByText(/Password reset email delivery is not configured/i);
  const resetOutcome = await Promise.race([
    resetLink.waitFor({ state: 'visible', timeout: 15000 }).then(() => 'link').catch(() => null),
    smtpWarning.waitFor({ state: 'visible', timeout: 15000 }).then(() => 'smtp').catch(() => null),
  ]);
  if (resetOutcome === 'link') {
    await resetLink.click();
    await page.getByLabel('New password').fill('NewStrongPass456!');
    await page.getByRole('button', { name: 'Reset password' }).click();
    await expect(page.getByText('Password reset successful')).toBeVisible();
    await page.goto('/login');
    await page.getByLabel('Email').fill(email);
    await page.getByLabel('Password').fill('NewStrongPass456!');
  } else {
    await expect(smtpWarning).toBeVisible();
    // Production mode without SMTP configured: verify the clear error and continue with original password.
    await page.goto('/login');
    await page.getByLabel('Email').fill(email);
    await page.getByLabel('Password').fill(password);
  }
  await page.getByTestId('login-submit').click();
  await expect(page.getByRole('heading', { name: 'What would you like to know?' })).toBeVisible();
});

test('expired access token refreshes once and missing refresh returns to login', async ({ page }) => {
  await register(page, uniqueEmail('refresh'), 'RenewPass123!', 'Refresh QA');
  let refreshes = 0;
  await page.route('**/api/auth/refresh', async (route) => {
    refreshes += 1;
    await route.continue();
  });
  await page.evaluate(() => {
    const state = JSON.parse(localStorage.getItem('rag-auth-storage')!);
    state.state.accessToken = 'expired-quality-test-token';
    localStorage.setItem('rag-auth-storage', JSON.stringify(state));
  });
  // A new navigation loads the stale access token before sidebar and library requests.
  await page.goto('/library');
  await expect(page.getByText('No documents found')).toBeVisible();
  await expect.poll(() => refreshes).toBe(1);

  await page.evaluate(() => {
    const state = JSON.parse(localStorage.getItem('rag-auth-storage')!);
    state.state.accessToken = 'expired-quality-test-token';
    state.state.refreshToken = null;
    localStorage.setItem('rag-auth-storage', JSON.stringify(state));
  });
  await page.goto('/library');
  await expect(page.getByTestId('login-form')).toBeVisible();
  expect(refreshes).toBe(1);
});

test('user isolation: documents and conversations are private per account' , async ({ browser }) => {
  const ctxA = await browser.newContext();
  const ctxB = await browser.newContext();
  try {
    const pageA = await ctxA.newPage();
    const emailA = uniqueEmail('owner');
    await register(pageA, emailA, 'OwnerPass123!', 'Owner A');

    await pageA.getByTestId('nav-library').click();
    await pageA.getByTestId('library-file-input').setInputFiles({
      name: 'private-notes.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('Project Orion launch date is 14 March. Lead engineer is Ananya.'),
    });
    await expect(pageA.getByTestId('doc-row-private-notes.txt')).toBeVisible();
    await expect(pageA.getByTestId('doc-row-private-notes.txt')).toContainText('Ready', { timeout: 45_000 });

    await pageA.getByTestId('new-chat-button').click();
    await pageA.getByTestId('chat-input').fill('When is Project Orion launching?');
    await pageA.getByTestId('send-button').click();
    const assistantA = pageA.getByTestId('message-assistant').first();
    await expect(assistantA).toBeVisible({ timeout: 45_000 });
    await expect(assistantA).toContainText(/14\s+March|Project\s+Orion/);

    const pageB = await ctxB.newPage();
    await register(pageB, uniqueEmail('other'), 'OtherPass123!', 'Other B');
    await pageB.getByTestId('nav-library').click();
    await expect(pageB.getByText('No documents found')).toBeVisible();
    await expect(pageB.getByTestId('doc-row-private-notes.txt')).toHaveCount(0);

    await pageB.getByTestId('new-chat-button').click();
    await expect(pageB.getByText('No conversations yet.')).toBeVisible();
    await pageB.getByTestId('chat-input').fill('When is Project Orion launching?');
    await pageB.getByTestId('send-button').click();
    const assistantB = pageB.getByTestId('message-assistant').first();
    await expect(assistantB).toBeVisible({ timeout: 45_000 });
    // Security property: user B must never see user A's private document facts.
    await expect(assistantB).not.toContainText('14 March');
    await expect(assistantB).not.toContainText('Ananya');
    await expect(assistantB).not.toContainText('private-notes.txt');

    // Switching identities in the same browser must also clear cached query data.
    await pageA.getByTestId('user-menu-trigger').click();
    await pageA.getByRole('menuitem', { name: /Log out/ }).click();
    await register(pageA, uniqueEmail('switch'), 'OtherPass123!', 'Other C');
    await pageA.getByTestId('nav-library').click();
    await expect(pageA.getByTestId('doc-row-private-notes.txt')).toHaveCount(0);
    await expect(pageA.getByText('No documents found')).toBeVisible();
  } finally {
    await ctxA.close();
    await ctxB.close();
  }
});
