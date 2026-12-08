import { Route, Routes } from 'react-router'
import { AppShell, ErrorBoundary, NotFoundPage, RouteErrorPage } from '@/components/app-shell'
import { NotOpenPage } from '@/routes/not-open'
import { ProjectsPage } from '@/routes/projects'
import { ProjectDetailPage } from '@/routes/project-detail'
import { AnalyticsPage } from '@/routes/analytics'
import { OpportunitiesPage } from '@/routes/opportunities'
import { ScoutsPage } from '@/routes/scouts'
import { ScoutNewPage } from '@/routes/scout-new'
import { ScoutDetailPage } from '@/routes/scout-detail'
import { ScoutEditPage } from '@/routes/scout-edit'
import { OverviewPage } from '@/routes/overview'
import { ResourcesPage } from '@/routes/resources'
import { SupplierEditPage } from '@/routes/supplier-form'

export default function App() {
  return (
    <ErrorBoundary>
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<OverviewPage />} />
          <Route path="opportunities" element={<OpportunitiesPage />} />
          <Route path="scouts" element={<ScoutsPage />} />
          <Route path="scouts/new" element={<ScoutNewPage />} />
          <Route path="scouts/:id" element={<ScoutDetailPage />} />
          <Route path="scouts/:id/edit" element={<ScoutEditPage />} />
          <Route path="projects" element={<ProjectsPage />} />
          <Route path="projects/:id" element={<ProjectDetailPage />} />
          <Route path="resources" element={<ResourcesPage />} />
          <Route path="resources/new" element={<SupplierEditPage />} />
          <Route path="resources/:id/edit" element={<SupplierEditPage />} />
          <Route path="analytics" element={<AnalyticsPage />} />
          <Route path="settings" element={<NotOpenPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
        <Route errorElement={<RouteErrorPage />} />
      </Routes>
    </ErrorBoundary>
  )
}
