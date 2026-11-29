import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  isAndroidDevice,
  isIosDevice,
  urlBase64ToUint8Array,
} from '../src/lib/validation.ts';

describe('urlBase64ToUint8Array', () => {
  it('decodes unpadded URL-safe base64 VAPID keys into a Uint8Array', () => {
    const bytes = urlBase64ToUint8Array('SGVsbG8td29ybGQ_');
    assert.ok(bytes instanceof Uint8Array);
    assert.deepEqual(
      Array.from(bytes),
      Array.from(Buffer.from('Hello-world?')),
    );
  });
});

describe('isIosDevice', () => {
  it('detects iPhone, iPad, iPod, and touch-capable iPadOS desktop Safari UAs', () => {
    assert.equal(
      isIosDevice('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15', 5),
      true,
    );
    assert.equal(
      isIosDevice('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15', 5),
      true,
    );
    assert.equal(
      isIosDevice('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15', 0),
      false,
    );
    assert.equal(
      isIosDevice('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0', 0),
      false,
    );
  });
});

describe('isAndroidDevice', () => {
  it('detects Android user agents without matching iOS or desktop', () => {
    assert.equal(
      isAndroidDevice('Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile'),
      true,
    );
    assert.equal(
      isAndroidDevice('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15'),
      false,
    );
    assert.equal(
      isAndroidDevice('Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130.0.0.0'),
      false,
    );
  });
});
