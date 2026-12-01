import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import vm from 'node:vm';

import {
  buildExchangeIcsContent,
  buildGoogleCalendarUrl,
  formatCalendarFilename,
} from '../src/lib/calendar.ts';
import { buildInviteShareMessage } from '../src/lib/inviteShare.ts';
import {
  detectIdentityLeak,
  formatBudget,
  formatExchangeDate,
  formatParticipantName,
  getTomorrowLocalDateString,
  sanitizeRedirectPath,
  validateExternalUrl,
} from '../src/lib/validation.ts';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const FRONTEND_DIR = path.resolve(__dirname, '..');
const VECTORS_PATH = path.resolve(
  FRONTEND_DIR,
  '../backend/tests/fixtures/identity_guard_vectors.json',
);

function loadServiceWorker({ matchedClients = [], openWindowImpl, showNotificationImpl } = {}) {
  const listeners = new Map();
  const showCalls = [];
  const openCalls = [];

  const selfStub = {
    location: { origin: 'https://ajofun.pages.dev' },
    addEventListener(type, handler) {
      listeners.set(type, handler);
    },
    registration: {
      async showNotification(title, options) {
        showCalls.push({ title, options: structuredClone(options) });
        return showNotificationImpl?.(title, options);
      },
    },
    clients: {
      async matchAll() {
        return matchedClients;
      },
      async openWindow(url) {
        openCalls.push(url);
        return openWindowImpl?.(url);
      },
    },
  };

  const swCode = fs.readFileSync(path.join(FRONTEND_DIR, 'public/sw.js'), 'utf8');
  vm.runInNewContext(swCode, { self: selfStub, URL });

  return { listeners, showCalls, openCalls };
}

describe('validation utilities', () => {
  it('sanitizeRedirectPath rejects unsafe targets and preserves safe relative paths', () => {
    const unsafeInputs = [
      null,
      '',
      '//evil.com',
      '/\\evil.com',
      'https://evil.com',
      '/foo\nbar',
      '/foo\\bar',
    ];
    for (const input of unsafeInputs) {
      assert.equal(sanitizeRedirectPath(input), '/', `Expected '/' for ${JSON.stringify(input)}`);
    }
    assert.equal(
      sanitizeRedirectPath('/join/SNOW2026?from=email#card'),
      '/join/SNOW2026?from=email#card',
    );
  });

  it('validateExternalUrl normalizes http/https URLs, allows empty, and rejects unsafe schemes', () => {
    assert.equal(validateExternalUrl(''), null);
    assert.equal(validateExternalUrl('   '), null);
    assert.equal(validateExternalUrl('https://example.com/item'), 'https://example.com/item');
    assert.equal(validateExternalUrl('http://example.com'), 'http://example.com/');

    for (const badUrl of [
      'javascript:alert(1)',
      'data:text/html,hi',
      'file:///etc/passwd',
      'not-a-url',
    ]) {
      assert.throws(() => validateExternalUrl(badUrl), Error, `Expected throw for ${badUrl}`);
    }
  });

  it('detectIdentityLeak matches all shared identity guard vectors across all 3 groups', () => {
    const fixture = JSON.parse(fs.readFileSync(VECTORS_PATH, 'utf8'));
    assert.equal(fixture.groups.length, 3);

    let vectorCount = 0;
    for (const group of fixture.groups) {
      const sender = {
        displayName: group.sender.display_name,
        alias: group.sender.alias,
        accountName: group.sender.account_name,
        email: group.sender.email,
      };
      for (const message of group.messages) {
        vectorCount += 1;
        const result = detectIdentityLeak(message, sender);
        assert.equal(
          result.blocked,
          group.expect_blocked,
          `Vector mismatch in group ${group.name} for message ${JSON.stringify(message)}`,
        );
      }
    }
    assert.equal(vectorCount, 42);
  });

  it('formatBudget handles null/NaN, whole vs fractional currency, and non-ISO codes', () => {
    assert.equal(formatBudget(null, 'USD'), 'No fixed budget');
    assert.equal(formatBudget(undefined, 'USD'), 'No fixed budget');
    assert.equal(formatBudget(Number.NaN, 'USD'), 'No fixed budget');

    assert.equal(
      formatBudget(35, 'USD'),
      new Intl.NumberFormat(undefined, {
        style: 'currency',
        currency: 'USD',
        maximumFractionDigits: 0,
      }).format(35),
    );
    assert.equal(
      formatBudget(35.5, 'USD'),
      new Intl.NumberFormat(undefined, {
        style: 'currency',
        currency: 'USD',
        maximumFractionDigits: 2,
      }).format(35.5),
    );
    assert.equal(
      formatBudget(1500, 'COINS'),
      `COINS ${(1500).toLocaleString(undefined, { maximumFractionDigits: 0 })}`,
    );
  });

  it('formatParticipantName appends distinct alias and hides case-insensitive duplicates', () => {
    assert.equal(
      formatParticipantName('Alex Rivera', 'StudioElf'),
      'Alex Rivera (StudioElf)',
    );
    assert.equal(formatParticipantName('Alex Rivera', '  alex rivera  '), 'Alex Rivera');
    assert.equal(formatParticipantName('Alex Rivera', null), 'Alex Rivera');
  });

  it('formatExchangeDate and getTomorrowLocalDateString avoid timezone drift', () => {
    assert.equal(formatExchangeDate(null), 'Date TBD');
    assert.equal(formatExchangeDate('Winter 2026'), 'Winter 2026');

    const expectedLocal = new Date(2026, 11, 20).toLocaleDateString(undefined, {
      month: 'short',
      day: 'numeric',
      year: 'numeric',
    });
    const formatted = formatExchangeDate('2026-12-20');
    assert.equal(formatted, expectedLocal);
    assert.match(formatted, /2026/);
    assert.match(formatted, /\b20\b/);

    assert.equal(getTomorrowLocalDateString(new Date(2026, 11, 31)), '2027-01-01');
  });
});

