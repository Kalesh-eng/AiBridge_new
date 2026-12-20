/**
 * App.jsx — AIBridge routes
 * Added: DataQuality (/quality), Scheduler (/scheduler), PipelineLogs (/logs)
 */

import React, { useState, useEffect } from 'react'
import { BrowserRouter, Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { AuthProvider, useAuth } from './components/AuthContext'
import { ErrorBoundary, ToastProvider } from './components/ErrorBoundary'
import Layout, { DEV_PAGES, AI_TEAM_PAGES } from './components/Layout'
import Onboarding from './pages/Onboarding'

import Login           from './pages/Login'
import Dashboard       from './pages/Dashboard'
import EtlAgent        from './pages/EtlAgent'
import DataModel       from './pages/DataModel'
import EtlMapping      from './pages/EtlMapping'
import SqlScripts      from './pages/SqlScripts'
import SourceTarget    from './pages/SourceTarget'
import SchemaEvolution from './pages/SchemaEvolution'
import Analytics       from './pages/Analytics'
import Pipelines       from './pages/Pipelines'
import Connectors      from './pages/Connectors'
import Team            from './pages/Team'
import Help            from './pages/Help'
import Accounts        from './pages/Accounts'
import Approvals       from './pages/Approvals'
import RecoveryLogs    from './pages/RecoveryLogs'
import DataQuality     from './pages/DataQuality'
import Scheduler       from './pages/Scheduler'
import Logs            from './pages/Logs'
import Cost            from './pages/Cost'
import PlugAndPlay     from './pages/PlugAndPlay'
import Exchange        from './pages/Exchange_agent'
import MissionControl  from './pages/MissionControl'
import AIBridgeNeonBI  from './pages/AIBridgeNeonBI'

// Lazy-load VirtualOffice so any import error is isolated and won't crash the whole app
const VirtualOffice = React.lazy(() => import('./pages/VirtualOffice'))
const DataGovernance = React.lazy(() => import('./pages/DataGovernance'))
const AIObservability = React.lazy(() => import('./pages/AIObservability'))
const Assistant = React.lazy(() => import('./pages/Assistant'))

const Stub = ({ name }) => (
  <div style={{ padding: 40, fontFamily: 'system-ui' }}>
    <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 6 }}>{name}</div>
    <div style={{ fontSize: 13, color: '#888' }}>Coming soon!</div>
  </div>
)

const MEMBER_PAGES = ['/assistant', '/team', '/help']

function PrivateRoute({ children }) {
  const { user, loading } = useAuth()
  const location = useLocation()
  const [showOnboarding, setShowOnboarding] = useState(false)
  const isAdmin = !user?.role || user.role === 'admin'

  useEffect(() => {
    if (user && isAdmin) {
      const done = localStorage.getItem(`onboarding_done_${user.id}`)
      if (!done) setShowOnboarding(true)
    }
  }, [user])

  const completeOnboarding = () => {
    if (user) localStorage.setItem(`onboarding_done_${user.id}`, '1')
    setShowOnboarding(false)
  }

  if (loading) return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center',
      height: '100vh', fontFamily: 'system-ui', color: '#888', fontSize: 13,
      flexDirection: 'column', gap: 12 }}>
      <div style={{ fontSize: 32 }}>⚙️</div>
      Loading AIBridge...
    </div>
  )

  if (!user) return <Navigate to="/login" replace />
  // developers use the building pages; other non-admins only Ask AIBridge, their account and Help
  const allowed = user?.role === 'developer' ? DEV_PAGES : MEMBER_PAGES
  if (!isAdmin && !allowed.includes(location.pathname)) return <Navigate to={user?.role === 'developer' ? '/' : '/assistant'} replace />
  if (user?.install_team === false && AI_TEAM_PAGES.includes(location.pathname)) return <Navigate to="/" replace />
  if (location.pathname === '/accounts' && user && !user.install_admin) return <Navigate to="/team" replace />

  return (
    <>
      {showOnboarding && <Onboarding onComplete={completeOnboarding} />}
      <Layout>{children}</Layout>
    </>
  )
}

