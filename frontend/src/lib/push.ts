import {
  fetchVapidPublicKey,
  subscribePush,
  unsubscribePush,
  withFreshTokenRetry,
} from './api';
import { isAndroidDevice, isIosDevice, urlBase64ToUint8Array } from './validation';

export { isAndroidDevice, isIosDevice, urlBase64ToUint8Array };

const DEBUG_PUSH_STORAGE_KEY = 'ajofun-debug-push-enabled';

export type PushSupportState =
  | 'loading'
  | 'enabled'
  | 'ready'
  | 'ios_needs_install'
  | 'denied'
  | 'unsupported'
  | 'unconfigured';

export function isStandaloneDisplayMode(): boolean {
  if (typeof window === 'undefined') return false;
  const nav = window.navigator as Navigator & { standalone?: boolean };
  return (
    nav.standalone === true ||
    window.matchMedia?.('(display-mode: standalone)').matches === true
  );
}

export function getInstallPlatform(): 'ios' | 'android' | null {
  if (typeof window === 'undefined' || isStandaloneDisplayMode()) {
    return null;
  }
  const ua = window.navigator.userAgent;
  if (isIosDevice(ua, window.navigator.maxTouchPoints ?? 0)) {
    return 'ios';
  }
  if (isAndroidDevice(ua)) {
    return 'android';
  }
  return null;
}

function isLocalDebug(): boolean {
  return typeof __LOCAL_DEBUG__ !== 'undefined' && __LOCAL_DEBUG__;
}

function arrayBufferToBase64Url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

async function getPushRegistration(): Promise<ServiceWorkerRegistration | null> {
  if (typeof navigator === 'undefined' || !('serviceWorker' in navigator)) {
    return null;
  }
  const existing = await navigator.serviceWorker.getRegistration('/sw.js');
  if (existing) {
    return existing;
  }
  return navigator.serviceWorker.register('/sw.js');
}

export async function getPushAvailability(): Promise<{
  state: PushSupportState;
  publicKey: string | null;
}> {
  if (typeof window === 'undefined') {
    return { state: 'unsupported', publicKey: null };
  }

  const ios = isIosDevice(window.navigator.userAgent, window.navigator.maxTouchPoints ?? 0);
  if (ios && !isStandaloneDisplayMode()) {
    return { state: 'ios_needs_install', publicKey: null };
  }

  if (isLocalDebug()) {
    const enabled = window.localStorage?.getItem(DEBUG_PUSH_STORAGE_KEY) === 'true';
    return { state: enabled ? 'enabled' : 'ready', publicKey: 'debug-local-vapid-key' };
  }

  if (
    !('serviceWorker' in navigator) ||
    !('PushManager' in window) ||
    !('Notification' in window)
  ) {
    return { state: 'unsupported', publicKey: null };
  }

  if (Notification.permission === 'denied') {
    return { state: 'denied', publicKey: null };
  }

  const keyInfo = await fetchVapidPublicKey().catch(() => ({
    enabled: false,
    public_key: null,
  }));
  if (!keyInfo.enabled || !keyInfo.public_key) {
    return { state: 'unconfigured', publicKey: null };
  }

  const existingReg = await navigator.serviceWorker.getRegistration('/sw.js');
  const existingSub = existingReg ? await existingReg.pushManager.getSubscription() : null;
  return {
    state: existingSub ? 'enabled' : 'ready',
    publicKey: keyInfo.public_key,
  };
}

export async function enableWebPush(
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>,
  knownPublicKey?: string | null,
): Promise<PushSupportState> {
  if (isLocalDebug()) {
    window.localStorage?.setItem(DEBUG_PUSH_STORAGE_KEY, 'true');
    return 'enabled';
  }

  const permission = await Notification.requestPermission();
  if (permission === 'denied') {
    return 'denied';
  }
  if (permission !== 'granted') {
    return 'ready';
  }

  let publicKey = knownPublicKey ?? null;
  if (!publicKey) {
    const keyInfo = await fetchVapidPublicKey();
    if (!keyInfo.enabled || !keyInfo.public_key) {
      throw new Error('Push notifications are not configured on the server.');
    }
    publicKey = keyInfo.public_key;
  }

  const registration = await getPushRegistration();
  if (!registration) {
    throw new Error('Service workers are not supported in this browser.');
  }

  let subscription = await registration.pushManager.getSubscription();
  if (!subscription) {
    subscription = await registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: urlBase64ToUint8Array(publicKey),
    });
  }

  const jsonSub = subscription.toJSON();
  const p256dh =
    jsonSub.keys?.p256dh ??
    (subscription.getKey('p256dh')
      ? arrayBufferToBase64Url(subscription.getKey('p256dh')!)
      : '');
  const auth =
    jsonSub.keys?.auth ??
    (subscription.getKey('auth')
      ? arrayBufferToBase64Url(subscription.getKey('auth')!)
      : '');

  if (!subscription.endpoint || !p256dh || !auth) {
    throw new Error('Browser push subscription keys were incomplete.');
  }

  await withFreshTokenRetry(getAccessToken, (token) =>
    subscribePush(
      {
        endpoint: subscription.endpoint,
        keys: { p256dh, auth },
      },
      token,
    ),
  );

  return 'enabled';
}

export async function disableWebPush(
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>,
): Promise<PushSupportState> {
  if (isLocalDebug()) {
    window.localStorage?.removeItem(DEBUG_PUSH_STORAGE_KEY);
    return 'ready';
  }

  const registration = await navigator.serviceWorker.getRegistration('/sw.js');
  const subscription = registration ? await registration.pushManager.getSubscription() : null;
  if (subscription) {
    await withFreshTokenRetry(getAccessToken, (token) =>
      unsubscribePush(subscription.endpoint, token),
    ).catch(() => undefined);
    await subscription.unsubscribe();
  }
  return 'ready';
}
