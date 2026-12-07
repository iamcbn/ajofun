import { lazy, Suspense, useEffect } from 'react';
import { BrowserRouter, Route, Routes, useLocation } from 'react-router-dom';
import { ErrorBoundary } from './components/ErrorBoundary';
import { Layout } from './components/Layout';
import { ExchangePageSkeleton } from './components/LoadingPlaceholders';
import { AuthProvider } from './hooks/useAuth';
import { getRouteMeta } from './lib/seo';
import { AuthPage } from './pages/AuthPage';
import { HomePage } from './pages/HomePage';
import { JoinPage } from './pages/JoinPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { PrivacyPolicyPage } from './pages/PrivacyPolicyPage';
import { ResetPasswordPage } from './pages/ResetPasswordPage';
import { TermsOfUsePage } from './pages/TermsOfUsePage';

const ExchangeRoutes = lazy(() =>
  import('./pages/ExchangeRoutes').then((m) => ({ default: m.ExchangeRoutes })),
);

function ScrollToTop() {
  const { pathname, hash } = useLocation();

  useEffect(() => {
    if (!hash) {
      window.scrollTo({ top: 0, left: 0, behavior: 'auto' });
    }
  }, [pathname, hash]);

  return null;
}

function upsertHeadTag(
  selector: string,
  tagName: 'meta' | 'link',
  initAttrs: Record<string, string>,
  attrName: string,
  attrValue: string,
) {
  let el = document.head.querySelector(selector);
  if (!el) {
    el = document.createElement(tagName);
    for (const [key, value] of Object.entries(initAttrs)) {
      el.setAttribute(key, value);
    }
    document.head.appendChild(el);
  }
  el.setAttribute(attrName, attrValue);
}

function RouteMetaSync() {
  const { pathname } = useLocation();

  useEffect(() => {
    const meta = getRouteMeta(pathname);
    document.title = meta.title;
    upsertHeadTag('link[rel="canonical"]', 'link', { rel: 'canonical' }, 'href', meta.canonical);
    upsertHeadTag('meta[name="description"]', 'meta', { name: 'description' }, 'content', meta.description);
    upsertHeadTag('meta[name="robots"]', 'meta', { name: 'robots' }, 'content', meta.robots);
    upsertHeadTag('meta[property="og:url"]', 'meta', { property: 'og:url' }, 'content', meta.canonical);
    upsertHeadTag('meta[property="og:title"]', 'meta', { property: 'og:title' }, 'content', meta.title);
    upsertHeadTag('meta[property="og:description"]', 'meta', { property: 'og:description' }, 'content', meta.description);
    upsertHeadTag('meta[name="twitter:title"]', 'meta', { name: 'twitter:title' }, 'content', meta.title);
    upsertHeadTag('meta[name="twitter:description"]', 'meta', { name: 'twitter:description' }, 'content', meta.description);
  }, [pathname]);

  return null;
}

export function AppShell() {
  return (
    <>
      <ScrollToTop />
      <RouteMetaSync />
      <AuthProvider>
        <Layout>
          <ErrorBoundary>
            <Routes>
              <Route path="/" element={<HomePage />} />
              <Route path="/auth" element={<AuthPage />} />
              <Route path="/reset-password" element={<ResetPasswordPage />} />
              <Route path="/auth/reset-password" element={<ResetPasswordPage />} />
              <Route path="/join/:code" element={<JoinPage />} />
              <Route
                path="/exchanges/:id/*"
                element={
                  <Suspense fallback={<ExchangePageSkeleton />}>
                    <ExchangeRoutes />
                  </Suspense>
                }
              />
              <Route path="/privacy" element={<PrivacyPolicyPage />} />
              <Route path="/terms" element={<TermsOfUsePage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </ErrorBoundary>
        </Layout>
      </AuthProvider>
    </>
  );
}

export function App() {
  return (
    <BrowserRouter>
      <AppShell />
    </BrowserRouter>
  );
}

export default App;
