import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';

import {
  buildSitemapXml,
  getRouteMeta,
  injectRouteHtml,
  PUBLIC_SEO_ROUTES,
} from '../src/lib/seo.ts';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');

function parseRobotsGroups(content) {
  const groups = [];
  let current = null;
  let seenRule = false;

  for (const rawLine of content.split(/\r?\n/)) {
    const line = rawLine.replace(/#.*$/, '').trim();
    if (!line) {
      current = null;
      seenRule = false;
      continue;
    }
    const colon = line.indexOf(':');
    if (colon === -1) continue;
    const field = line.slice(0, colon).trim().toLowerCase();
    const value = line.slice(colon + 1).trim();

    if (field === 'user-agent') {
      if (!current || seenRule) {
        current = { agents: [], rules: [] };
        groups.push(current);
        seenRule = false;
      }
      current.agents.push(value.toLowerCase());
    } else if ((field === 'allow' || field === 'disallow') && current) {
      seenRule = true;
      current.rules.push({ allow: field === 'allow', prefix: value });
    }
  }
  return groups;
}

function isAllowed(groups, agent, urlPath) {
  const target = agent.toLowerCase();
  const group =
    groups.find((g) => g.agents.includes(target)) ?? groups.find((g) => g.agents.includes('*'));
  if (!group) return true;

  let winner = null;
  for (const rule of group.rules) {
    if (!rule.prefix || !urlPath.startsWith(rule.prefix)) continue;
    if (
      !winner ||
      rule.prefix.length > winner.prefix.length ||
      (rule.prefix.length === winner.prefix.length && rule.allow)
    ) {
      winner = rule;
    }
  }
  return winner ? winner.allow : true;
}

describe('SEO helpers', () => {
  it('returns distinct indexable metadata for public routes and noindex for private routes', () => {
    const home = getRouteMeta('/');
    const privacy = getRouteMeta('/privacy/');
    const terms = getRouteMeta('/terms');

    assert.equal(home.robots, 'index, follow');
    assert.equal(home.canonical, 'https://ajofun.pages.dev/');
    assert.ok(home.jsonLd);

    assert.equal(privacy.robots, 'index, follow');
    assert.equal(privacy.canonical, 'https://ajofun.pages.dev/privacy');
    assert.notEqual(privacy.title, home.title);

    assert.equal(terms.robots, 'index, follow');
    assert.equal(terms.canonical, 'https://ajofun.pages.dev/terms');
    assert.notEqual(terms.title, home.title);

    for (const privatePath of ['/auth', '/reset-password', '/auth/reset-password', '/exchanges/123']) {
      assert.equal(getRouteMeta(privatePath).robots, 'noindex, nofollow');
    }

    const joinMeta = getRouteMeta('/join/WINTER26');
    assert.equal(joinMeta.robots, 'noindex, nofollow');
    assert.equal(joinMeta.canonical, 'https://ajofun.pages.dev/join');
    assert.equal(joinMeta.canonical.includes('WINTER26'), false);

    assert.equal(getRouteMeta('/does-not-exist').robots, 'noindex, nofollow');
  });

  it('injects per-route metadata, JSON-LD, and app HTML safely ($& proof)', () => {
    const templateHtml = fs.readFileSync(path.join(FRONTEND_DIR, 'index.html'), 'utf8');
    const homeHtml = injectRouteHtml(templateHtml, PUBLIC_SEO_ROUTES[0].meta, '<main>Price $& $1</main>');
    assert.ok(homeHtml.includes('<link rel="canonical" href="https://ajofun.pages.dev/" />'));
    assert.ok(homeHtml.includes('<meta name="robots" content="index, follow" />'));
    assert.ok(homeHtml.includes('application/ld+json'));
    assert.ok(homeHtml.includes('<div id="root"><main>Price $& $1</main></div>'));

    const privacyHtml = injectRouteHtml(templateHtml, PUBLIC_SEO_ROUTES[1].meta, '<main>Privacy</main>');
    assert.ok(privacyHtml.includes('<title>Privacy Policy · Àjọfún</title>'));
    assert.ok(privacyHtml.includes('<link rel="canonical" href="https://ajofun.pages.dev/privacy" />'));
    assert.equal(privacyHtml.includes('application/ld+json'), false);
  });

  it('builds valid sitemap XML for public routes', () => {
    const xml = buildSitemapXml('2026-12-07');
    assert.ok(xml.includes('<loc>https://ajofun.pages.dev/</loc>'));
    assert.ok(xml.includes('<loc>https://ajofun.pages.dev/privacy</loc>'));
    assert.ok(xml.includes('<loc>https://ajofun.pages.dev/terms</loc>'));
    assert.ok(xml.includes('<lastmod>2026-12-07</lastmod>'));
  });
});

describe('robots.txt & llms.txt policy', () => {
  const robotsContent = fs.readFileSync(path.join(FRONTEND_DIR, 'public/robots.txt'), 'utf8');
  const groups = parseRobotsGroups(robotsContent);

  it('blocks AI model-training crawlers across the entire site', () => {
    const trainingBots = [
      'GPTBot',
      'ClaudeBot',
      'Google-Extended',
      'Applebot-Extended',
      'CCBot',
      'Meta-ExternalAgent',
      'Bytespider',
      'cohere-ai',
    ];
    for (const bot of trainingBots) {
      for (const route of ['/', '/privacy', '/terms', '/llms.txt']) {
        assert.equal(isAllowed(groups, bot, route), false, `Expected ${bot} blocked on ${route}`);
      }
    }
  });

  it('allows search engines and AI search/citation assistants on public pages only', () => {
    const searchBots = [
      'Googlebot',
      'Bingbot',
      'OAI-SearchBot',
      'ChatGPT-User',
      'Claude-SearchBot',
      'Claude-User',
      'PerplexityBot',
      'Applebot',
    ];
    for (const bot of searchBots) {
      for (const pub of ['/', '/privacy', '/terms', '/llms.txt', '/sitemap.xml']) {
        assert.equal(isAllowed(groups, bot, pub), true, `Expected ${bot} allowed on ${pub}`);
      }
      for (const priv of ['/auth', '/reset-password', '/join/WINTER26', '/exchanges/123']) {
        assert.equal(isAllowed(groups, bot, priv), false, `Expected ${bot} blocked on ${priv}`);
      }
    }
  });

  it('allows social preview bots on /join/ links while blocking private routes', () => {
    for (const bot of ['WhatsApp', 'Discordbot', 'Slackbot', 'Twitterbot']) {
      assert.equal(isAllowed(groups, bot, '/join/WINTER26'), true, `Expected ${bot} allowed on /join/`);
      for (const priv of ['/auth', '/reset-password', '/exchanges/123']) {
        assert.equal(isAllowed(groups, bot, priv), false, `Expected ${bot} blocked on ${priv}`);
      }
    }
  });

  it('includes llms.txt linking all three public canonical URLs', () => {
    const llmsTxt = fs.readFileSync(path.join(FRONTEND_DIR, 'public/llms.txt'), 'utf8');
    assert.ok(llmsTxt.includes('https://ajofun.pages.dev/'));
    assert.ok(llmsTxt.includes('https://ajofun.pages.dev/privacy'));
    assert.ok(llmsTxt.includes('https://ajofun.pages.dev/terms'));
  });
});
