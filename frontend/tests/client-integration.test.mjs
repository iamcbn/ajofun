import assert from 'node:assert/strict';
import { afterEach, describe, it } from 'node:test';

globalThis.__TEST_ENV__ = {
  VITE_NEON_AUTH_URL: 'https://mock.neonauth.test/neondb/auth',
  VITE_NEON_DATA_API_URL: 'https://mock.data.test/rest/v1',
  VITE_API_URL: 'https://api.example.test',
};

const { ApiError, subscribeQaStream, withFreshTokenRetry } = await import('../src/lib/api.ts');
const { neonAuth, neonDataApi } = await import('../src/lib/neon.ts');
const {
  debugJoinExchangeByCode,
  debugSelect,
  debugSendEmailVerificationOtp,
  debugSignUpWithEmail,
  debugTriggerDraw,
  debugVerifyEmailWithOtp,
  resetLocalDebugStore,
  switchDebugUser,
} = await import('../src/lib/localDebugStore.ts');

const originalFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = originalFetch;
});

function makeFakeJwt(expOffsetSeconds = 3600, label = 'tok') {
  const header = Buffer.from(JSON.stringify({ alg: 'EdDSA', typ: 'JWT' })).toString('base64url');
  const payload = Buffer.from(
    JSON.stringify({
      sub: 'user-1',
      exp: Math.floor(Date.now() / 1000) + expOffsetSeconds,
      jti: label,
    }),
  ).toString('base64url');
  return `${header}.${payload}.signature_${label}`;
}

async function clearNeonJwtCache() {
  globalThis.fetch = async () => new Response(JSON.stringify({ success: true }), { status: 200 });
  await neonAuth.signOut();
}

