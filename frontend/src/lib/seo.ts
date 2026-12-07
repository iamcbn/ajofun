export const SITE_ORIGIN = 'https://ajofun.pages.dev';

export interface RouteMeta {
  title: string;
  description: string;
  canonical: string;
  robots: 'index, follow' | 'noindex, nofollow';
  jsonLd?: Record<string, unknown>;
}

export interface PublicSeoRoute {
  path: '/' | '/privacy' | '/terms';
  outFile: 'index.html' | 'privacy.html' | 'terms.html';
  meta: RouteMeta;
}

const DEFAULT_DESCRIPTION =
  'Create a private exchange for your team, friends, or family, share one invite link, and draw names automatically, so even the host stays in the dark.';

const HOME_JSON_LD: Record<string, unknown> = {
  '@context': 'https://schema.org',
  '@type': 'WebApplication',
  name: 'Àjọfún',
  alternateName: 'Àjọfún Anonymous Gifter',
  url: `${SITE_ORIGIN}/`,
  applicationCategory: 'LifestyleApplication',
  operatingSystem: 'Any',
  isAccessibleForFree: true,
  license: 'https://opensource.org/licenses/MIT',
  description:
    'Free, open-source private gift exchange organizer with blind name drawing so even the host stays surprised, exclusion rules, wishlists, and anonymous Q&A.',
  offers: { '@type': 'Offer', price: '0', priceCurrency: 'USD' },
};

export const PUBLIC_SEO_ROUTES: readonly PublicSeoRoute[] = [
  {
    path: '/',
    outFile: 'index.html',
    meta: {
      title: 'Àjọfún · Anonymous Gifter',
      description: DEFAULT_DESCRIPTION,
      canonical: `${SITE_ORIGIN}/`,
      robots: 'index, follow',
      jsonLd: HOME_JSON_LD,
    },
  },
  {
    path: '/privacy',
    outFile: 'privacy.html',
    meta: {
      title: 'Privacy Policy · Àjọfún',
      description:
        'How Àjọfún protects participant privacy, wishlists, and blind gift exchange pairings with database Row-Level Security.',
      canonical: `${SITE_ORIGIN}/privacy`,
      robots: 'index, follow',
    },
  },
  {
    path: '/terms',
    outFile: 'terms.html',
    meta: {
      title: 'Terms of Use · Àjọfún',
      description:
        'Terms of Use for Àjọfún, an open-source private gift exchange and blind name-drawing organizer.',
      canonical: `${SITE_ORIGIN}/terms`,
      robots: 'index, follow',
    },
  },
];

const PUBLIC_ROUTE_BY_PATH = new Map<string, RouteMeta>(
  PUBLIC_SEO_ROUTES.map((route) => [route.path, route.meta]),
);

function normalizePathname(pathname: string): string {
  if (!pathname || pathname === '/') return '/';
  return pathname.replace(/\/+$/, '') || '/';
}

export function getRouteMeta(pathname: string): RouteMeta {
  const normalized = normalizePathname(pathname);
  const publicMeta = PUBLIC_ROUTE_BY_PATH.get(normalized);
  if (publicMeta) return publicMeta;

  if (normalized === '/auth') {
    return {
      title: 'Sign In · Àjọfún',
      description: DEFAULT_DESCRIPTION,
      canonical: `${SITE_ORIGIN}/auth`,
      robots: 'noindex, nofollow',
    };
  }
  if (normalized === '/reset-password' || normalized === '/auth/reset-password') {
    return {
      title: 'Reset Password · Àjọfún',
      description: DEFAULT_DESCRIPTION,
      canonical: `${SITE_ORIGIN}/reset-password`,
      robots: 'noindex, nofollow',
    };
  }
  if (normalized === '/join' || normalized.startsWith('/join/')) {
    return {
      title: 'Join Gift Exchange · Àjọfún',
      description: DEFAULT_DESCRIPTION,
      canonical: `${SITE_ORIGIN}/join`,
      robots: 'noindex, nofollow',
    };
  }
  if (normalized === '/exchanges' || normalized.startsWith('/exchanges/')) {
    return {
      title: 'Gift Exchange · Àjọfún',
      description: DEFAULT_DESCRIPTION,
      canonical: `${SITE_ORIGIN}/exchanges`,
      robots: 'noindex, nofollow',
    };
  }

  return {
    title: 'Page Not Found · Àjọfún',
    description: DEFAULT_DESCRIPTION,
    canonical: `${SITE_ORIGIN}/404`,
    robots: 'noindex, nofollow',
  };
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function buildSitemapXml(lastmod: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(lastmod)) {
    throw new Error(`Invalid sitemap lastmod date: ${lastmod}`);
  }
  const entries = PUBLIC_SEO_ROUTES.map(
    (route) =>
      `  <url>\n    <loc>${escapeHtml(route.meta.canonical)}</loc>\n    <lastmod>${lastmod}</lastmod>\n  </url>`,
  ).join('\n');
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${entries}\n</urlset>\n`;
}

function replaceRequired(
  html: string,
  pattern: RegExp,
  replacement: () => string,
  label: string,
): string {
  if (!pattern.test(html)) {
    throw new Error(`Template missing expected ${label}`);
  }
  return html.replace(pattern, replacement);
}

export function injectRouteHtml(templateHtml: string, meta: RouteMeta, appHtml: string): string {
  const title = escapeHtml(meta.title);
  const description = escapeHtml(meta.description);
  const canonical = escapeHtml(meta.canonical);
  const robots = escapeHtml(meta.robots);

  let html = templateHtml;
  html = replaceRequired(html, /<title>[^<]*<\/title>/, () => `<title>${title}</title>`, '<title>');
  html = replaceRequired(
    html,
    /<meta\s+name="description"\s+content="[^"]*"\s*\/>/,
    () =>
      `<meta name="description" content="${description}" />\n    <meta name="robots" content="${robots}" />`,
    'meta description',
  );
  html = replaceRequired(
    html,
    /<link\s+rel="canonical"\s+href="[^"]*"\s*\/>/,
    () => `<link rel="canonical" href="${canonical}" />`,
    'canonical link',
  );
  html = replaceRequired(
    html,
    /<meta\s+property="og:url"\s+content="[^"]*"\s*\/>/,
    () => `<meta property="og:url" content="${canonical}" />`,
    'og:url',
  );
  html = replaceRequired(
    html,
    /<meta\s+property="og:title"\s+content="[^"]*"\s*\/>/,
    () => `<meta property="og:title" content="${title}" />`,
    'og:title',
  );
  html = replaceRequired(
    html,
    /<meta\s+property="og:description"\s+content="[^"]*"\s*\/>/,
    () => `<meta property="og:description" content="${description}" />`,
    'og:description',
  );
  html = replaceRequired(
    html,
    /<meta\s+name="twitter:title"\s+content="[^"]*"\s*\/>/,
    () => `<meta name="twitter:title" content="${title}" />`,
    'twitter:title',
  );
  html = replaceRequired(
    html,
    /<meta\s+name="twitter:description"\s+content="[^"]*"\s*\/>/,
    () => `<meta name="twitter:description" content="${description}" />`,
    'twitter:description',
  );

  if (meta.jsonLd) {
    const jsonLd = JSON.stringify(meta.jsonLd).replace(/</g, '\\u003c');
    html = replaceRequired(
      html,
      /<\/head>/,
      () => `    <script type="application/ld+json">${jsonLd}</script>\n  </head>`,
      '</head>',
    );
  }

  html = replaceRequired(
    html,
    /<div id="root"><\/div>/,
    () => `<div id="root">${appHtml}</div>`,
    '#root container',
  );

  return html;
}
