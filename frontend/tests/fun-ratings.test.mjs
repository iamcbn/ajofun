import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  FUN_RATING_BANTER_MAX_LENGTH,
  formatFunRatingsCsv,
  validateFunRatingInput,
} from '../src/lib/validation.ts';

describe('validateFunRatingInput', () => {
  it('accepts valid 1-5 stars, trimmed banter, and Yes/No vote', () => {
    assert.deepEqual(validateFunRatingInput(5, '  Hilarious socks!  ', true), {
      stars: 5,
      banter: 'Hilarious socks!',
      vote_compile: true,
    });
    assert.deepEqual(validateFunRatingInput(1, 'Needs wrapping paper', false), {
      stars: 1,
      banter: 'Needs wrapping paper',
      vote_compile: false,
    });
  });

  it('requires stars 1-5, non-empty banter <= 200 chars, and boolean vote', () => {
    assert.throws(() => validateFunRatingInput(null, 'Good', true), /1 to 5/i);
    assert.throws(() => validateFunRatingInput(0, 'Good', true), /1 to 5/i);
    assert.throws(() => validateFunRatingInput(6, 'Good', true), /1 to 5/i);
    assert.throws(() => validateFunRatingInput(4, '   ', true), /banter/i);
    assert.throws(
      () => validateFunRatingInput(4, 'x'.repeat(FUN_RATING_BANTER_MAX_LENGTH + 1), true),
      /200 characters or fewer/i,
    );
    assert.throws(() => validateFunRatingInput(4, 'Nice', null), /Vote Yes or No/i);
  });
});

describe('formatFunRatingsCsv', () => {
  it('formats CSV with RFC 4180 quoting and neutralizes formula prefixes', () => {
    const csv = formatFunRatingsCsv([
      {
        rank: 1,
        recipient_name: 'Ada',
        stars: 5,
        banter: 'He said "nailed it", best gift!',
        created_at: '2026-12-18T00:00:00Z',
      },
      {
        rank: 2,
        recipient_name: '=CMD()',
        stars: 2,
        banter: '+1 for effort',
        created_at: '2026-12-18T00:01:00Z',
      },
    ]);

    assert.equal(
      csv,
      [
        'Rank,Recipient,Stars,Banter',
        '"1","Ada","5","He said ""nailed it"", best gift!"',
        '"2","\'=CMD()","2","\'+1 for effort"',
      ].join('\r\n'),
    );
  });
});
