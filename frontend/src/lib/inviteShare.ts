import { formatBudget, formatExchangeDate } from './validation';

export interface InviteShareDetails {
  title: string;
  description?: string;
  exchangeDate?: string | null;
  budgetAmount?: number | null;
  currency?: string;
  inviteCode: string;
  inviteUrl: string;
}

const LOCAL_HOSTNAMES = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

function extractPublicHost(inviteUrl: string): string | null {
  try {
    const parsed = new URL(inviteUrl);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return null;
    }
    const hostname = parsed.hostname.toLowerCase();
    if (LOCAL_HOSTNAMES.has(hostname) || hostname.endsWith('.local')) {
      return null;
    }
    return parsed.host.replace(/^www\./i, '');
  } catch {
    return null;
  }
}

/**
 * Composes a clean, WhatsApp-ready invitation message containing exchange details,
 * direct invite URL, invite code, and a subtle "Powered by Àjọfún" footer.
 */
export function buildInviteShareMessage(details: InviteShareDetails): string {
  const cleanTitle = details.title.trim() || 'our gift exchange';
  const opening = [
    `🎁 You're invited to ${cleanTitle}!`,
    'Join & drop your wishlist — names are drawn blindly, so even the host stays surprised.',
  ].join('\n');

  const blocks: string[] = [opening];

  const cleanNote = details.description?.trim();
  if (cleanNote) {
    blocks.push(cleanNote);
  }

  const metaLines: string[] = [];
  if (details.exchangeDate) {
    metaLines.push(`Date: ${formatExchangeDate(details.exchangeDate)}`);
  }
  if (
    details.budgetAmount !== null &&
    details.budgetAmount !== undefined &&
    !Number.isNaN(details.budgetAmount)
  ) {
    metaLines.push(`Budget: ${formatBudget(details.budgetAmount, details.currency || 'NGN')}`);
  }
  if (metaLines.length > 0) {
    blocks.push(metaLines.join('\n'));
  }

  blocks.push(`Join here: ${details.inviteUrl}\nInvite code: ${details.inviteCode}`);

  const publicHost = extractPublicHost(details.inviteUrl);
  const footer = publicHost
    ? `Powered by Àjọfún · Host a free private gift exchange at ${publicHost}`
    : 'Powered by Àjọfún · Free private gift exchanges';
  blocks.push(footer);

  return blocks.join('\n\n');
}
