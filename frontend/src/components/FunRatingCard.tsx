import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  CheckIcon,
  DownloadIcon,
  LockIcon,
  RotateCcwIcon,
  SpinnerIcon,
  StarIcon,
} from './Icons';
import { fetchFunRatingSummary, withFreshTokenRetry } from '../lib/api';
import {
  FUN_RATING_BANTER_MAX_LENGTH,
  formatFunRatingsCsv,
} from '../lib/validation';
import type { FunRating, FunRatingSummary } from '../types/database';

function StarDisplay({ rating }: { rating: number }) {
  return (
    <span className="inline-flex items-center gap-0.5 text-amber-500" aria-label={`${rating} out of 5 stars`}>
      {[1, 2, 3, 4, 5].map((value) => (
        <StarIcon key={value} filled={value <= rating} className="h-4 w-4" />
      ))}
    </span>
  );
}

function wrapCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
): string[] {
  const trimmed = text.trim();
  if (!trimmed) return [];

  const lines: string[] = [];
  for (const paragraph of trimmed.split(/\r?\n/)) {
    const words = paragraph.trim().split(/\s+/).filter(Boolean);
    if (words.length === 0) {
      lines.push('');
      continue;
    }

    let current = '';
    for (const word of words) {
      const candidate = current ? `${current} ${word}` : word;
      if (ctx.measureText(candidate).width <= maxWidth) {
        current = candidate;
        continue;
      }
      if (current) {
        lines.push(current);
        current = '';
      }
      if (ctx.measureText(word).width <= maxWidth) {
        current = word;
      } else {
        for (const ch of Array.from(word)) {
          const next = current + ch;
          if (ctx.measureText(next).width <= maxWidth || current === '') {
            current = next;
          } else {
            lines.push(current);
            current = ch;
          }
        }
      }
    }
    if (current) lines.push(current);
  }
  return lines;
}

function truncateCanvasText(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
): string {
  if (ctx.measureText(text).width <= maxWidth) return text;
  const ellipsis = '…';
  let truncated = '';
  for (const ch of Array.from(text)) {
    const candidate = truncated + ch + ellipsis;
    if (ctx.measureText(candidate).width > maxWidth) break;
    truncated += ch;
  }
  return truncated ? `${truncated}${ellipsis}` : ellipsis;
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  ctx.beginPath();
  if (typeof ctx.roundRect === 'function') {
    ctx.roundRect(x, y, w, h, r);
  } else {
    ctx.rect(x, y, w, h);
  }
}

function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

function sanitizeFileSlug(title: string): string {
  return (
    title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'secret-santa'
  );
}

function renderSummaryPng(exchangeTitle: string, summary: FunRatingSummary): Promise<Blob | null> {
  const scale = 2;
  const width = 760;
  const padX = 40;
  const cardWidth = width - padX * 2;
  const textMaxWidth = cardWidth - 40;

  const measureCanvas = document.createElement('canvas');
  const mctx = measureCanvas.getContext('2d');
  if (!mctx) return Promise.resolve(null);
  mctx.font = '15px system-ui, -apple-system, sans-serif';

  const rowLayouts = summary.entries.map((entry) => {
    const lines = wrapCanvasText(mctx, `"${entry.banter}"`, textMaxWidth);
    const height = 54 + lines.length * 22 + 16;
    return { entry, lines, height };
  });

  const headerHeight = 112;
  const footerHeight = 36;
  const totalRowsHeight = rowLayouts.reduce((acc, item) => acc + item.height + 12, 0);
  const height = headerHeight + totalRowsHeight + footerHeight;

  const canvas = document.createElement('canvas');
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext('2d');
  if (!ctx) return Promise.resolve(null);

  ctx.scale(scale, scale);

  // Paper background & top accent
  ctx.fillStyle = '#FAF8F4';
  ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = '#1F4E3D';
  ctx.fillRect(0, 0, width, 6);

  // Header
  ctx.fillStyle = '#1C1917';
  ctx.font = 'bold 24px Georgia, serif';
  ctx.fillText(truncateCanvasText(ctx, exchangeTitle, cardWidth), padX, 46);

  ctx.fillStyle = '#57534E';
  ctx.font = '13px system-ui, -apple-system, sans-serif';
  ctx.fillText(
    `Fun Secret Santa Ranking · ${summary.yes_count} Yes / ${summary.no_count} No (anonymous pairs)`,
    padX,
    72,
  );

  ctx.strokeStyle = '#E5DFD3';
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(padX, 92);
  ctx.lineTo(width - padX, 92);
  ctx.stroke();

  let y = headerHeight;
  for (const { entry, lines, height: rowHeight } of rowLayouts) {
    ctx.fillStyle = '#FFFFFF';
    ctx.strokeStyle = '#E5DFD3';
    ctx.lineWidth = 1;
    drawRoundedRect(ctx, padX, y, cardWidth, rowHeight, 10);
    ctx.fill();
    ctx.stroke();

    // Rank & recipient name
    ctx.fillStyle = '#9B2C2C';
    ctx.font = 'bold 14px system-ui, -apple-system, sans-serif';
    ctx.fillText(`#${entry.rank}`, padX + 18, y + 28);

    ctx.fillStyle = '#1C1917';
    ctx.font = 'bold 16px system-ui, -apple-system, sans-serif';
    ctx.fillText(truncateCanvasText(ctx, entry.recipient_name, cardWidth - 150), padX + 54, y + 28);

    // Stars on right
    const starText = `${'★'.repeat(entry.stars)}${'☆'.repeat(5 - entry.stars)}`;
    ctx.fillStyle = '#D97706';
    ctx.font = '16px system-ui, -apple-system, sans-serif';
    const starW = ctx.measureText(starText).width;
    ctx.fillText(starText, width - padX - 18 - starW, y + 28);

    // Banter lines
    ctx.fillStyle = '#44403C';
    ctx.font = '15px system-ui, -apple-system, sans-serif';
    lines.forEach((line, idx) => {
      ctx.fillText(line, padX + 18, y + 56 + idx * 22);
    });

    y += rowHeight + 12;
  }

  return new Promise((resolve) => canvas.toBlob(resolve, 'image/png'));
}

