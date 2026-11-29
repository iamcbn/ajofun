import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation } from 'react-router-dom';
import { BellIcon, CloseIcon, SpinnerIcon } from './Icons';
import {
  disableWebPush,
  enableWebPush,
  getPushAvailability,
  type PushSupportState,
} from '../lib/push';

const PUSH_PROMPT_DISMISSED_KEY = 'ajofun-push-prompt-dismissed';

interface PushNotificationToggleProps {
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
}

function readPromptDismissed(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage?.getItem(PUSH_PROMPT_DISMISSED_KEY) === 'true';
  } catch {
    return false;
  }
}

export function PushNotificationToggle({
  getAccessToken,
}: PushNotificationToggleProps) {
  const location = useLocation();
  const [state, setState] = useState<PushSupportState>('loading');
  const [publicKey, setPublicKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [popoverText, setPopoverText] = useState<string | null>(null);
  const [promptDismissed, setPromptDismissed] = useState<boolean>(() =>
    readPromptDismissed(),
  );
  const [promptVisible, setPromptVisible] = useState(false);
  const [promptError, setPromptError] = useState<string | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  const dismissPrompt = useCallback(() => {
    setPromptVisible(false);
    setPromptDismissed(true);
    setPromptError(null);
    try {
      window.localStorage?.setItem(PUSH_PROMPT_DISMISSED_KEY, 'true');
    } catch {
      // Ignore storage errors
    }
  }, []);

  useEffect(() => {
    let active = true;
    void getPushAvailability().then((info) => {
      if (!active) return;
      setState(info.state);
      setPublicKey(info.publicKey);
    });
    return () => {
      active = false;
    };
  }, []);

  const isLegalRoute =
    location.pathname === '/privacy' || location.pathname === '/terms';

  useEffect(() => {
    if (state !== 'ready' || promptDismissed || isLegalRoute) {
      setPromptVisible(false);
      return;
    }
    const timer = window.setTimeout(() => {
      setPromptVisible(true);
    }, 600);
    return () => window.clearTimeout(timer);
  }, [isLegalRoute, promptDismissed, state]);

  useEffect(() => {
    if (!popoverText && !promptVisible) return;
    const handlePointerDown = (event: MouseEvent) => {
      if (
        popoverText &&
        containerRef.current &&
        !containerRef.current.contains(event.target as Node)
      ) {
        setPopoverText(null);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (popoverText) setPopoverText(null);
        if (promptVisible) dismissPrompt();
      }
    };
    document.addEventListener('mousedown', handlePointerDown);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handlePointerDown);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [dismissPrompt, popoverText, promptVisible]);

  if (state === 'loading' || state === 'unconfigured' || state === 'unsupported') {
    return null;
  }

  const isEnabled = state === 'enabled';
  const isGuidedState = state === 'ios_needs_install' || state === 'denied';

  const handleHeaderClick = async () => {
    if (busy) return;

    if (state === 'ios_needs_install') {
      setPopoverText((prev) =>
        prev
          ? null
          : 'Add Àjọfún to your Home Screen (Share → Add to Home Screen), then open it to turn on alerts.',
      );
      return;
    }

    if (state === 'denied') {
      setPopoverText((prev) =>
        prev ? null : 'Notifications are blocked in your browser settings.',
      );
      return;
    }

    dismissPrompt();
    setPopoverText(null);
    setBusy(true);
    try {
      const next = isEnabled
        ? await disableWebPush(getAccessToken)
        : await enableWebPush(getAccessToken, publicKey);
      setState(next);
      if (next === 'denied') {
        setPopoverText('Notifications are blocked in your browser settings.');
      }
    } catch (err) {
      setPopoverText(
        err instanceof Error
          ? err.message
          : 'Could not update notification settings right now.',
      );
    } finally {
      setBusy(false);
    }
  };

  const handlePopupEnable = async () => {
    if (busy) return;
    setPromptError(null);
    setBusy(true);
    try {
      const next = await enableWebPush(getAccessToken, publicKey);
      setState(next);
      dismissPrompt();
      if (next === 'denied') {
        setPopoverText('Notifications are blocked in your browser settings.');
      }
    } catch (err) {
      setPromptError(
        err instanceof Error
          ? err.message
          : 'Could not turn on notifications right now.',
      );
    } finally {
      setBusy(false);
    }
  };

  const showFloatingPrompt =
    promptVisible && state === 'ready' && !promptDismissed && typeof document !== 'undefined';

  return (
    <>
      <div ref={containerRef} className="relative">
        <button
          type="button"
          disabled={busy}
          aria-label={
            isEnabled
              ? 'Disable push notifications'
              : isGuidedState
                ? 'Push notification setup'
                : 'Enable push notifications'
          }
          aria-pressed={isGuidedState ? undefined : isEnabled}
          aria-expanded={isGuidedState ? Boolean(popoverText) : undefined}
          onClick={() => void handleHeaderClick()}
          className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-60 ${
            isEnabled
              ? 'border-pine/30 bg-pine/10 text-pine hover:bg-pine/15'
              : 'border-hairline bg-surface text-ink-muted hover:bg-surface-subtle hover:text-ink'
          }`}
        >
          {busy ? (
            <SpinnerIcon className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <BellIcon className="h-3.5 w-3.5" aria-hidden="true" />
          )}
          <span className="hidden sm:inline">
            {isEnabled ? 'Alerts on' : 'Alerts'}
          </span>
        </button>

        {popoverText && (
          <div
            role="status"
            className="absolute right-0 top-full z-40 mt-2 w-64 rounded-xl border border-hairline bg-surface p-3 text-xs leading-relaxed text-ink-muted shadow-sm"
          >
            {popoverText}
          </div>
        )}
      </div>

      {showFloatingPrompt &&
        createPortal(
          <div
            role="dialog"
            aria-label="Enable push notifications"
            className={`fixed left-4 right-4 z-40 sm:left-auto sm:w-80 ${
              __LOCAL_DEBUG__ ? 'bottom-24' : 'bottom-4'
            } animate-fade-in rounded-2xl border border-hairline bg-surface p-4 shadow-lg`}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="flex items-center gap-2">
                <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-pine/10 text-pine">
                  <BellIcon className="h-3.5 w-3.5" aria-hidden="true" />
                </span>
                <h2 className="text-sm font-semibold text-ink">
                  Turn on notifications?
                </h2>
              </div>
              <button
                type="button"
                disabled={busy}
                aria-label="Dismiss notification prompt"
                onClick={dismissPrompt}
                className="rounded p-1 text-ink-muted transition-colors hover:bg-surface-subtle hover:text-ink disabled:opacity-60"
              >
                <CloseIcon className="h-3.5 w-3.5" aria-hidden="true" />
              </button>
            </div>

            <p className="mt-2 text-xs leading-relaxed text-ink-muted">
              Know when exchange day arrives or you get a message.
            </p>

            {promptError && (
              <p role="alert" className="mt-2 text-xs font-medium text-seal">
                {promptError}
              </p>
            )}

            <div className="mt-3.5 flex items-center gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handlePopupEnable()}
                className="inline-flex h-8 items-center gap-1.5 rounded-full bg-pine px-4 text-xs font-medium text-white transition-colors hover:bg-pine-hover disabled:opacity-60"
              >
                {busy && <SpinnerIcon className="h-3 w-3" aria-hidden="true" />}
                {busy ? 'Enabling...' : 'Turn on'}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={dismissPrompt}
                className="inline-flex h-8 items-center rounded-full border border-hairline bg-surface-subtle/60 px-3.5 text-xs font-medium text-ink-muted transition-colors hover:bg-surface-subtle hover:text-ink disabled:opacity-60"
              >
                Not now
              </button>
            </div>
          </div>,
          document.body,
        )}
    </>
  );
}
