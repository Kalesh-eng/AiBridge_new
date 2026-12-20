/**
 * Layout.jsx — with Approvals + Recovery Agent + Pipeline Logs + Quality + Scheduler + AI Costs
 */

import DepartmentPicker from './DepartmentPicker'
import { useState, useEffect } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { useAuth } from './AuthContext'
import { helpForPath } from '../help/helpContent'
import { HelpEntry } from '../pages/Help'

const NAV = [
  { path: '/',               label: 'Dashboard',           color: '#185FA5', section: 'Main' },

  // Migration & ETL
  { path: '/agent',          label: 'ETL Agent',           color: '#534AB7', section: 'ETL' },
  { path: '/source-target',  label: 'Source to Target',    color: '#185FA5' },
  { path: '/model',          label: 'Data Model',          color: '#854F0B' },
  { path: '/mapping',        label: 'ETL Mapping',         color: '#0F6E56' },
  { path: '/sql',            label: 'SQL Scripts',         color: '#993C1D' },
  { path: '/evolution',      label: 'Schema Evolution',    color: '#534AB7' },
  { path: '/pipelines',      label: 'Pipelines',           color: '#185FA5' },

  // Exchange
  { path: '/mission-control', label: 'Mission Control',  color: '#185FA5', section: 'AI Team' },
  { path: '/office', label: '🏢 Virtual Office', icon: '🏢', color: '#4A90D9' },
  { path: '/governance', label: '🛡️ Data Governance', color: '#0F766E' },
  { path: '/assistant', label: '💬 Ask AIBridge', color: '#7C3AED' },
  { path: '/exchange',       label: 'Exchange Agent',      color: '#15803D', section: 'Exchange' },
  { path: '/plug-and-play',  label: 'Plug & Play',         color: '#0B5D73', section: 'Migration'},

  // Analytics & BI
  { path: '/analytics',      label: 'BI / Analytics',      color: '#3B6D11', section: 'Analytics & BI' },
  { path: '/neon-bi',        label: 'Neon BI',             color: '#00aa88' },
  { path: '/quality',        label: 'Data Quality',        color: '#27500A' },

  // Agents & Automation
  { path: '/approvals',      label: 'Approvals (HIL)',     color: '#854F0B', section: 'Agents' },
  { path: '/recovery-logs',  label: 'Recovery Agent',      color: '#A32D2D' },
  { path: '/scheduler',      label: 'Scheduler',           color: '#854F0B' },

  // Monitoring
  { path: '/logs',           label: 'Pipeline Logs',       color: '#185FA5', section: 'Monitoring' },
  { path: '/cost',           label: 'AI Costs',            color: '#854F0B' },
  { path: '/observability',  label: '📡 AI Observability', color: '#7C3AED' },

  // Settings
  { path: '/connectors',     label: 'Connectors',          color: '#888780', section: 'Settings' },
  { path: '/team',           label: 'Team',                color: '#185FA5' },
  { path: '/accounts',       label: '👥 All accounts',      color: '#185FA5' },
  { path: '/settings',       label: 'AI Provider',         color: '#888780' },
  { path: '/help',           label: '❓ Help',              color: '#185FA5' },
]

// What people who aren't admins see: asking questions, their own account, help.
const MEMBER_NAV = [
  { path: '/assistant', label: '💬 Ask AIBridge', color: '#7C3AED', section: 'Main' },
  { path: '/team',      label: 'My account',      color: '#185FA5', section: 'Settings' },
  { path: '/help',      label: '❓ Help',          color: '#185FA5' },
]
// Developers build data work (ETL, Exchange, Migration…) but don't manage people, governance or AI monitoring.
const ADMIN_ONLY = ['/governance', '/observability', '/settings', '/accounts']
export const DEV_NAV = NAV.filter(i => !ADMIN_ONLY.includes(i.path))
  .map(i => i.path === '/team' ? { ...i, label: 'My account' } : i)
export const DEV_PAGES = DEV_NAV.map(i => i.path)
// The AI team area is shared by everything on this install: only this company's admins and developers see it.
export const AI_TEAM_PAGES = ['/mission-control', '/office', '/approvals']
const keepSections = list => list.map((i, n) => {  // keep a section title when its first page is hidden
  const orig = NAV.findIndex(x => x.path === i.path)
  const prev = n > 0 ? NAV.findIndex(x => x.path === list[n - 1].path) : -1
  const section = [...NAV.slice(prev + 1, orig + 1)].reverse().find(x => x.section)?.section
  return section && !i.section ? { ...i, section } : i
})
const ROLE_LABEL = { admin: 'Admin', developer: 'Developer', management: 'Management', compliance: 'Compliance', analyst: 'Analyst' }

function HelpPanel({ path, onClose, navigate }) {
  const h = helpForPath(path)
  return (
    <div style={{ position: 'absolute', top: 0, right: 0, bottom: 0, width: 440, background: '#fff', borderLeft: '1px solid #e5e7eb',
      boxShadow: '-8px 0 24px rgba(0,0,0,.08)', zIndex: 50, display: 'flex', flexDirection: 'column' }}>
      <div style={{ display: 'flex', alignItems: 'center', padding: '12px 16px', borderBottom: '1px solid #e5e7eb' }}>
        <div style={{ flex: 1, fontSize: 13, fontWeight: 700 }}>❓ Help for this page</div>
        <span onClick={() => { onClose(); navigate(h ? `/help?page=${h.id}` : '/help') }}
          style={{ fontSize: 12, color: '#185FA5', cursor: 'pointer', marginRight: 14 }}>Open full help</span>
        <span onClick={onClose} style={{ cursor: 'pointer', color: '#888', fontSize: 14 }}>✕</span>
      </div>
      <div style={{ flex: 1, overflowY: 'auto', padding: 16 }}>
        {h ? <HelpEntry h={h} /> : <div style={{ fontSize: 12, color: '#555' }}>No help written for this page yet. Open full help to search.</div>}
      </div>
    </div>
  )
}

