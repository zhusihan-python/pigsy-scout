import { Route, Routes } from 'react-router'
import { AppShell, ErrorBoundary, NotFoundPage, RouteErrorPage } from '@/components/app-shell'
import { NotOpenPage } from '@/routes/not-open'
import { AnalyticsPage } from '@/routes/analytics'
import { OpportunitiesPage } from '@/routes/opportunities'
import { ScoutsPage } from '@/routes/scouts'
import { OverviewPage } from '@/routes/overview'

export default function App() {
  return (
    <ErrorBoundary>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<OverviewPage />} />
          <Route path="opportunities" element={<OpportunitiesPage />} />
          <Route path="scouts" element={<ScoutsPage />} />
          <Route path="projects" element={<NotOpenPage />} />
          <Route path="resources" element={<NotOpenPage />} />
          <Route path="analytics" element={<AnalyticsPage />} />
          <Route path="settings" element={<NotOpenPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        <Route errorElement={<RouteErrorPage />} />
      </Routes>
    </ErrorBoundary>
  )
}