describe('calendar and inviteShare utilities', () => {
  it('buildGoogleCalendarUrl formats all-day date ranges and rejects invalid dates', () => {
    const urlStr = buildGoogleCalendarUrl({
      id: 'ex-1',
      title: 'Studio Swap',
      exchangeDate: '2026-12-20',
      description: 'Bring wrapped gifts',
      budgetAmount: 50,
      currency: 'USD',
      exchangeUrl: 'https://ajofun.pages.dev/exchanges/ex-1',
    });
    assert.ok(urlStr);
    const parsed = new URL(urlStr);
    assert.equal(parsed.searchParams.get('action'), 'TEMPLATE');
    assert.equal(parsed.searchParams.get('dates'), '20261220/20261221');
    const details = parsed.searchParams.get('details') ?? '';
    assert.ok(details.includes('Bring wrapped gifts'));
    assert.ok(details.includes('https://ajofun.pages.dev/exchanges/ex-1'));

    assert.equal(
      buildGoogleCalendarUrl({
        id: 'ex-bad',
        title: 'Bad Date',
        exchangeDate: '2026-02-30',
        exchangeUrl: 'https://ajofun.pages.dev/exchanges/ex-bad',
      }),
      null,
    );
  });

  it('buildExchangeIcsContent generates valid escaped and UTF-8 folded RFC 5545 output', () => {
    const longDescription =
      'Àjọfún gift swap 🎁 with slashes \\ commas , semicolons ; and\nnew lines plus plenty of extra UTF-8 characters 🎉🎊 to force multi-line continuation folding cleanly across boundaries.';
    const ics = buildExchangeIcsContent(
      {
        id: 'ex-1',
        title: 'Winter\\Swap, Party; 2026',
        exchangeDate: '2026-12-20',
        description: longDescription,
        budgetAmount: 35,
        currency: 'USD',
        exchangeUrl: 'https://ajofun.pages.dev/exchanges/ex-1',
      },
      new Date('2026-11-29T12:00:00Z'),
    );
    assert.ok(ics);
    assert.ok(ics.includes('\r\n '), 'Expected RFC 5545 folded continuation line');

    const physicalLines = ics.split('\r\n');
    for (const line of physicalLines) {
      assert.ok(
        Buffer.byteLength(line, 'utf8') <= 75,
        `Folded ICS line exceeded 75 UTF-8 bytes: ${line}`,
      );
    }

    const unfolded = ics.replace(/\r\n /g, '');
    assert.ok(unfolded.includes('BEGIN:VCALENDAR'));
    assert.ok(unfolded.includes('DTSTART;VALUE=DATE:20261220'));
    assert.ok(unfolded.includes('DTEND;VALUE=DATE:20261221'));
    assert.ok(unfolded.includes('TRIGGER:-P1D'));
    assert.ok(unfolded.includes('SUMMARY:Winter\\\\Swap\\, Party\\; 2026'));
    assert.ok(
      unfolded.includes('slashes \\\\ commas \\, semicolons \\; and\\nnew lines'),
    );

    assert.equal(
      buildExchangeIcsContent({
        id: 'ex-bad',
        title: 'Bad Date',
        exchangeDate: '2026-02-30',
        exchangeUrl: 'https://ajofun.pages.dev/exchanges/ex-bad',
      }),
      null,
    );
  });

  it('formatCalendarFilename slugifies titles and falls back for empty or symbols-only input', () => {
    assert.equal(
      formatCalendarFilename('Studio Holiday Swap!! (2026)'),
      'studio-holiday-swap-2026.ics',
    );
    assert.equal(formatCalendarFilename(''), 'gift-exchange.ics');
    assert.equal(formatCalendarFilename('🎄✨🎁!!!'), 'gift-exchange.ics');
  });

  it('buildInviteShareMessage formats all exchange details, viral footer, and fallbacks', () => {
    const full = buildInviteShareMessage({
      title: 'Studio Swap',
      description: 'Handmade gifts welcome.',
      exchangeDate: '2026-12-20',
      budgetAmount: 50,
      currency: 'USD',
      inviteCode: 'WINTER26',
      inviteUrl: 'https://ajofun.pages.dev/join/WINTER26',
    });
    assert.ok(full.includes("🎁 You're invited to Studio Swap!"));
    assert.ok(full.includes('names are drawn blindly, so even the host stays surprised.'));
    assert.ok(full.includes('Handmade gifts welcome.'));
    assert.ok(full.includes(`Date: ${formatExchangeDate('2026-12-20')}`));
    assert.ok(full.includes(`Budget: ${formatBudget(50, 'USD')}`));
    assert.ok(full.includes('Join here: https://ajofun.pages.dev/join/WINTER26'));
    assert.ok(full.includes('Invite code: WINTER26'));
    assert.ok(
      full.includes('Powered by Àjọfún · Host a free private gift exchange at ajofun.pages.dev'),
    );

    const fallback = buildInviteShareMessage({
      title: '   ',
      inviteCode: 'ABC123',
      inviteUrl: 'https://ajofun.pages.dev/join/ABC123',
    });
    assert.ok(fallback.startsWith("🎁 You're invited to our gift exchange!"));

    const localInvite = buildInviteShareMessage({
      title: 'Local Test Swap',
      inviteCode: 'LOCAL1',
      inviteUrl: 'http://localhost:5174/join/LOCAL1',
    });
    assert.ok(localInvite.includes('Powered by Àjọfún · Free private gift exchanges'));
    assert.ok(!localInvite.includes('at localhost'));
  });
});