export default function Layout({ children }) {
  const navigate  = useNavigate()
  const location  = useLocation()
  const { user, logout } = useAuth()
  const [helpOpen, setHelpOpen] = useState(false)
  const isAdmin = !user?.role || user.role === 'admin'
  const base = isAdmin ? NAV : user?.role === 'developer' ? DEV_NAV : MEMBER_NAV
  const visible = base.filter(i => i.path !== '/accounts' || user?.install_admin)  // only the install's own admins
  const nav = user?.install_team === false ? keepSections(visible.filter(i => !AI_TEAM_PAGES.includes(i.path))) : visible

  useEffect(() => {  // F1 opens help for the page you are on, like desktop tools
    const onKey = e => { if (e.key === 'F1') { e.preventDefault(); setHelpOpen(o => !o) } else if (e.key === 'Escape') setHelpOpen(false) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  useEffect(() => { setHelpOpen(false) }, [location.pathname])

  const handleLogout = async () => {
    await logout()
    navigate('/login')
  }

  return (
    <div style={{ display: 'grid', gridTemplateColumns: '210px 1fr', height: '100vh', fontFamily: 'system-ui, sans-serif' }}>
      {/* Sidebar */}
      <div style={{ background: '#f9fafb', borderRight: '1px solid #e5e7eb', display: 'flex', flexDirection: 'column', padding: '12px 8px', overflowY: 'auto' }}>
        <div style={{ padding: '6px 8px 14px', borderBottom: '1px solid #e5e7eb', marginBottom: '8px' }}>
          <div style={{ fontSize: 15, fontWeight: 700, color: '#111' }}>AIBridge</div>
          <div style={{ fontSize: 10, color: '#888', marginTop: 2 }}>
            {user?.workspace?.name || 'Workspace'}
            {user?.role && <span style={{ marginLeft: 6, color: '#185FA5', fontWeight: 600 }}>· {ROLE_LABEL[user.role] || user.role}</span>}
          </div>
        </div>

        {nav.map((item) => {
          const active = location.pathname === item.path
          return (
            <div key={item.path}>
              {item.section && (
                <div style={{ fontSize: 9, fontWeight: 600, color: '#aaa', textTransform: 'uppercase', letterSpacing: '.06em', padding: '8px 8px 2px' }}>
                  {item.section}
                </div>
              )}
              <div onClick={() => navigate(item.path)} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '7px 8px', borderRadius: 6, cursor: 'pointer', fontSize: 12, marginBottom: 1, background: active ? '#fff' : 'transparent', color: active ? '#111' : '#555', fontWeight: active ? 600 : 400, border: active ? '1px solid #e5e7eb' : '1px solid transparent', transition: 'all .12s' }}>
                <div style={{ width: 6, height: 6, borderRadius: '50%', background: item.color, flexShrink: 0 }} />
                {item.label}
              </div>
            </div>
          )
        })}

        <div style={{ marginTop: 'auto', padding: '10px 8px', borderTop: '1px solid #e5e7eb' }}>
          {location.pathname !== '/help' && (
            <div onClick={() => setHelpOpen(!helpOpen)} title="Or press F1"
              style={{ fontSize: 12, fontWeight: 600, color: '#185FA5', cursor: 'pointer', marginBottom: 8, padding: '6px 8px',
                border: '1px solid #BFDBFE', background: helpOpen ? '#DBEAFE' : '#EFF6FF', borderRadius: 6, textAlign: 'center' }}>
              ❓ Help for this page <span style={{ fontWeight: 400, color: '#60A5FA' }}>(F1)</span>
            </div>
          )}
          <div style={{ fontSize: 11, color: '#555', marginBottom: 4, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {user?.email}
          </div>
          <div onClick={handleLogout} style={{ fontSize: 11, color: '#888', cursor: 'pointer' }}>
            Sign out
          </div>
        </div>
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', overflow: 'hidden', background: '#fff', position: 'relative' }}>
        {children}
        <DepartmentPicker />
        {helpOpen && <HelpPanel path={location.pathname} onClose={() => setHelpOpen(false)} navigate={navigate} />}
      </div>
    </div>
  )
}

export function PageHeader({ title, subtitle, action }) {
  return (
    <div style={{ padding: '14px 20px', borderBottom: '1px solid #e5e7eb', display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexShrink: 0 }}>
      <div>
        <div style={{ fontSize: 15, fontWeight: 600, color: '#111' }}>{title}</div>
        {subtitle && <div style={{ fontSize: 11, color: '#888', marginTop: 2 }}>{subtitle}</div>}
      </div>
      {action}
    </div>
  )
}

export function PageBody({ children }) {
  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: 20 }}>
      {children}
    </div>
  )
}



