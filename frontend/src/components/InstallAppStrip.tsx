import { useEffect, useState } from 'react';
import { CloseIcon } from './Icons';
import { getInstallPlatform } from '../lib/push';

const DISMISSED_KEY = 'ajofun-install-strip-dismissed';

interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: 'accepted' | 'dismissed' }>;
}

export function InstallAppStrip() {
  const [platform, setPlatform] = useState<'ios' | 'android' | null>(() =>
    getInstallPlatform(),
  );
  const [deferredPrompt, setDeferredPrompt] =
    useState<BeforeInstallPromptEvent | null>(null);
  const [dismissed, setDismissed] = useState<boolean>(() => {
    if (typeof window === 'undefined') return false;
    try {
      return window.localStorage?.getItem(DISMISSED_KEY) === 'true';
    } catch {
      return false;
    }
  });

  useEffect(() => {
    if (!platform || dismissed) return;

    const handleBeforeInstall = (event: Event) => {
      event.preventDefault();
      setDeferredPrompt(event as BeforeInstallPromptEvent);
    };

    const handleInstalled = () => {
      setDeferredPrompt(null);
      setPlatform(null);
    };

    window.addEventListener('beforeinstallprompt', handleBeforeInstall);
    window.addEventListener('appinstalled', handleInstalled);
    return () => {
      window.removeEventListener('beforeinstallprompt', handleBeforeInstall);
      window.removeEventListener('appinstalled', handleInstalled);
    };
  }, [dismissed, platform]);

  if (dismissed || !platform) {
    return null;
  }

  const handleDismiss = () => {
    setDismissed(true);
    try {
      window.localStorage?.setItem(DISMISSED_KEY, 'true');
    } catch {
      // Ignore storage failures
    }
  };

  const handleInstall = async () => {
    if (!deferredPrompt) return;
    await deferredPrompt.prompt();
    const choice = await deferredPrompt.userChoice;
    setDeferredPrompt(null);
    if (choice.outcome === 'accepted') {
      setPlatform(null);
    }
  };

  return (
    <div className="border-b border-hairline bg-surface-subtle/70 px-4 py-2 text-xs text-ink-muted">
      <div className="mx-auto flex max-w-5xl items-center justify-between gap-3 sm:px-2">
        {platform === 'android' && deferredPrompt ? (
          <div className="flex flex-wrap items-center gap-2.5">
            <span>Add Àjọfún to your home screen</span>
            <button
              type="button"
              onClick={() => void handleInstall()}
              className="rounded-full border border-pine/30 bg-pine/10 px-2.5 py-0.5 text-[11px] font-medium text-pine hover:bg-pine/15"
            >
              Install
            </button>
          </div>
        ) : platform === 'android' ? (
          <span>
            Add Àjọfún to your home screen: <strong className="font-medium text-ink">Menu (&#8942;) &rarr; Add to Home screen</strong>
          </span>
        ) : (
          <span>
            Add Àjọfún to your home screen: <strong className="font-medium text-ink">Share &rarr; Add to Home Screen</strong>
          </span>
        )}

        <button
          type="button"
          aria-label="Dismiss home screen prompt"
          onClick={handleDismiss}
          className="shrink-0 rounded p-1 text-ink-muted transition-colors hover:bg-surface hover:text-ink"
        >
          <CloseIcon className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