describe('service worker (public/sw.js)', () => {
  it('handles JSON push payloads, non-JSON fallbacks, and sanitizes unsafe URLs', async () => {
    const { listeners, showCalls } = loadServiceWorker();
    const pushHandler = listeners.get('push');
    assert.equal(typeof pushHandler, 'function');

    let pending;
    pushHandler({
      data: {
        json: () => ({
          title: '  Names Drawn!  ',
          body: 'See who you matched with.',
          url: '/exchanges/ex-1',
          tag: 'draw-ex-1',
        }),
        text: () => 'fallback',
      },
      waitUntil: (p) => {
        pending = p;
      },
    });
    await pending;

    assert.deepEqual(showCalls[0], {
      title: 'Names Drawn!',
      options: {
        body: 'See who you matched with.',
        icon: '/apple-touch-icon.png',
        badge: '/favicon-32x32.png',
        tag: 'draw-ex-1',
        data: { url: '/exchanges/ex-1' },
      },
    });

    pushHandler({
      data: {
        json: () => {
          throw new SyntaxError('Unexpected token');
        },
        text: () => 'Plain text notification',
      },
      waitUntil: (p) => {
        pending = p;
      },
    });
    await pending;

    assert.equal(showCalls[1].title, 'Àjọfún');
    assert.equal(showCalls[1].options.body, 'Plain text notification');
    assert.equal(showCalls[1].options.data.url, '/');

    for (const badUrl of ['//evil.com', 'https://evil.com/phish']) {
      pushHandler({
        data: {
          json: () => ({ title: 'Alert', body: 'Check', url: badUrl }),
          text: () => '',
        },
        waitUntil: (p) => {
          pending = p;
        },
      });
      await pending;
      assert.equal(showCalls.at(-1).options.data.url, '/');
    }
  });

  it('notificationclick closes notification, sanitizes URL, focuses existing client or opens window', async () => {
    let closed = false;
    const clientActions = [];
    const existingClient = {
      url: 'https://ajofun.pages.dev/',
      async navigate(url) {
        clientActions.push(['navigate', url]);
        return existingClient;
      },
      async focus() {
        clientActions.push(['focus']);
        return existingClient;
      },
    };

    const swWithClient = loadServiceWorker({ matchedClients: [existingClient] });
    const clickHandler1 = swWithClient.listeners.get('notificationclick');
    assert.equal(typeof clickHandler1, 'function');

    let pending;
    clickHandler1({
      notification: {
        close: () => {
          closed = true;
        },
        data: { url: '/exchanges/ex-1' },
      },
      waitUntil: (p) => {
        pending = p;
      },
    });
    await pending;

    assert.equal(closed, true);
    assert.deepEqual(clientActions, [
      ['navigate', 'https://ajofun.pages.dev/exchanges/ex-1'],
      ['focus'],
    ]);

    const swNoClient = loadServiceWorker({ matchedClients: [] });
    const clickHandler2 = swNoClient.listeners.get('notificationclick');
    let closed2 = false;
    clickHandler2({
      notification: {
        close: () => {
          closed2 = true;
        },
        data: { url: '//evil.com' },
      },
      waitUntil: (p) => {
        pending = p;
      },
    });
    await pending;

    assert.equal(closed2, true);
    assert.deepEqual(swNoClient.openCalls, ['https://ajofun.pages.dev/']);
  });
});
