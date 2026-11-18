import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

async function signIn(page) {
  await page.goto('/app/');
  await page.getByRole('button', { name: 'Sign in', exact: true }).first().click();
  await page.getByLabel('Username').fill('reader_1');
  await page.getByLabel('Password').fill('a long test password');
  await page.locator('.auth-dialog').getByRole('button', { name: 'Sign in', exact: true }).last().click();
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
}

test('ask, citation display, and retry reuse the idempotency key', async ({ page }) => {
  let askCount = 0;
  const askBodies = [];
  await page.route('**/api/v1/auth/login', (route) => route.fulfill({ json: {
    access_token: 'test-token', token_type: 'bearer', expires_in: 3600, user: { id: 'u1', username: 'reader_1' },
  } }));
  await page.route('**/api/v1/conversations', (route) => route.request().method() === 'GET'
    ? route.fulfill({ json: [] }) : route.fulfill({ json: {} }));
  await page.route('**/api/v1/documents', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/chat/ask', async (route) => {
    askCount += 1;
    askBodies.push(route.request().postDataJSON());
    if (askCount === 1) return route.fulfill({ status: 502, json: { detail: { code: 'upstream_failure', message: 'Failed safely.' } } });
    return route.fulfill({ json: {
      answer: 'The file says the value is 42.', found: true, summary: 'The value is 42.',
      points: [{ heading: 'Value', detail: 'It is 42.', source_ids: [1] }],
      citations: [{ source_id: 1, citation: 'guide.txt', page_number: 1, content: 'The value is 42.' }],
      conversation_id: 'conversation-1',
    } });
  });
  await signIn(page);
  const theme = page.getByRole('combobox', { name: 'Theme' });
  await theme.selectOption('dark');
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  const composer = page.getByRole('textbox', { name: 'Question' });
  await composer.fill('What is the value?');
  await page.getByRole('button', { name: 'Send question' }).click();
  await expect(page.getByRole('alert')).toContainText('temporarily unavailable');
  await page.getByRole('button', { name: 'Retry question' }).click();
  await expect(page.getByText('The value is 42.', { exact: true }).first()).toBeVisible();
  expect(askBodies).toHaveLength(2);
  expect(askBodies[0].idempotency_key).toBe(askBodies[1].idempotency_key);
  await page.getByRole('button', { name: 'Show source guide.txt · p.1' }).click();
  await expect(page.getByText('The value is 42.', { exact: true }).last()).toBeVisible();
  const darkScan = await new AxeBuilder({ page }).analyze();
  expect(darkScan.violations).toEqual([]);
  await theme.selectOption('light');
  const lightScan = await new AxeBuilder({ page }).analyze();
  expect(lightScan.violations).toEqual([]);
});

test('upload progress and document status become visible', async ({ page }) => {
  let ready = false;
  await page.route('**/api/v1/auth/login', (route) => route.fulfill({ json: {
    access_token: 'test-token', token_type: 'bearer', expires_in: 3600, user: { id: 'u1', username: 'reader_1' },
  } }));
  await page.route('**/api/v1/conversations', (route) => route.fulfill({ json: [] }));
  await page.route('**/api/v1/documents', (route) => route.fulfill({ json: ready ? [
    { document_id: 'doc-1', filename: 'fixture.txt', status: 'ready' },
  ] : [] }));
  await page.route('**/api/v1/documents/upload', (route) => {
    ready = true;
    return route.fulfill({ status: 202, json: { document_id: 'doc-1', filename: 'fixture.txt', status: 'pending', status_url: '/api/v1/documents/doc-1/status' } });
  });
  await page.route('**/api/v1/documents/doc-1/status', (route) => route.fulfill({ json: { document_id: 'doc-1', filename: 'fixture.txt', status: 'ready' } }));
  await signIn(page);
  await page.getByLabel('Choose a document').setInputFiles({ name: 'fixture.txt', mimeType: 'text/plain', buffer: Buffer.from('fixture content') });
  await expect(page.getByText('Ready to use in chat.')).toBeVisible();
  await expect(page.getByText('fixture.txt').first()).toBeVisible();
});

test('mobile sidebar closes after selection and layout has no horizontal overflow at 320px and simulated 200% zoom', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 780 });
  await page.route('**/api/v1/auth/login', (route) => route.fulfill({ json: {
    access_token: 'test-token', token_type: 'bearer', expires_in: 3600, user: { id: 'u1', username: 'reader_1' },
  } }));
  await page.route('**/api/v1/conversations', (route) => route.fulfill({ json: [
    { id: 'conversation-1', title: 'A saved chat', document_ids: [], created_at: '', updated_at: '' },
  ] }));
  await page.route('**/api/v1/conversations/conversation-1', (route) => {
    if (route.request().method() === 'PATCH') return route.fulfill({ json: {
      id: 'conversation-1', title: 'Renamed chat', document_ids: [], created_at: '', updated_at: '',
    } });
    if (route.request().method() === 'DELETE') return route.fulfill({ status: 204 });
    return route.fulfill({ json: { id: 'conversation-1', title: 'A saved chat', document_ids: [], messages: [] } });
  });
  await page.route('**/api/v1/documents', (route) => route.fulfill({ json: [] }));
  await signIn(page);
  const menu = page.getByRole('button', { name: 'Open sidebar' });
  await menu.click();
  await expect(page.getByRole('complementary', { name: 'Workspace' }).getByRole('button', { name: 'Close sidebar' })).toBeVisible();
  await page.getByRole('button', { name: 'Rename A saved chat' }).click();
  const renameInput = page.getByRole('textbox', { name: 'Conversation name' });
  await renameInput.fill('Renamed chat');
  await page.getByRole('button', { name: 'Save conversation name' }).click();
  await expect(page.getByRole('button', { name: 'Renamed chat', exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(menu).toBeFocused();
  await menu.click();
  await page.keyboard.press('Tab'); // Close control -> New chat
  await page.keyboard.press('Tab'); // New chat -> selected conversation
  await expect(page.getByRole('button', { name: 'Renamed chat', exact: true })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('button', { name: 'Open sidebar' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  await page.setViewportSize({ width: 375, height: 820 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  // A 188px CSS viewport represents a 375px viewport at approximately 200% zoom.
  await page.setViewportSize({ width: 188, height: 410 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(188);
  await page.getByRole('button', { name: 'Open sidebar' }).click();
  await page.getByRole('button', { name: 'Delete Renamed chat' }).click();
  await page.getByRole('dialog', { name: 'Delete this conversation?' }).getByRole('button', { name: 'Delete conversation' }).click();
  await expect(page.getByText('No conversations yet.')).toBeVisible();
  const scan = await new AxeBuilder({ page }).analyze();
  expect(scan.violations).toEqual([]);
});
