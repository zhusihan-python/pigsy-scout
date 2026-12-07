import { Route, Routes } from 'react-router'
import { AppShell, ErrorBoundary, NotFoundPage, RouteErrorPage } from '@/components/app-shell'
import { NotOpenPage } from '@/routes/not-open'
import { OpportunitiesPage } from '@/routes/opportunities'
import { OverviewPage } from '@/routes/overview'

export default function App() {
  return (
    <ErrorBoundary>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<OverviewPage />} />
          <Route path="opportunities" element={<OpportunitiesPage />} />
          <Route path="scouts" element={<NotOpenPage />} />
          <Route path="projects" element={<NotOpenPage />} />
          <Route path="resources" element={<NotOpenPage />} />
          <Route path="analytics" element={<NotOpenPage />} />
          <Route path="settings" element={<NotOpenPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        <Route errorElement={<RouteErrorPage />} />
      </Routes>
    </ErrorBoundary>
  )
}
