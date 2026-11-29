import { useState, type FormEvent } from 'react';
import { CheckIcon, SpinnerIcon } from './Icons';
import {
  THANK_YOU_NOTE_MAX_LENGTH,
  THANK_YOU_REACTIONS,
} from '../lib/validation';
import type { ThankYouNote, ThankYouReaction } from '../types/database';

function getReactionLabel(reaction: ThankYouReaction): string {
  return THANK_YOU_REACTIONS.find((item) => item.value === reaction)?.label ?? reaction;
}

interface SendThankYouCardProps {
  displayName: string;
  sentThankYou: ThankYouNote | null;
  onSend: (reaction: ThankYouReaction, note: string) => Promise<void>;
}

export function SendThankYouCard({
  displayName,
  sentThankYou,
  onSend,
}: SendThankYouCardProps) {
  const [selectedReaction, setSelectedReaction] = useState<ThankYouReaction | null>(null);
  const [note, setNote] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (sentThankYou) {
    return (
      <section
        aria-label="Sent thank-you note"
        className="rounded-xl border border-hairline bg-surface p-5 space-y-2.5"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <span className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-pine/10 text-pine">
              <CheckIcon className="h-3.5 w-3.5" aria-hidden="true" />
            </span>
            <h2 className="font-display text-lg font-semibold text-ink">Thank-you sent</h2>
          </div>
          <span className="rounded-full bg-pine/10 px-2.5 py-0.5 text-xs font-medium text-pine">
            {getReactionLabel(sentThankYou.reaction)}
          </span>
        </div>
        <p className="text-xs text-ink-muted">
          Signed as <strong className="font-medium text-ink">{displayName}</strong>
        </p>
        {sentThankYou.note && (
          <p className="whitespace-pre-wrap break-words rounded-lg bg-surface-subtle/60 px-3.5 py-2.5 text-sm leading-relaxed text-ink">
            {sentThankYou.note}
          </p>
        )}
      </section>
    );
  }

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedReaction || sending) return;
    setError(null);
    setSending(true);
    try {
      await onSend(selectedReaction, note);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : 'Could not send thank-you right now. Try again.',
      );
    } finally {
      setSending(false);
    }
  };

  return (
    <section
      aria-label="Thank your Anonymous Gifter"
      className="rounded-xl border border-hairline bg-surface p-5 space-y-4"
    >
      <div className="space-y-1">
        <h2 className="font-display text-lg font-semibold text-ink">
          Thank your Anonymous Gifter
        </h2>
        <p className="text-xs text-ink-muted">
          Signed as <strong className="font-medium text-ink">{displayName}</strong> &middot;
          Optional one-time note
        </p>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
        <div
          role="group"
          aria-label="Choose a positive reaction"
          className="flex flex-wrap gap-2"
        >
          {THANK_YOU_REACTIONS.map((item) => {
            const active = selectedReaction === item.value;
            return (
              <button
                key={item.value}
                type="button"
                aria-pressed={active}
                disabled={sending}
                onClick={() => {
                  setError(null);
                  setSelectedReaction((prev) => (prev === item.value ? null : item.value));
                }}
                className={`rounded-full border px-3 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? 'border-pine bg-pine text-white'
                    : 'border-hairline bg-surface-subtle/60 text-ink hover:border-pine/40 hover:bg-surface-subtle'
                }`}
              >
                {item.label}
              </button>
            );
          })}
        </div>

        {selectedReaction && (
          <div className="space-y-3 pt-1">
            <div className="space-y-1.5">
              <label htmlFor="thank-you-note-input" className="sr-only">
                Optional thank-you note
              </label>
              <textarea
                id="thank-you-note-input"
                rows={2}
                maxLength={THANK_YOU_NOTE_MAX_LENGTH}
                disabled={sending}
                value={note}
                onChange={(e) => {
                  setError(null);
                  setNote(e.target.value);
                }}
                placeholder="What made you smile about it? (optional)"
                className="w-full rounded-lg border border-hairline bg-surface px-3 py-2 text-sm text-ink placeholder:text-ink-muted focus:border-pine focus:outline-none focus:ring-1 focus:ring-pine"
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs text-ink-muted">
                  {note.length}/{THANK_YOU_NOTE_MAX_LENGTH}
                </span>
                <button
                  type="submit"
                  disabled={sending}
                  className="inline-flex h-9 items-center gap-1.5 rounded-md bg-pine px-4 text-xs font-medium text-white transition-colors hover:bg-pine-hover disabled:opacity-60"
                >
                  {sending && <SpinnerIcon className="h-3.5 w-3.5" aria-hidden="true" />}
                  {sending ? 'Sending...' : 'Send thank-you'}
                </button>
              </div>
            </div>
          </div>
        )}

        {error && (
          <p role="alert" className="text-xs font-medium text-seal">
            {error}
          </p>
        )}
      </form>
    </section>
  );
}

interface ReceivedThankYouCardProps {
  thankYou: ThankYouNote | null;
  recipientName: string;
}

export function ReceivedThankYouCard({
  thankYou,
  recipientName,
}: ReceivedThankYouCardProps) {
  if (!thankYou) return null;

  return (
    <section
      aria-label="Thank-you note from your match"
      className="rounded-xl border border-pine/25 bg-pine/5 p-5 space-y-2.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-display text-lg font-semibold text-ink">
          Thank-you from {recipientName}
        </h2>
        <span className="rounded-full bg-pine/15 px-2.5 py-0.5 text-xs font-medium text-pine">
          {getReactionLabel(thankYou.reaction)}
        </span>
      </div>
      {thankYou.note && (
        <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
          {thankYou.note}
        </p>
      )}
    </section>
  );
}