describe('api.ts client helpers', () => {
  it('withFreshTokenRetry retries once on 401, throws on null refresh, and skips retry on 403', async () => {
    const refreshCalls = [];
    const tokensUsed = [];
    const result = await withFreshTokenRetry(
      async (forceRefresh = false) => {
        refreshCalls.push(forceRefresh);
        return forceRefresh ? 'fresh-tok' : 'stale-tok';
      },
      async (token) => {
        tokensUsed.push(token);
        if (token === 'stale-tok') {
          throw new ApiError('Expired', 401);
        }
        return { ok: true };
      },
    );
    assert.deepEqual(result, { ok: true });
    assert.deepEqual(refreshCalls, [false, true]);
    assert.deepEqual(tokensUsed, ['stale-tok', 'fresh-tok']);

    await assert.rejects(
      () =>
        withFreshTokenRetry(
          async (forceRefresh = false) => (forceRefresh ? null : 'stale-tok'),
          async () => {
            throw new ApiError('Expired', 401);
          },
        ),
      /session expired/i,
    );

    const forbiddenRefreshCalls = [];
    await assert.rejects(
      () =>
        withFreshTokenRetry(
          async (forceRefresh = false) => {
            forbiddenRefreshCalls.push(forceRefresh);
            return 'valid-tok';
          },
          async () => {
            throw new ApiError('Forbidden', 403);
          },
        ),
      (err) => err instanceof ApiError && err.status === 403,
    );
    assert.deepEqual(forbiddenRefreshCalls, [false]);
  });

  it('subscribeQaStream parses chunked SSE frames across splits and retries 401 with refreshed token', async () => {
    const encoder = new TextEncoder();
    const qaMsg = {
      id: 'msg-10',
      exchange_id: 'ex-1',
      assignment_id: 'asgn-1',
      sender_role: 'santa',
      body: 'Do you like matcha?',
      created_at: '2026-11-29T12:00:00.000Z',
    };

    const chunks = [
      'event: connected\ndata: ok\n\nevent: qa_mess',
      `age\ndata: ${JSON.stringify(qaMsg)}\n\nevent: qa_message\n`,
      'data: {broken-json\n\nevent: sync_required\ndata: {}\n\nevent: exchange_reset\ndata: {}\n\n',
    ];

    const seenAuthHeaders = [];
    globalThis.fetch = async (url, init = {}) => {
      assert.equal(String(url), 'https://api.example.test/api/exchanges/ex-1/qa-stream');
      const auth = new Headers(init.headers).get('authorization');
      seenAuthHeaders.push(auth);
      if (auth === 'Bearer expired-tok') {
        return new Response(JSON.stringify({ detail: 'Token expired' }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      const stream = new ReadableStream({
        start(controller) {
          for (const chunk of chunks) {
            controller.enqueue(encoder.encode(chunk));
          }
          controller.close();
        },
      });
      return new Response(stream, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      });
    };

    const tokenCalls = [];
    let connectedCount = 0;
    const messages = [];
    let syncRequiredCount = 0;
    let exchangeResetCount = 0;

    await subscribeQaStream(
      'ex-1',
      async (forceRefresh = false) => {
        tokenCalls.push(forceRefresh);
        return forceRefresh ? 'fresh-tok' : 'expired-tok';
      },
      {
        onConnected: () => {
          connectedCount += 1;
        },
        onMessage: (msg) => {
          messages.push(msg);
        },
        onSyncRequired: () => {
          syncRequiredCount += 1;
        },
        onExchangeReset: () => {
          exchangeResetCount += 1;
        },
      },
      new AbortController().signal,
    );

    assert.deepEqual(tokenCalls, [false, true]);
    assert.deepEqual(seenAuthHeaders, ['Bearer expired-tok', 'Bearer fresh-tok']);
    assert.equal(connectedCount, 1);
    assert.deepEqual(messages, [qaMsg]);
    assert.equal(syncRequiredCount, 2);
    assert.equal(exchangeResetCount, 1);
  });
});

describe('neon.ts auth & data API client', () => {
  it('neonDataApi.select sends PostgREST query params, Bearer JWT, and retries 401 after /api/auth/token refresh', async () => {
    await clearNeonJwtCache();

    const initialJwt = makeFakeJwt(3600, 'initial');
    const refreshedJwt = makeFakeJwt(3600, 'refreshed');
    let tokenCallCount = 0;
    const dataCalls = [];

    globalThis.fetch = async (url, init = {}) => {
      const target = String(url);
      if (target === '/api/auth/token') {
        tokenCallCount += 1;
        const tok = tokenCallCount === 1 ? initialJwt : refreshedJwt;
        return new Response(JSON.stringify({ token: tok }), {
          status: 200,
          headers: { 'Content-Type': 'application/json', 'set-auth-jwt': tok },
        });
      }

      if (target.startsWith('https://mock.data.test/rest/v1/participants')) {
        const authHeader = new Headers(init.headers).get('authorization');
        dataCalls.push({ url: target, authHeader });
        if (authHeader === `Bearer ${initialJwt}`) {
          return new Response(JSON.stringify({ message: 'JWT expired' }), {
            status: 401,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        return new Response(JSON.stringify([{ id: 'p-1', display_name: 'Alex Rivera' }]), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }

      throw new Error(`Unexpected fetch URL: ${target}`);
    };

    const rows = await neonDataApi.select('participants', {
      select: 'id,display_name',
      eq: { exchange_id: 'ex-1' },
      order: 'joined_at.asc',
      limit: 5,
    });

    assert.deepEqual(rows, [{ id: 'p-1', display_name: 'Alex Rivera' }]);
    assert.equal(tokenCallCount, 2);
    assert.equal(dataCalls.length, 2);
    assert.equal(dataCalls[0].authHeader, `Bearer ${initialJwt}`);
    assert.equal(dataCalls[1].authHeader, `Bearer ${refreshedJwt}`);

    const parsed = new URL(dataCalls[0].url);
    assert.equal(parsed.searchParams.get('select'), 'id,display_name');
    assert.equal(parsed.searchParams.get('exchange_id'), 'eq.ex-1');
    assert.equal(parsed.searchParams.get('order'), 'joined_at.asc');
    assert.equal(parsed.searchParams.get('limit'), '5');
  });

  it('neonAuth.signOut during an in-flight getJwt invalidates jwtGeneration so stale JWT is dropped and not cached', async () => {
    await clearNeonJwtCache();

    const staleJwt = makeFakeJwt(3600, 'stale_inflight');
    let resolveInFlightToken;
    let notifyTokenStarted;
    const tokenStarted = new Promise((resolve) => {
      notifyTokenStarted = resolve;
    });

    globalThis.fetch = async (url) => {
      const target = String(url);
      if (target === '/api/auth/token') {
        notifyTokenStarted?.();
        notifyTokenStarted = null;
        return new Promise((resolve) => {
          resolveInFlightToken = () =>
            resolve(
              new Response(JSON.stringify({ token: staleJwt }), {
                status: 200,
                headers: { 'Content-Type': 'application/json', 'set-auth-jwt': staleJwt },
              }),
            );
        });
      }
      if (target === '/api/auth/sign-out') {
        return new Response(JSON.stringify({ success: true }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (target === '/api/auth/get-session') {
        return new Response(JSON.stringify({ user: null }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      throw new Error(`Unexpected fetch URL: ${target}`);
    };

    const inflightJwtPromise = neonAuth.getJwt();
    await tokenStarted;
    await neonAuth.signOut();
    resolveInFlightToken();

    assert.equal(await inflightJwtPromise, null);

    // Ensure staleJwt was not cached by checking subsequent getJwt call without an active session
    globalThis.fetch = async (url) => {
      const target = String(url);
      if (target === '/api/auth/token' || target === '/api/auth/get-session') {
        return new Response(null, { status: 401 });
      }
      throw new Error(`Unexpected fetch URL: ${target}`);
    };
    assert.equal(await neonAuth.getJwt(), null);
  });
});

describe('localDebugStore.ts workflow', () => {
  it('rejects unverified user joining an exchange with 403', async () => {
    resetLocalDebugStore();
    switchDebugUser('user-casey');

    await assert.rejects(
      () =>
        debugJoinExchangeByCode('WINTER26', {
          display_name: 'Casey Morgan',
          alias: '',
          wishlist_items: [{ title: 'Tea infuser', url: null, notes: '' }],
          dislikes: '',
          delivery_notes: '',
        }),
      (err) => err?.status === 403,
    );
  });

  it('completes OTP verification, joins exchange, rejects 6th user with 409, and draws respecting exclusions', async () => {
    resetLocalDebugStore();
    switchDebugUser('user-casey');

    const { debugOtp } = await debugSendEmailVerificationOtp('casey@example.com');
    const verifiedUser = await debugVerifyEmailWithOtp('casey@example.com', debugOtp);
    assert.equal(verifiedUser.emailVerified, true);

    const joinRes = await debugJoinExchangeByCode('WINTER26', {
      display_name: 'Casey Morgan',
      alias: 'WinterOwl',
      wishlist_items: [{ title: 'Wool scarf', url: null, notes: 'Dark green' }],
      dislikes: 'No wool allergies',
      delivery_notes: 'Desk B',
    });
    assert.equal(joinRes.exchange_id, 'ex-open-winter');
    assert.equal(joinRes.already_joined, false);

    // 6th user signs up, verifies email, and hits the target_participants=5 capacity limit
    await debugSignUpWithEmail('Riley Chen', 'riley@example.com', 'password123');
    const rileyOtp = await debugSendEmailVerificationOtp('riley@example.com');
    await debugVerifyEmailWithOtp('riley@example.com', rileyOtp.debugOtp);

    await assert.rejects(
      () =>
        debugJoinExchangeByCode('WINTER26', {
          display_name: 'Riley Chen',
          alias: '',
          wishlist_items: [{ title: 'Mug warmer', url: null, notes: '' }],
          dislikes: '',
          delivery_notes: '',
        }),
      (err) => err?.status === 409,
    );

    switchDebugUser('user-alex');
    const drawRes = await debugTriggerDraw('ex-open-winter');
    assert.equal(drawRes.status, 'drawn');
    assert.equal(drawRes.participant_count, 5);

    const assignments = await debugSelect('assignments', {
      eq: { exchange_id: 'ex-open-winter' },
    });
    assert.equal(assignments.length, 1);
    assert.equal(assignments[0].giver_id, 'user-alex');
    assert.notEqual(assignments[0].recipient_id, 'user-jordan');
  });
});
