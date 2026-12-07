// shortcut: SPA fallback serves index.html before JS mounts on private routes; switch to Worker route rewrite if slow-network flash matters
process.env.NODE_ENV = 'production';

import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { build } from 'vite';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND_DIR = path.resolve(__dirname, '..');
const DIST_DIR = path.join(FRONTEND_DIR, 'dist');
const SSR_DIR = path.join(DIST_DIR, '.ssr');

try {
  await build({
    root: FRONTEND_DIR,
    logLevel: 'warn',
    build: {
      ssr: 'src/prerender.tsx',
      outDir: 'dist/.ssr',
      emptyOutDir: true,
    },
  });

  const { PUBLIC_SEO_ROUTES, buildSitemapXml, injectRouteHtml, renderRoute } = await import(
    pathToFileURL(path.join(SSR_DIR, 'prerender.js')).href
  );

  const templateHtml = fs.readFileSync(path.join(DIST_DIR, 'index.html'), 'utf8');

  for (const route of PUBLIC_SEO_ROUTES) {
    const appHtml = renderRoute(route.path);
    assert(appHtml.includes('<main'), `Expected <main in prerendered ${route.path}`);
    assert(
      !appHtml.includes('Neon environment variables are not set yet'),
      `Unexpected missing-env banner in prerendered ${route.path}`,
    );

    const html = injectRouteHtml(templateHtml, route.meta, appHtml);
    assert(
      html.includes(`<link rel="canonical" href="${route.meta.canonical}" />`),
      `Missing canonical link for ${route.path}`,
    );

    fs.writeFileSync(path.join(DIST_DIR, route.outFile), html, 'utf8');
  }

  const today = new Date().toISOString().slice(0, 10);
  fs.writeFileSync(path.join(DIST_DIR, 'sitemap.xml'), buildSitemapXml(today), 'utf8');
} finally {
  fs.rmSync(SSR_DIR, { recursive: true, force: true });
}
