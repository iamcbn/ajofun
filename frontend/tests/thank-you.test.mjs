import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  THANK_YOU_NOTE_MAX_LENGTH,
  THANK_YOU_REACTIONS,
  validateThankYouInput,
} from '../src/lib/validation.ts';

describe('validateThankYouInput', () => {
  it('accepts all preset positive reactions and trims optional note', () => {
    for (const { value } of THANK_YOU_REACTIONS) {
      const res = validateThankYouInput(value, '  Made my whole week!  ');
      assert.deepEqual(res, {
        reaction: value,
        note: 'Made my whole week!',
      });
    }
  });

  it('allows an empty note and exact max length note', () => {
    assert.deepEqual(validateThankYouInput('so_thoughtful', '   '), {
      reaction: 'so_thoughtful',
      note: '',
    });

    const maxNote = 'a'.repeat(THANK_YOU_NOTE_MAX_LENGTH);
    assert.deepEqual(validateThankYouInput('made_my_day', maxNote), {
      reaction: 'made_my_day',
      note: maxNote,
    });
  });

  it('rejects notes exceeding 200 characters', () => {
    const tooLong = 'a'.repeat(THANK_YOU_NOTE_MAX_LENGTH + 1);
    assert.throws(
      () => validateThankYouInput('nailed_it', tooLong),
      /200 characters or fewer/i,
    );
  });

  it('rejects invalid or missing reactions', () => {
    assert.throws(
      () => validateThankYouInput('bad_gift', 'hmm'),
      /Pick a positive reaction/i,
    );
    assert.throws(
      () => validateThankYouInput('', 'Thanks!'),
      /Pick a positive reaction/i,
    );
  });
});
