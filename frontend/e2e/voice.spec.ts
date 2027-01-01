import { expect, test } from '@playwright/test';

test('voice assistant: speech-to-text input, read-aloud output, settings and export', async ({ page }) => {
  await page.addInitScript(() => {
    const w = window as any;
    w.__spoken = [] as Array<{ text: string; lang: string; rate: number }>;
    w.__langs = [] as string[];

    const define = (name: string, value: unknown) =>
      Object.defineProperty(window, name, { configurable: true, writable: true, value });

    define(
      'SpeechSynthesisUtterance',
      function (this: any, text: string) {
        this.text = text;
        this.lang = '';
        this.rate = 1;
      },
    );
    let active: any = null;
    define('speechSynthesis', {
      getVoices: () => [],
      cancel: () => {
        if (active) {
          const prev = active;
          active = null;
          prev.onend?.();
        }
      },
      speak: (utterance: any) => {
        active = utterance;
        w.__spoken.push({ text: utterance.text, lang: utterance.lang, rate: utterance.rate });
        setTimeout(() => utterance.onstart?.(), 0);
      },
    });

    define('SpeechRecognition', class {
      lang = 'en-US';
      continuous = false;
      interimResults = false;
      maxAlternatives = 1;
      onresult: ((event: any) => void) | null = null;
      onerror: ((event: any) => void) | null = null;
      onend: (() => void) | null = null;
      start() {
        w.__langs.push(this.lang);
        w.__finishRecognition = () => {
          this.onresult?.({ resultIndex: 0, results: [{ isFinal: false, 0: { transcript: 'How many days' } }] });
          this.onresult?.({
            resultIndex: 0,
            results: [{ isFinal: true, 0: { transcript: 'How many days of annual leave do employees get?' } }],
          });
          this.onend?.();
        };
      }
      stop() {
        this.onend?.();
      }
      abort() {}
    });
  });

  await page.goto('/register');
  await page.getByLabel('Email').fill(`voice-${Date.now()}@example.com`);
  await page.getByLabel('Password (min 8 characters)').fill('VoicePass123!');
  await page.getByTestId('register-submit').click();
  await expect(page.getByRole('heading', { name: 'What would you like to know?' })).toBeVisible();

  await page.getByTestId('nav-library').click();
  await page.getByTestId('library-file-input').setInputFiles({
    name: 'leave-policy.txt',
    mimeType: 'text/plain',
    buffer: Buffer.from('Annual Leave Policy: Full-time employees receive 24 days of paid annual leave per calendar year.'),
  });
  await expect(page.getByTestId('doc-row-leave-policy.txt')).toContainText('Ready', { timeout: 60_000 });

  await page.getByTestId('new-chat-button').click();
  await expect(page.getByRole('heading', { name: /Ask your knowledge base|What would you like to know/ })).toBeVisible();

  // Speak a question; auto-send is enabled by default
  await page.getByTestId('voice-mic-button').click();
  await expect(page.getByTestId('voice-listening-indicator')).toBeVisible();
  await page.evaluate(() => (window as any).__finishRecognition());
  await expect(page.getByTestId('message-assistant').first()).toContainText('24 days', { timeout: 45_000 });
  expect(await page.evaluate(() => (window as any).__langs)).toContain('en-US');

  // Read the answer aloud, and stop speaking
  await page.getByTestId('voice-speak-button').first().click();
  await expect(page.getByTestId('voice-speaking-indicator')).toBeVisible();
  await expect
    .poll(() => page.evaluate(() => (window as any).__spoken.length))
    .toBeGreaterThanOrEqual(1);
  const spoken = await page.evaluate(() => (window as any).__spoken);
  expect(spoken[0].text).toContain('24 days');
  await page.getByTestId('voice-stop-speaking').click();
  await expect(page.getByTestId('voice-speaking-indicator')).toBeHidden();

  // Configure Hindi voice input and auto-read-aloud
  await page.getByTestId('nav-settings').click();
  await expect(page.getByTestId('voice-settings')).toBeVisible();
  await page.getByTestId('voice-lang-select').selectOption('hi-IN');
  await page.getByTestId('voice-auto-speak').check();
  await page.getByTestId('voice-auto-send').uncheck();

  await page.getByTestId('new-chat-button').click();
  await page.getByTestId('voice-mic-button').click();
  await expect(page.getByTestId('voice-listening-indicator')).toBeVisible();
  await page.evaluate(() => (window as any).__finishRecognition());
  await expect(page.getByTestId('chat-input')).toHaveValue(/annual leave/i);
  expect(await page.evaluate(() => (window as any).__langs)).toContain('hi-IN');

  // With auto-speak on, completed answers are read aloud automatically
  await page.getByTestId('send-button').click();
  await expect(page.getByTestId('message-assistant').first()).toContainText('24 days', { timeout: 45_000 });
  await expect
    .poll(() => page.evaluate(() => (window as any).__spoken.length))
    .toBeGreaterThanOrEqual(2);

  // Export conversation as Markdown
  const downloadPromise = page.waitForEvent('download');
  await page.getByTestId('export-chat-button').click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/\.md$/);
});
