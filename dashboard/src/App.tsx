import { Navigate, Route, Routes } from 'react-router-dom'
import { ProtectedRoute } from './components/ProtectedRoute'
import { DashboardLayout } from './layouts/DashboardLayout'
import { Login } from './pages/Login'
import { Overview } from './pages/Overview'
import { Readings } from './pages/Readings'
import { ReadingDetail } from './pages/ReadingDetail'
import { MeterImages } from './pages/MeterImages'
import { SyncQueue } from './pages/SyncQueue'
import { Anomalies } from './pages/Anomalies'
import { LCRCases } from './pages/LCRCases'
import { Consumers } from './pages/Consumers'
import { Officers } from './pages/Officers'
import { Notifications } from './pages/Notifications'
import { Profile } from './pages/Profile'
import { NotFound } from './pages/NotFound'
import { AuditLogs } from './pages/AuditLogs'
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <ProtectedRoute>
            <DashboardLayout />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<Overview />} />
        <Route path="/dashboard" element={<Navigate to="/" replace />} />
        <Route path="/readings" element={<Readings />} />
        <Route path="/readings/:id" element={<ReadingDetail />} />
        <Route path="/images" element={<MeterImages />} />
        <Route path="/sync" element={<SyncQueue />} />
        <Route path="/anomalies" element={<Anomalies />} />
        <Route path="/lcr" element={<LCRCases />} />
        <Route path="/consumers" element={<Consumers />} />
        <Route
          path="/officers"
          element={
            <ProtectedRoute roles={['admin']}>
              <Officers />
            </ProtectedRoute>
          }
        />
        <Route
          path="/audit"
          element={
            <ProtectedRoute roles={['admin']}>
              <AuditLogs />
            </ProtectedRoute>
          }
        />
        <Route path="/notifications" element={<Notifications />} />
        <Route path="/profile" element={<Profile />} />
      </Route>
      <Route path="*" element={<NotFound />} />
    </Routes>
  )
}
