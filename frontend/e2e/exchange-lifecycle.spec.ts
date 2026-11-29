import { expect, test } from '@playwright/test';

test('full Secret Santa lifecycle in local debug mode', async ({ page }) => {
  const personaSelect = page.locator('#debug-persona-select');
  const sectionNav = page.getByRole('navigation', { name: 'Exchange sections' });
  const exchangeHeader = page.locator('main header');

  // 1. Unverified guard
  await page.goto('/join/WINTER26');
  await page.getByRole('button', { name: 'Reset data' }).click();
  await personaSelect.selectOption('user-casey');
  await page.getByRole('button', { name: 'Join exchange' }).click();
  await expect(page.getByRole('alert')).toContainText(
    'Email verification is required to join an exchange.',
  );

  // 2. Sign-up + OTP verification + XSS URL guard + Join
  await personaSelect.selectOption('');
  const uniqueEmail = `morgan.${Date.now()}@example.com`;
  await page.locator('#auth-name').fill('Morgan Quinn');
  await page.locator('#auth-email').fill(uniqueEmail);
  await page.locator('#auth-password').fill('SleighRide2026!');
  await page.locator('form button[type="submit"]').click();

  const debugOtpNotice = page.getByText(/Debug code:\s*\d{6}/);
  await expect(debugOtpNotice).toBeVisible();
  const otpMatch = (await debugOtpNotice.innerText()).match(/\d{6}/);
  expect(otpMatch).not.toBeNull();

  await page.locator('#auth-verify-otp-0').fill(otpMatch![0]);
  await expect(page.getByRole('heading', { name: 'Join this exchange' })).toBeVisible();

  await page.getByLabel('Gift idea 1', { exact: true }).fill('Ceramic travel mug');
  await page.getByLabel('Optional link for idea 1', { exact: true }).fill('javascript:alert(1)');
  await page.getByRole('button', { name: 'Join exchange' }).click();
  await expect(
    page.locator('[role="alert"]', { hasText: 'Only http:// and https:// links are allowed.' }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/join\/WINTER26$/);

  await page
    .getByLabel('Optional link for idea 1', { exact: true })
    .fill('https://example.com/mug');
  await page.getByRole('button', { name: 'Join exchange' }).click();
  await expect(page).toHaveURL(/\/exchanges\/ex-open-winter$/);
  await expect(exchangeHeader).toContainText('5 of 5 participants');

  // 3. Organizer blind draw + secrecy + reveal
  await personaSelect.selectOption('user-alex');
  await expect(page.getByText('Roster: 5 of 5 joined')).toBeVisible();
  await expect(page.getByText('Exclusions: 2 active')).toBeVisible();
  await page.getByRole('button', { name: 'Draw names now' }).click();
  await page.getByRole('button', { name: 'Confirm blind draw' }).click();
  await expect(exchangeHeader.getByText('Names drawn', { exact: true })).toBeVisible();

  await sectionNav.getByRole('link', { name: /Secret Match/ }).click();
  await page.getByRole('button', { name: 'Break seal & peek (10s)' }).click();

  const matchHeaders = page.getByText('Your Anonymous Gifter match');
  await expect(matchHeaders).toHaveCount(1);
  const matchSection = page.locator('section', { hasText: 'Your Anonymous Gifter match' });
  const revealedName = (await matchSection.locator('h2').innerText()).trim();
  expect(revealedName).not.toBe('');
  expect(revealedName).not.toBe('Alex Rivera');
  expect(revealedName).not.toBe('Jordan Lee');

  // 4. Anonymous Q&A + identity leak guard
  await sectionNav.getByRole('link', { name: /Q&A/ }).click();
  const messageInput = page.locator('#anon-message-input');
  const sendButton = page.getByRole('button', { name: 'Send', exact: true });

  await messageInput.fill("Hey, it's Alex Rivera!");
  await expect(page.locator('#qa-composer-alert')).toBeVisible();
  await expect(sendButton).toBeDisabled();

  await messageInput.fill('Do you prefer coffee or tea?');
  await expect(sendButton).toBeEnabled();
  await sendButton.click();

  const qaPanel = page.locator('#panel-qa');
  await expect(qaPanel).toContainText('Do you prefer coffee or tea?');

  const knownPersonaIds: Record<string, string> = {
    'Sam Patel': 'user-sam',
    'Taylor Kim': 'user-taylor',
    'Jordan Lee': 'user-jordan',
  };
  const matchedUserId =
    knownPersonaIds[revealedName] ??
    (await personaSelect
      .locator('option', { hasText: revealedName })
      .first()
      .getAttribute('value'));
  expect(matchedUserId).toBeTruthy();

  await personaSelect.selectOption(matchedUserId!);
  await page.locator('#tab-inbox').click();
  await expect(qaPanel).toContainText('Do you prefer coffee or tea?');
  await expect(qaPanel).not.toContainText('Alex Rivera');

  await messageInput.fill('Pour-over coffee please!');
  await sendButton.click();
  await expect(qaPanel).toContainText('Pour-over coffee please!');

  // 5. Thank-you note + organizer reset draw
  await sectionNav.getByRole('link', { name: 'Overview' }).click();
  await page.getByRole('button', { name: 'So thoughtful' }).click();
  await page.locator('#thank-you-note-input').fill('Loved it!');
  await page.getByRole('button', { name: 'Send thank-you' }).click();
  await expect(page.getByRole('heading', { name: 'Thank-you sent' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'So thoughtful' })).toHaveCount(0);

  await personaSelect.selectOption('user-alex');
  await sectionNav.getByRole('link', { name: /Secret Match/ }).click();
  const receivedCard = page.getByRole('region', { name: 'Thank-you note from your match' });
  await expect(receivedCard).toContainText('So thoughtful');
  await expect(receivedCard).toContainText('Loved it!');

  await sectionNav.getByRole('link', { name: 'Overview' }).click();
  await page
    .getByRole('button', { name: 'Need to add a latecomer or reset the draw?' })
    .click();
  await page.getByRole('button', { name: 'Reset draw' }).click();
  await page.getByRole('button', { name: 'Yes, reset draw' }).click();
  await expect(exchangeHeader.getByText('Open', { exact: true })).toBeVisible();
});
