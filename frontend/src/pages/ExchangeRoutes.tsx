import { Route, Routes } from 'react-router-dom';
import { ExchangeLayout } from './ExchangeLayout';
import { ExchangeMatchPage } from './ExchangeMatchPage';
import { ExchangePage } from './ExchangePage';
import { ExchangeQAPage } from './ExchangeQAPage';
import { ExchangeWrapUpPage } from './ExchangeWrapUpPage';
import { NotFoundPage } from './NotFoundPage';

export function ExchangeRoutes() {
  return (
    <Routes>
      <Route element={<ExchangeLayout />}>
        <Route index element={<ExchangePage />} />
        <Route path="match" element={<ExchangeMatchPage />} />
        <Route path="qa" element={<ExchangeQAPage />} />
        <Route path="wrap-up" element={<ExchangeWrapUpPage />} />
      </Route>
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}