interface FunRatingCardProps {
  myFunRating: FunRating | null;
  onSubmit: (stars: number | null, banter: string, voteCompile: boolean | null) => Promise<void>;
}

export function FunRatingCard({ myFunRating, onSubmit }: FunRatingCardProps) {
  const [stars, setStars] = useState<number | null>(null);
  const [banter, setBanter] = useState('');
  const [voteCompile, setVoteCompile] = useState<boolean | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (myFunRating) {
    return (
      <section
        aria-label="Submitted fun Secret Santa ranking"
        className="p-5 space-y-3 sm:p-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-pine/10 text-pine">
              <CheckIcon className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <h2 className="font-display text-lg font-semibold text-ink">
              Fun ranking submitted
            </h2>
          </div>
          <StarDisplay rating={myFunRating.stars} />
        </div>
        <p className="whitespace-pre-wrap break-words rounded-lg bg-surface-subtle/60 px-3.5 py-2.5 text-sm leading-relaxed text-ink">
          {myFunRating.banter}
        </p>
        <p className="text-xs text-ink-muted">
          Your vote:{' '}
          <strong className="font-medium text-ink">
            {myFunRating.vote_compile ? 'Yes' : 'No'}
          </strong>{' '}
          (majority decides whether the host compiles &amp; shares).
        </p>
      </section>
    );
  }

  const canSubmit =
    stars !== null && banter.trim().length > 0 && voteCompile !== null && !submitting;

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!canSubmit) return;
    setError(null);
    setSubmitting(true);
    try {
      await onSubmit(stars, banter, voteCompile);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not submit ranking. Try again.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <section
      aria-label="Secret Santa fun ranking"
      className="p-5 space-y-4 sm:p-6"
    >
      <div className="space-y-1">
        <h2 className="font-display text-lg font-semibold text-ink">
          Rate your Secret Santa
        </h2>
        <p className="max-w-prose text-sm leading-relaxed text-ink-muted">
          Give your gifter stars and a friendly roast. If most of the group votes yes, the host
          compiles everyone&apos;s ratings into one shared ranking. Suggested by Omo.
        </p>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        <div className="space-y-1.5">
          <span className="block text-sm font-medium text-ink">
            Your stars <span className="text-seal" aria-hidden="true">*</span>
          </span>
          <div
            role="group"
            aria-label="Rate your Secret Santa from 1 to 5 stars"
            aria-required="true"
            className="flex items-center gap-1"
          >
            {[1, 2, 3, 4, 5].map((value) => {
              const active = stars !== null && value <= stars;
              return (
                <button
                  key={value}
                  type="button"
                  aria-pressed={stars === value}
                  aria-label={`${value} ${value === 1 ? 'star' : 'stars'}`}
                  disabled={submitting}
                  onClick={() => {
                    setError(null);
                    setStars(value);
                  }}
                  className={`inline-flex h-10 w-10 items-center justify-center rounded-md transition-[color,transform] duration-200 ease-out active:scale-90 ${
                    active
                      ? 'text-amber-500'
                      : 'text-ink-muted/60 hover:scale-110 hover:text-amber-500'
                  }`}
                >
                  <StarIcon filled={active} className="h-5 w-5" />
                </button>
              );
            })}
            {stars !== null && (
              <span className="ml-2 text-xs font-medium text-ink-muted">{stars}/5</span>
            )}
          </div>
        </div>

        <div className="space-y-1.5">
          <label htmlFor="fun-rating-banter" className="block text-sm font-medium text-ink">
            Your roast <span className="text-seal" aria-hidden="true">*</span>
          </label>
          <textarea
            id="fun-rating-banter"
            rows={2}
            required
            maxLength={FUN_RATING_BANTER_MAX_LENGTH}
            disabled={submitting}
            value={banter}
            onChange={(e) => {
              setError(null);
              setBanter(e.target.value);
            }}
            placeholder="What did you get? Be kind, be funny."
            className="w-full rounded-lg border border-hairline bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:border-pine focus:outline-none focus:ring-1 focus:ring-pine"
          />
          <div className="flex justify-end">
            <span className="text-xs tabular-nums text-ink-muted">
              {banter.length}/{FUN_RATING_BANTER_MAX_LENGTH}
            </span>
          </div>
        </div>

        <div className="space-y-2 border-t border-hairline pt-3">
          <span className="block text-sm font-medium text-ink">
            Share the group ranking if most people vote yes?{' '}
            <span className="text-seal" aria-hidden="true">*</span>
          </span>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div
              role="group"
              aria-label="Majority compilation vote"
              aria-required="true"
              className="flex gap-2"
            >
              {[
                { label: 'Yes', value: true },
                { label: 'No', value: false },
              ].map((opt) => {
                const selected = voteCompile === opt.value;
                return (
                  <button
                    key={opt.label}
                    type="button"
                    aria-pressed={selected}
                    disabled={submitting}
                    onClick={() => {
                      setError(null);
                      setVoteCompile(opt.value);
                    }}
                    className={`rounded-full border px-4 py-1.5 text-sm font-medium transition-colors ${
                      selected
                        ? opt.value
                          ? 'border-pine bg-pine text-white'
                          : 'border-seal bg-seal text-white'
                        : 'border-hairline bg-surface-subtle/60 text-ink hover:bg-surface-subtle'
                    }`}
                  >
                    {opt.label}
                  </button>
                );
              })}
            </div>

            <button
              type="submit"
              disabled={!canSubmit}
              className="inline-flex h-10 items-center gap-1.5 rounded-md bg-pine px-4 text-sm font-medium text-white transition-colors hover:bg-pine-hover disabled:cursor-not-allowed disabled:bg-surface-subtle disabled:text-ink-muted"
            >
              {submitting && <SpinnerIcon className="h-3.5 w-3.5" aria-hidden="true" />}
              {submitting ? 'Submitting...' : 'Submit ranking'}
            </button>
          </div>
        </div>

        {error && (
          <p role="alert" className="text-xs font-medium text-seal">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}

interface HostFunRatingsCardProps {
  exchangeId: string;
  exchangeTitle: string;
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
  refreshTrigger?: string | null;
}

export function HostFunRatingsCard({
  exchangeId,
  exchangeTitle,
  getAccessToken,
  refreshTrigger,
}: HostFunRatingsCardProps) {
  const [summary, setSummary] = useState<FunRatingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportingPng, setExportingPng] = useState(false);

  const loadSummary = useCallback(async () => {
    setLoading(true);
    setError(null);
    setExportError(null);
    try {
      const data = await withFreshTokenRetry(getAccessToken, (token) =>
        fetchFunRatingSummary(exchangeId, token),
      );
      setSummary(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to load compiled fun ranking.');
    } finally {
      setLoading(false);
    }
  }, [exchangeId, getAccessToken]);

  useEffect(() => {
    void loadSummary();
  }, [loadSummary, refreshTrigger]);

  const slug = sanitizeFileSlug(exchangeTitle);

  const handleDownloadCsv = () => {
    if (!summary || !summary.unlocked) return;
    setExportError(null);
    const csv = formatFunRatingsCsv(summary.entries);
    downloadBlob(new Blob([csv], { type: 'text/csv;charset=utf-8' }), `${slug}-fun-ranking.csv`);
  };

  const handleDownloadPng = async () => {
    if (!summary || !summary.unlocked || exportingPng) return;
    setExportError(null);
    setExportingPng(true);
    try {
      const blob = await renderSummaryPng(exchangeTitle, summary);
      if (!blob) {
        throw new Error('Could not generate PNG image in this browser.');
      }
      downloadBlob(blob, `${slug}-fun-ranking.png`);
    } catch (err) {
      setExportError(
        err instanceof Error ? err.message : 'Unable to download PNG image. Try CSV instead.',
      );
    } finally {
      setExportingPng(false);
    }
  };

  return (
    <section
      aria-label="Host fun ranking summary"
      className="p-5 space-y-4 sm:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="space-y-0.5">
          <h2 className="font-display text-lg font-semibold text-ink">
            Ranking results
            <span className="ml-2 align-middle font-sans text-xs font-medium text-ink-muted">
              Host only
            </span>
          </h2>
          {summary && (
            <p className="text-xs text-ink-muted">
              {summary.submitted_count} of {summary.total_participants} voted &middot;{' '}
              <strong className="font-medium text-ink">{summary.yes_count} Yes</strong> &middot;{' '}
              <strong className="font-medium text-ink">{summary.no_count} No</strong>
            </p>
          )}
        </div>

        <button
          type="button"
          disabled={loading}
          onClick={() => void loadSummary()}
          className="inline-flex h-8 items-center gap-1.5 rounded-md border border-hairline bg-surface-subtle/60 px-2.5 text-xs font-medium text-ink transition-colors hover:bg-surface-subtle disabled:opacity-60"
        >
          <RotateCcwIcon className="h-3.5 w-3.5" aria-hidden="true" />
          Refresh
        </button>
      </div>

      {loading && !summary ? (
        <div className="flex items-center gap-2 text-xs text-ink-muted">
          <SpinnerIcon className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Checking votes...</span>
        </div>
      ) : error ? (
        <p role="alert" className="text-xs font-medium text-seal">
          {error}
        </p>
      ) : summary && summary.submitted_count === 0 ? (
        <p className="text-sm text-ink-muted">No ratings or votes submitted yet.</p>
      ) : summary && !summary.unlocked ? (
        <div className="flex items-start gap-2.5 rounded-lg border border-hairline bg-surface-subtle/60 px-3.5 py-3 text-xs text-ink-muted">
          <LockIcon className="mt-0.5 h-4 w-4 shrink-0 text-seal" aria-hidden="true" />
          <span>
            Majority voted No — the ranking is locked and cannot be viewed.
          </span>
        </div>
      ) : summary && summary.unlocked ? (
        <div className="space-y-4">
          <ul className="divide-y divide-hairline rounded-lg border border-hairline">
            {summary.entries.map((entry) => (
              <li key={`${entry.rank}-${entry.recipient_name}`} className="space-y-1.5 p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-seal/10 px-1.5 py-0.5 text-xs font-semibold text-seal">
                      #{entry.rank}
                    </span>
                    <span className="text-sm font-semibold text-ink">{entry.recipient_name}</span>
                  </div>
                  <StarDisplay rating={entry.stars} />
                </div>
                <p className="whitespace-pre-wrap break-words text-sm text-ink-muted">
                  &ldquo;{entry.banter}&rdquo;
                </p>
              </li>
            ))}
          </ul>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleDownloadCsv}
              className="inline-flex h-9 items-center gap-1.5 rounded-md border border-hairline bg-surface-subtle/60 px-3 text-xs font-medium text-ink transition-colors hover:bg-surface-subtle"
            >
              <DownloadIcon className="h-3.5 w-3.5" aria-hidden="true" />
              Download CSV
            </button>
            <button
              type="button"
              disabled={exportingPng}
              onClick={() => void handleDownloadPng()}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-pine px-3.5 text-xs font-medium text-white transition-colors hover:bg-pine-hover disabled:opacity-60"
            >
              <DownloadIcon className="h-3.5 w-3.5" aria-hidden="true" />
              {exportingPng ? 'Rendering...' : 'Download PNG'}
            </button>
          </div>
          {exportError && (
            <p role="alert" className="text-xs font-medium text-seal">
              {exportError}
            </p>
          )}
        </div>
      ) : null}
    </section>
  );
}