function AppRoutes() {
  return (
    <Routes>
      <Route path="/login"          element={<Login />} />
      <Route path="/"               element={<PrivateRoute><Dashboard /></PrivateRoute>} />
      <Route path="/agent"          element={<PrivateRoute><EtlAgent /></PrivateRoute>} />
      <Route path="/source-target"  element={<PrivateRoute><SourceTarget /></PrivateRoute>} />
      <Route path="/model"          element={<PrivateRoute><DataModel /></PrivateRoute>} />
      <Route path="/mapping"        element={<PrivateRoute><EtlMapping /></PrivateRoute>} />
      <Route path="/sql"            element={<PrivateRoute><SqlScripts /></PrivateRoute>} />
      <Route path="/evolution"      element={<PrivateRoute><SchemaEvolution /></PrivateRoute>} />
      <Route path="/analytics"      element={<PrivateRoute><Analytics /></PrivateRoute>} />
      <Route path="/mission-control"  element={<PrivateRoute><MissionControl /></PrivateRoute>} />
      <Route path="/exchange"           element={<PrivateRoute><Exchange /></PrivateRoute>} />
      <Route path="/plug-and-play"   element={<PrivateRoute><PlugAndPlay /></PrivateRoute>} />
      <Route path="/neon-bi"        element={<PrivateRoute><AIBridgeNeonBI /></PrivateRoute>} />
      <Route path="/pipelines"      element={<PrivateRoute><Pipelines /></PrivateRoute>} />
      <Route path="/quality"        element={<PrivateRoute><DataQuality /></PrivateRoute>} />
      <Route path="/scheduler"      element={<PrivateRoute><Scheduler /></PrivateRoute>} />
      <Route path="/logs"           element={<PrivateRoute><Logs /></PrivateRoute>} />
      <Route path="/recovery-logs"  element={<PrivateRoute><RecoveryLogs /></PrivateRoute>} />
      <Route path="/cost"           element={<PrivateRoute><Cost /></PrivateRoute>} />
      <Route path="/connectors"     element={<PrivateRoute><Connectors /></PrivateRoute>} />
      <Route path="/team"           element={<PrivateRoute><Team /></PrivateRoute>} />
      <Route path="/help"           element={<PrivateRoute><Help /></PrivateRoute>} />
      <Route path="/accounts"       element={<PrivateRoute><Accounts /></PrivateRoute>} />
      <Route path="/approvals"      element={<PrivateRoute><Approvals /></PrivateRoute>} />
      <Route path="/settings"       element={<PrivateRoute><Stub name="AI provider settings" /></PrivateRoute>} />
      <Route path="/office"         element={
        <PrivateRoute>
          <React.Suspense fallback={
            <div style={{ padding: 40, fontFamily: 'system-ui', color: '#888', fontSize: 13 }}>
              Loading Virtual Office...
            </div>
          }>
            <VirtualOffice />
          </React.Suspense>
        </PrivateRoute>
      } />
      <Route path="/governance"     element={
        <PrivateRoute>
          <React.Suspense fallback={<div style={{ padding: 40, color: '#888', fontSize: 13 }}>Loading…</div>}>
            <DataGovernance />
          </React.Suspense>
        </PrivateRoute>
      } />
      <Route path="/observability" element={
        <PrivateRoute>
          <React.Suspense fallback={<div style={{ padding: 40, color: '#888', fontSize: 13 }}>Loading…</div>}>
            <AIObservability />
          </React.Suspense>
        </PrivateRoute>
      } />
      <Route path="/assistant"      element={
        <PrivateRoute>
          <React.Suspense fallback={<div style={{ padding: 40, color: '#888', fontSize: 13 }}>Loading…</div>}>
            <Assistant />
          </React.Suspense>
        </PrivateRoute>
      } />
      <Route path="*"               element={<Navigate to="/" replace />} />
    </Routes>
  )
}

export default function App() {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        <AuthProvider>
          <ToastProvider>
            <AppRoutes />
          </ToastProvider>
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  )
}
