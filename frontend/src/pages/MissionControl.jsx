/**
 * MissionControl.jsx — AI Team Mission Control Dashboard
 * Visual view of all AI agents, their status, tasks, and HIL queue
 * WebSocket-powered: live updates, no polling
 */
import { useState, useEffect, useCallback, useRef } from 'react'
import { PageHeader, PageBody } from '../components/Layout'
import api from '../api/api'

const STATUS_COLORS = {
  online:  { bg: '#DCFCE7', text: '#15803D', dot: '#16A34A' },
  busy:    { bg: '#FEF9C3', text: '#854F0B', dot: '#CA8A04' },
  offline: { bg: '#F3F4F6', text: '#6B7280', dot: '#9CA3AF' },
  error:   { bg: '#FEF2F2', text: '#DC2626', dot: '#DC2626' },
  waiting: { bg: '#EFF6FF', text: '#1D4ED8', dot: '#3B82F6' },
}

// ai_agents.name -> agent engine key (POST /agents/engine/tasks)
const ENGINE_KEYS = {
  'sarah': 'sarah', 'quinn': 'quinn', 'marcus': 'marcus', 'maya': 'maya',
  'dev (etl)': 'dev_etl', 'dev etl': 'dev_etl', 'monitor agent': 'monitor', 'test agent': 'test',
  'dev agent': 'dev', 'qa agent': 'qa', 'sales agent': 'sales',
}
const engineKey = (agent, rosterKeys = {}) =>
  agent?.key || rosterKeys[agent?.id] || ENGINE_KEYS[(agent?.name || '').toLowerCase()] || null
const DATA_TEAM = ['sarah', 'quinn', 'marcus', 'maya']

// What an approval is about: SQL scripts, a code diff, a data model or a draft
function HilDetails({ item }) {
  const d = item.details || item.payload?.details
  if (!d) return <div style={{ fontSize:11, color:'#9CA3AF' }}>No extra details for this request.</div>
  const pre = { background:'#1E293B', color:'#E2E8F0', padding:10, borderRadius:6, fontSize:11,
    overflowX:'auto', maxHeight:260, whiteSpace:'pre-wrap', margin:'6px 0' }
  return (
    <div style={{ fontSize:12, color:'#374151', marginBottom:10 }}>
      {(d.facts || d.dimensions) && (
        <div style={{ marginBottom:6 }}>
          <div><b>Facts:</b> {(d.facts || []).join(', ') || '—'}</div>
          <div><b>Dimensions:</b> {(d.dimensions || []).join(', ') || '—'}</div>
          {d.tables && <div><b>Source tables:</b> {d.tables.join(', ')}</div>}
          {d.goals && <div><b>Goals:</b> {d.goals}</div>}
        </div>
      )}
      {(d.scripts || []).map((sc, i) => (
        <details key={i} style={{ marginBottom:4 }}>
          <summary style={{ cursor:'pointer', fontWeight:600 }}>{sc.name}</summary>
          <pre style={pre}>{sc.sql}</pre>
        </details>
      ))}
      {d.privacy && (
        <table style={{ borderCollapse:'collapse', fontSize:11, marginBottom:6 }}>
          <thead><tr>{['Column','Type','Level','Masking','In warehouse'].map(h => (
            <th key={h} style={{ textAlign:'left', padding:'3px 10px 3px 0', color:'#6B7280' }}>{h}</th>))}</tr></thead>
          <tbody>{d.privacy.map(c => (
            <tr key={c.id}>
              <td style={{ padding:'2px 10px 2px 0' }}><b>{c.table_name}</b>.{c.column_name}</td>
              <td style={{ padding:'2px 10px 2px 0' }}>{c.label}</td>
              <td style={{ padding:'2px 10px 2px 0', color: c.level === 'restricted' ? '#B91C1C' : '#B45309' }}>{c.level}</td>
              <td style={{ padding:'2px 10px 2px 0' }}>{c.method}</td>
              <td style={{ padding:'2px 10px 2px 0' }}>{c.mask_at_load ? 'masked at load' : 'masked on read'}</td>
            </tr>))}</tbody>
        </table>
      )}
      {d.value_maps && (
        <div style={{ marginBottom:6 }}>
          <table style={{ borderCollapse:'collapse', fontSize:11 }}>
            <thead><tr>{['Column','Stored value','','Standard value','How','Rows'].map(h => (
              <th key={h} style={{ textAlign:'left', padding:'3px 10px 3px 0', color:'#6B7280' }}>{h}</th>))}</tr></thead>
            <tbody>{d.value_maps.slice(0, 40).map(m => (
              <tr key={m.id}>
                <td style={{ padding:'2px 10px 2px 0' }}><b>{m.table_name}</b>.{m.column_name}</td>
                <td style={{ padding:'2px 10px 2px 0' }}><code>{m.raw_value}</code></td>
                <td style={{ padding:'2px 10px 2px 0', color:'#9CA3AF' }}>→</td>
                <td style={{ padding:'2px 10px 2px 0' }}><b>{m.canonical_value}</b></td>
                <td style={{ padding:'2px 10px 2px 0' }}>{{ case:'case', spacing:'spacing', fuzzy:'spelling', ai:'AI: same meaning', manual:'manual' }[m.method] || m.method}</td>
                <td style={{ padding:'2px 10px 2px 0' }}>{(m.rows_affected || 0).toLocaleString()}</td>
              </tr>))}</tbody>
          </table>
          {d.value_maps.length > 40 && <div style={{ color:'#6B7280' }}>…and {d.value_maps.length - 40} more (see Data Governance → Data Dictionary)</div>}
          <div style={{ color:'#6B7280', marginTop:4 }}>To approve only some, use Data Governance → Data Dictionary; approving here applies all that are still open.</div>
        </div>
      )}
      {d.agents && (
        <div style={{ display:'grid', gap:8, marginBottom:6 }}>
          {d.domain && <div><b>Client domain:</b> {d.domain}</div>}
          {d.agents.map((a, i) => (
            <div key={i} style={{ border:'1px solid #E5E7EB', borderRadius:6, padding:8, background:'#fff' }}>
              <div><b>{a.emoji} {a.name}</b> — {a.role}</div>
              <div style={{ color:'#6B7280' }}>{a.persona}</div>
              {(a.kpis || []).length > 0 && <div>📈 Owns: {a.kpis.join(', ')}</div>}
              {(a.sample_questions || []).slice(0, 3).map((q, j) => <div key={j} style={{ color:'#6B7280' }}>“{q}”</div>)}
            </div>))}
        </div>
      )}
      {d.root_cause && <div><b>Root cause:</b> {d.root_cause}</div>}
      {d.verification && (
        <div style={{ color: d.verification.passed ? '#15803D' : '#DC2626' }}>
          {d.verification.passed ? '✓ The failing test passes with this fix' : '✗ Not verified'}
        </div>
      )}
      {d.diff && (
        <pre style={pre}>{d.diff.split('\n').map((l, i) => (
          <div key={i} style={{ color: l.startsWith('+') && !l.startsWith('+++') ? '#86EFAC'
            : l.startsWith('-') && !l.startsWith('---') ? '#FCA5A5' : '#E2E8F0' }}>{l || ' '}</div>
        ))}</pre>
      )}
      {d.email && (
        <div>
          <div><b>Subject:</b> {d.subject}</div>
          <pre style={{ ...pre, background:'#F9FAFB', color:'#111' }}>{d.email}</pre>
          {d.linkedin_note && <div style={{ color:'#6B7280' }}>LinkedIn: {d.linkedin_note}</div>}
        </div>
      )}
      {d.message && !d.email && <pre style={{ ...pre, background:'#F9FAFB', color:'#111' }}>{d.message}</pre>}
      {d.pipeline_id && !d.scripts && <div><b>Pipeline:</b> {d.pipeline_name || d.pipeline_id}</div>}
    </div>
  )
}

// One readable chat message from a finished agent workflow
function workflowMessage(wf) {
  const f = wf.final
  if (wf.state === 'failed') return '⚠ ' + (wf.error || 'The task failed.')
  if (f?.answer) {
    let text = f.answer.replace(/\*\*(.+?)\*\*/g, '$1')
    if (f.columns?.length && f.rows?.length) {
      text += '\n\n' + f.rows.slice(0, 8).map(r => f.columns.map((c, i) => `${c}: ${r[i]}`).join(' · ')).join('\n')
      if (f.row_count > 8) text += `\n…${f.row_count - 8} more rows`
    }
    if (f.insights?.length) text += '\n\n💡 ' + f.insights.map(x => x.title + (x.action ? ' → ' + x.action : '')).join('\n💡 ')
    if (f.quality) text += `\n\nQuinn: ${f.quality.verdict} (score ${f.quality.score})`
    if (f.sources?.length) text += '\n\nSources: ' + f.sources.map(s => `[${s.n}] ${s.title}`).join(' · ')
    return text
  }
  const last = [...wf.steps].reverse().find(s => s.status === 'done' && s.result?.summary)
  return '✅ ' + (f?.summary || f?.message || last?.result?.summary || 'Done.')
}

const RISK_COLORS = {
  low:      { bg: '#F0FDF4', border: '#BBF7D0', text: '#15803D' },
  medium:   { bg: '#FFFBEB', border: '#FED7AA', text: '#D97706' },
  high:     { bg: '#FEF2F2', border: '#FCA5A5', text: '#DC2626' },
  critical: { bg: '#FFF1F2', border: '#FB7185', text: '#BE123C' },
}

const WS_STATUS = {
  connecting:   { label: '🟡 Connecting…', color: '#D97706' },
  live:         { label: '🟢 Live',         color: '#15803D' },
  reconnecting: { label: '🟡 Reconnecting…',color: '#D97706' },
  offline:      { label: '🔴 Offline',      color: '#DC2626' },
}

// Format agent messages — convert markdown to HTML
function formatAgentMsg(text) {
  if (!text) return ''
  let html = text
    .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\*(.+?)\*/g, '<em>$1</em>')
    .replace(/`([^`]+)`/g, '<code style="background:#F3F4F6;padding:1px 5px;border-radius:3px;font-size:12px">$1</code>')
    .replace(/```sql([\s\S]*?)```/gi, (_, sql) =>
      '<pre style="background:#1E293B;color:#E2E8F0;padding:12px;border-radius:6px;overflow-x:auto;font-size:11px;margin:8px 0">' +
      sql.trim().replace(/</g,'&lt;').replace(/>/g,'&gt;') + '</pre>')
    .replace(/```([\s\S]*?)```/g, (_, code) =>
      '<pre style="background:#F3F4F6;padding:10px;border-radius:6px;overflow-x:auto;font-size:11px;margin:8px 0">' +
      code.trim() + '</pre>')
    .replace(/(\|.+\|\n?)+/g, (table) => {
      const rows = table.trim().split('\n').filter(r => r.trim())
      if (rows.length < 2) return table
      let out = '<div style="overflow-x:auto;margin:8px 0"><table style="border-collapse:collapse;font-size:11px;width:100%">'
      rows.forEach((row, i) => {
        if (row.match(/^\|[-| ]+\|$/)) return
        const cells = row.split('|').filter((_, j, a) => j > 0 && j < a.length - 1)
        const tag = i === 0 ? 'th' : 'td'
        const bg = i === 0 ? 'background:#185FA5;color:#fff' : (i%2===0 ? 'background:#F9FAFB' : '')
        out += '<tr>' + cells.map(c =>
          '<' + tag + ' style="padding:6px 10px;border:1px solid #E5E7EB;' + bg + '">' +
          c.trim() + '</' + tag + '>'
        ).join('') + '</tr>'
      })
      out += '</table></div>'
      return out
    })
    .replace(/\n/g, '<br/>')
  return html
}

// ── Get WS token from api.js (same JWT stored in localStorage/axios headers)
function getWsToken() {
  try {
    return localStorage.getItem('aibridge_token') || ''
  } catch { return '' }
}

export default function MissionControl() {
  const [agents,      setAgents]      = useState([])
  const [hilQueue,    setHilQueue]    = useState([])
  const [comms,       setComms]       = useState([])
  const [tasks,       setTasks]       = useState([])
  const [view,        setView]        = useState('team')
  const [loading,     setLoading]     = useState(true)
  const [wsStatus,    setWsStatus]    = useState('connecting')
  const [chatAgent,   setChatAgent]   = useState(null)
  const [chatMsg,     setChatMsg]     = useState('')
  const [chatHistory, setChatHistory] = useState([])
  const [chatLoading, setChatLoading] = useState(false)
  const [assigned,    setAssigned]    = useState({})   // workflow_id -> {agent, notedWaiting}
  const [openHil,     setOpenHil]     = useState(null) // approval whose details are expanded
  const [rosterKeys,  setRosterKeys]  = useState({})   // ai_agents.id -> engine key (incl. client specialists)

  useEffect(() => {
    const loadRoster = () => api.get('/agents/engine/roster')
      .then(r => setRosterKeys(Object.fromEntries((r.data.agents || []).filter(a => a.agent_id).map(a => [a.agent_id, a.key]))))
      .catch(() => {})
    loadRoster()
    const t = setInterval(loadRoster, 30000)
    return () => clearInterval(t)
  }, [])
  const [chatConnector, setChatConnector] = useState('')
  const [connectors,    setConnectors]    = useState([])

  const wsRef       = useRef(null)
  const retryRef    = useRef(null)
  const retryCount  = useRef(0)
  const mountedRef  = useRef(true)

  // ── REST fallback (used only before WS connects or on demand) ──────────────
  const loadData = useCallback(async () => {
    try {
      const [agentsR, hilR, commsR, tasksR] = await Promise.all([
        api.get('/agents/list'),
        api.get('/agents/hil-queue'),
        api.get('/agents/comms'),
        api.get('/agents/tasks'),
      ])
      setAgents(agentsR.data.agents || [])
      setHilQueue(hilR.data.queue  || [])
      setComms(commsR.data.comms   || [])
      setTasks(tasksR.data.tasks   || [])
    } catch(e) {
      console.log('Mission Control REST fallback error:', e)
    }
    setLoading(false)
  }, [])

  // ── WebSocket ──────────────────────────────────────────────────────────────
  const connectWs = useCallback(() => {
    if (!mountedRef.current) return

    const token = getWsToken()
    if (!token) {
      // No token yet — retry in 2s (login may still be completing)
      retryRef.current = setTimeout(connectWs, 2000)
      return
    }
    const base  = (window.location.protocol === 'https:' ? 'wss' : 'ws') +
                  '://' + (import.meta.env.VITE_API_HOST || 'localhost:8888')
    const url   = `${base}/ws/agents?token=${encodeURIComponent(token)}`

    setWsStatus('connecting')
    const ws = new WebSocket(url)
    wsRef.current = ws

    ws.onopen = () => {
      retryCount.current = 0
      setWsStatus('live')
      setLoading(false)
    }

    ws.onmessage = (evt) => {
      let data
      try { data = JSON.parse(evt.data) } catch { return }

      switch (data.type) {
        case 'snapshot':
          setAgents(data.agents  || [])
          setHilQueue(data.hil   || [])
          setTasks(data.tasks    || [])
          setComms(data.comms    || [])
          setLoading(false)
          break

        case 'agent_update':
          setAgents(prev => prev.map(a =>
            a.id === data.agent.id ? { ...a, ...data.agent } : a
          ))
          break

        case 'hil_new':
          setHilQueue(prev => [data.item, ...prev])
          break

        case 'hil_resolved':
          setHilQueue(prev => prev.map(h =>
            h.id === data.id ? { ...h, status: data.resolution } : h
          ))
          break

        case 'task_update':
          setTasks(prev => {
            const idx = prev.findIndex(t => t.id === data.task.id)
            if (idx >= 0) {
              const next = [...prev]
              next[idx] = { ...next[idx], ...data.task }
              return next
            }
            return [data.task, ...prev]
          })
          break

        case 'comm':
          setComms(prev => [{
            from_agent: data.from_agent,
            to_agent:   data.to_agent,
            message:    data.message,
            created_at: new Date().toISOString(),
          }, ...prev.slice(0, 99)])
          break

        default:
          break
      }
    }

    ws.onclose = () => {
      if (!mountedRef.current) return
      setWsStatus('reconnecting')
      // Exponential backoff: 1s, 2s, 4s, 8s, max 30s
      const delay = Math.min(1000 * Math.pow(2, retryCount.current), 30000)
      retryCount.current += 1
      retryRef.current = setTimeout(connectWs, delay)
    }

    ws.onerror = () => {
      ws.close()
    }

    // Send ping every 20s to keep the connection alive
    const pingInterval = setInterval(() => {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send('ping')
      }
    }, 20000)

    // Store cleanup so onclose can clear it
    ws._pingInterval = pingInterval
  }, [])

  useEffect(() => {
    mountedRef.current = true

    // Start with REST data while WS connects
    loadData()

    // Load connectors
    api.get('/connector/list').then(r => {
      const conns = (r.data.connectors || []).filter(c => !['csv','excel','duckdb'].includes(c.connector_type))
      setConnectors(conns)
      if (conns.length > 0) setChatConnector(conns[0].id)
    }).catch(() => {})

    connectWs()

    return () => {
      mountedRef.current = false
      clearTimeout(retryRef.current)
      if (wsRef.current) {
        clearInterval(wsRef.current._pingInterval)
        wsRef.current.onclose = null  // prevent reconnect on unmount
        wsRef.current.close()
      }
    }
  }, [connectWs, loadData])

  // ── HIL approval ──────────────────────────────────────────────────────────
  const approveHIL = async (id, response) => {
    try {
      await api.post('/agents/hil/' + id + '/respond', { response })
      // Optimistic update — WS will confirm
      setHilQueue(prev => prev.map(h => h.id === id ? { ...h, status: response } : h))
    } catch(e) { console.log('HIL response error:', e) }
  }

  // ── Assign a task to an agent (agent engine) ──────────────────────────────
  const assignTask = async () => {
    const key = engineKey(chatAgent, rosterKeys)
    const text = chatMsg.trim()
    if (!text || !key) return
    if (DATA_TEAM.includes(key) && !chatConnector) {
      setChatHistory(prev => [...prev, { role: 'assistant', agent: 'AIBridge',
        content: '⚠ Pick a schema/connector above first — the Data Team needs data to query.' }])
      return
    }
    setChatHistory(prev => [...prev, { role: 'user', content: '▶ Task: ' + text }])
    setChatMsg('')
    try {
      const r = await api.post('/agents/engine/tasks', { agent: key, instruction: text, connector_id: chatConnector || null })
      setAssigned(prev => ({ ...prev, [r.data.workflow_id]: { agent: chatAgent.name, notedWaiting: false } }))
      setChatHistory(prev => [...prev, { role: 'assistant', agent: chatAgent.name,
        content: '👍 On it. You can watch progress on the Team tab and in the Virtual Office.' }])
    } catch (e) {
      setChatHistory(prev => [...prev, { role: 'assistant', agent: chatAgent.name,
        content: '⚠ ' + (e.response?.data?.detail || e.message) }])
    }
  }

  useEffect(() => {
    const ids = Object.keys(assigned)
    if (!ids.length) return undefined
    const t = setInterval(async () => {
      for (const id of ids) {
        try {
          const { data: wf } = await api.get('/agents/engine/workflows/' + id)
          const info = assigned[id]
          if (['done', 'failed', 'finished'].includes(wf.state)) {
            setChatHistory(prev => [...prev, { role: 'assistant', agent: info.agent, content: workflowMessage(wf) }])
            setAssigned(prev => { const n = { ...prev }; delete n[id]; return n })
          } else if (wf.state === 'waiting_approval' && !info.notedWaiting) {
            setChatHistory(prev => [...prev, { role: 'assistant', agent: info.agent,
              content: '⏸ I need your approval to continue — see the HIL Queue tab.' }])
            setAssigned(prev => ({ ...prev, [id]: { ...info, notedWaiting: true } }))
          } else if (wf.state === 'running' && info.notedWaiting) {
            setAssigned(prev => ({ ...prev, [id]: { ...info, notedWaiting: false } }))
          }
        } catch { /* keep following */ }
      }
    }, 2500)
    return () => clearInterval(t)
  }, [assigned])

  // ── Chat ──────────────────────────────────────────────────────────────────
  const sendChat = async () => {
    if (!chatMsg.trim() || !chatAgent) return
    const userMsg = { role: 'user', content: chatMsg }
    setChatHistory(prev => [...prev, userMsg])
    setChatMsg('')
    setChatLoading(true)
    try {
      const r = await api.post('/agents/chat', {
        agent_id:     chatAgent.id,
        message:      chatMsg,
        history:      chatHistory,
        connector_id: chatConnector || null,
      })
      setChatHistory(prev => [...prev,
        { role: 'assistant', content: r.data.response, agent: chatAgent.name }])
    } catch(e) {
      setChatHistory(prev => [...prev,
        { role: 'assistant', content: 'Error: ' + e.message, agent: chatAgent.name }])
    }
    setChatLoading(false)
  }

  const companyAgents  = agents.filter(a => a.layer === 'company')
  const internalAgents = agents.filter(a => a.layer === 'internal')
  const clientAgents   = agents.filter(a => a.layer === 'client' && a.status !== 'retired')
  const pendingHIL     = hilQueue.filter(h => h.status === 'pending')

  const card = { border:'1px solid #E5E7EB', borderRadius:10, padding:'14px 16px', background:'#fff' }
  const ws   = WS_STATUS[wsStatus] || WS_STATUS.offline

  return (
    <>
      <PageHeader
        title="🏢 Mission Control"
        subtitle="AI Team — real-time status, HIL approvals, agent communications"
        action={
          <div style={{ display:'flex', gap:8, alignItems:'center' }}>
            {/* Live status pill */}
            <div style={{ fontSize:11, color: ws.color, fontWeight:600,
              padding:'4px 10px', borderRadius:20,
              background: ws.color + '18',
              border: '1px solid ' + ws.color + '44' }}>
              {ws.label}
            </div>

            {pendingHIL.length > 0 && (
              <div style={{ background:'#DC2626', color:'#fff', borderRadius:20,
                padding:'4px 12px', fontSize:11, fontWeight:700 }}>
                {pendingHIL.length} pending approval{pendingHIL.length > 1 ? 's' : ''}
              </div>
            )}
            <button onClick={loadData} style={{ fontSize:11, padding:'6px 12px',
              border:'1px solid #E5E7EB', borderRadius:6, background:'#fff',
              cursor:'pointer', color:'#6B7280' }}>↻ Refresh</button>
          </div>
        }
      />
      <PageBody>

        {/* View tabs */}
        <div style={{ display:'flex', gap:4, marginBottom:16,
          borderBottom:'1px solid #E5E7EB', paddingBottom:0 }}>
          {[
            { key:'team',     label:'🏢 Team' },
            { key:'hil',      label:`⏳ HIL Queue ${pendingHIL.length > 0 ? '('+pendingHIL.length+')' : ''}` },
            { key:'comms',    label:'💬 Communications' },
            { key:'timeline', label:'📜 Timeline' },
          ].map(t => (
            <button key={t.key} onClick={() => setView(t.key)} style={{
              padding:'8px 16px', border:'none',
              borderBottom: view===t.key ? '2px solid #185FA5' : '2px solid transparent',
              background:'none', cursor:'pointer', fontSize:12,
              fontWeight: view===t.key ? 700 : 400,
              color: view===t.key ? '#185FA5' : '#6B7280',
            }}>{t.label}</button>
          ))}
        </div>

        {loading && (
          <div style={{ textAlign:'center', padding:'40px', color:'#9CA3AF' }}>
            Loading team status...
          </div>
        )}

        {/* ── TEAM VIEW ── */}
        {!loading && view === 'team' && (
          <div>
            {/* CEO Card */}
            <div style={{ ...card, background:'linear-gradient(135deg, #1e3a5f 0%, #185FA5 100%)',
              color:'#fff', marginBottom:16, display:'flex', alignItems:'center', gap:16 }}>
              <div style={{ fontSize:48 }}>👨‍💼</div>
              <div>
                <div style={{ fontSize:16, fontWeight:700 }}>Kalesh Venna — Founder</div>
                <div style={{ fontSize:12, opacity:0.8, marginTop:2 }}>
                  Senior AI & Data Architect · AIBridge Founder
                </div>
                <div style={{ fontSize:11, opacity:0.7, marginTop:4 }}>
                  All agents report here · HIL approvals required for critical actions
                </div>
              </div>
              <div style={{ marginLeft:'auto', textAlign:'right' }}>
                <div style={{ fontSize:11, opacity:0.8 }}>Pending approvals</div>
                <div style={{ fontSize:32, fontWeight:700 }}>{pendingHIL.length}</div>
              </div>
            </div>

            {/* Company Layer */}
            <div style={{ fontSize:10, fontWeight:700, color:'#6B7280',
              textTransform:'uppercase', letterSpacing:'0.06em', marginBottom:10 }}>
              🏢 Company Team — Reports to Kalesh
            </div>
            <div style={{ display:'grid', gridTemplateColumns:'repeat(auto-fill, minmax(220px, 1fr))',
              gap:10, marginBottom:20 }}>
              {companyAgents.map(agent => (
                <AgentCard key={agent.id} agent={agent}
                  onChat={() => { setChatAgent(agent); setChatHistory([]); setView('comms') }} />
              ))}
              {companyAgents.length === 0 && (
                <div style={{ ...card, textAlign:'center', color:'#9CA3AF', padding:'30px' }}>
                  No company agents yet
                </div>
              )}
            </div>

            {/* Internal Layer */}
            <div style={{ fontSize:10, fontWeight:700, color:'#6B7280',
              textTransform:'uppercase', letterSpacing:'0.06em', marginBottom:10 }}>
              📊 Data Team — Client-facing agents inside AIBridge
            </div>
            <div style={{ display:'grid', gridTemplateColumns:'repeat(auto-fill, minmax(220px, 1fr))',
              gap:10 }}>
              {internalAgents.map(agent => (
                <AgentCard key={agent.id} agent={agent}
                  onChat={() => { setChatAgent(agent); setChatHistory([]); setView('comms') }} />
              ))}
              {internalAgents.length === 0 && (
                <div style={{ ...card, textAlign:'center', color:'#9CA3AF', padding:'30px' }}>
                  No internal agents yet
                </div>
              )}
            </div>

            {/* Client specialists (generated from business knowledge) */}
            {clientAgents.length > 0 && (
              <>
                <div style={{ fontSize:10, fontWeight:700, color:'#6B7280', textTransform:'uppercase',
                  letterSpacing:'0.06em', margin:'20px 0 10px' }}>
                  🧭 Client Specialists — generated from business knowledge
                </div>
                <div style={{ display:'grid', gridTemplateColumns:'repeat(auto-fill, minmax(220px, 1fr))', gap:10 }}>
                  {clientAgents.map(agent => (
                    <AgentCard key={agent.id} agent={agent}
                      onChat={() => { setChatAgent(agent); setChatHistory([]); setView('comms') }} />
                  ))}
                </div>
              </>
            )}
          </div>
        )}

        {/* ── HIL QUEUE ── */}
        {!loading && view === 'hil' && (
          <div>
            {hilQueue.length === 0 ? (
              <div style={{ ...card, textAlign:'center', padding:'40px' }}>
                <div style={{ fontSize:32, marginBottom:12 }}>✅</div>
                <div style={{ fontSize:14, fontWeight:600, color:'#374151' }}>
                  No pending approvals
                </div>
                <div style={{ fontSize:12, color:'#9CA3AF', marginTop:4 }}>
                  All agents are operating within approved boundaries
                </div>
              </div>
            ) : (
              hilQueue.map(item => (
                <div key={item.id} style={{
                  ...card, marginBottom:10,
                  borderLeft: `4px solid ${RISK_COLORS[item.risk_level]?.dot || '#D97706'}`,
                  background: RISK_COLORS[item.risk_level]?.bg || '#FFFBEB',
                }}>
                  <div style={{ display:'flex', justifyContent:'space-between', alignItems:'flex-start' }}>
                    <div style={{ flex:1 }}>
                      <div style={{ display:'flex', alignItems:'center', gap:8, marginBottom:6 }}>
                        <span style={{ fontSize:11, fontWeight:700,
                          color: RISK_COLORS[item.risk_level]?.text,
                          padding:'2px 8px', borderRadius:10,
                          background: item.status==='pending' ? '#FEF9C3' : '#F0FDF4',
                          border: '1px solid ' + (RISK_COLORS[item.risk_level]?.border || '#FED7AA') }}>
                          {item.risk_level?.toUpperCase()} RISK
                        </span>
                        <span style={{ fontSize:11, color:'#6B7280' }}>{item.agent_name}</span>
                        <span style={{ fontSize:10, color:'#9CA3AF', marginLeft:'auto' }}>
                          {new Date(item.created_at).toLocaleTimeString()}
                        </span>
                      </div>
                      <div style={{ fontSize:13, fontWeight:600, color:'#111', marginBottom:6 }}>
                        {item.title}
                      </div>
                      <div style={{ fontSize:11, color:'#374151', marginBottom:10 }}>
                        {item.description}
                      </div>
                      {openHil === item.id && <HilDetails item={item} />}
                      {item.status === 'pending' ? (
                        <div style={{ display:'flex', gap:8 }}>
                          <button onClick={() => approveHIL(item.id, 'approved')}
                            style={{ padding:'6px 16px', background:'#15803D', color:'#fff',
                              border:'none', borderRadius:6, fontSize:11, cursor:'pointer',
                              fontWeight:600 }}>✅ Approve</button>
                          <button onClick={() => approveHIL(item.id, 'rejected')}
                            style={{ padding:'6px 14px', background:'#fff', color:'#DC2626',
                              border:'1px solid #DC2626', borderRadius:6, fontSize:11,
                              cursor:'pointer' }}>❌ Reject</button>
                          <button onClick={() => setOpenHil(openHil === item.id ? null : item.id)}
                            style={{ padding:'6px 12px', background:'#fff', color:'#185FA5',
                            border:'1px solid #185FA5', borderRadius:6, fontSize:11,
                            cursor:'pointer' }}>👁 {openHil === item.id ? 'Hide' : 'View'} Details</button>
                        </div>
                      ) : (
                        <div style={{ fontSize:11, fontWeight:600,
                          color: item.status==='approved' ? '#15803D' : '#DC2626' }}>
                          {item.status === 'approved' ? '✅ Approved' : '❌ Rejected'}
                          {item.responded_at && ` · ${new Date(item.responded_at).toLocaleString()}`}
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              ))
            )}
          </div>
        )}

        {/* ── COMMUNICATIONS ── */}
        {!loading && view === 'comms' && (
          <div style={{ display:'grid', gridTemplateColumns:'1fr 1fr', gap:16 }}>
            {/* Recent comms */}
            <div>
              <div style={{ fontSize:10, fontWeight:700, color:'#6B7280',
                textTransform:'uppercase', letterSpacing:'0.06em', marginBottom:10 }}>
                Recent Messages
              </div>
              {comms.length === 0 ? (
                <div style={{ ...card, textAlign:'center', padding:'30px', color:'#9CA3AF' }}>
                  No messages yet
                </div>
              ) : (
                comms.map((c, i) => (
                  <div key={i} style={{ ...card, marginBottom:8 }}>
                    <div style={{ display:'flex', gap:8, alignItems:'center', marginBottom:4 }}>
                      <span style={{ fontSize:11, fontWeight:600, color:'#185FA5' }}>{c.from_agent}</span>
                      <span style={{ fontSize:10, color:'#9CA3AF' }}>→</span>
                      <span style={{ fontSize:11, fontWeight:600, color:'#374151' }}>{c.to_agent}</span>
                      <span style={{ fontSize:10, color:'#9CA3AF', marginLeft:'auto' }}>
                        {new Date(c.created_at).toLocaleTimeString()}
                      </span>
                    </div>
                    <div style={{ fontSize:11, color:'#374151' }}>{c.message}</div>
                  </div>
                ))
              )}
            </div>

            {/* Chat with agent */}
            <div>
              <div style={{ fontSize:10, fontWeight:700, color:'#6B7280',
                textTransform:'uppercase', letterSpacing:'0.06em', marginBottom:10 }}>
                Chat with Agent
              </div>
              <div style={{ ...card }}>
                {!chatAgent ? (
                  <div>
                    <div style={{ fontSize:12, color:'#6B7280', marginBottom:12 }}>
                      Select an agent to chat:
                    </div>
                    <div style={{ display:'flex', gap:6, flexWrap:'wrap' }}>
                      {agents.map(a => (
                        <button key={a.id} onClick={() => { setChatAgent(a); setChatHistory([]) }}
                          style={{ fontSize:11, padding:'5px 12px', borderRadius:20,
                            border:'1px solid #E5E7EB', background:'#F9FAFB',
                            cursor:'pointer' }}>
                          {a.emoji} {a.name}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div>
                    <div style={{ display:'flex', alignItems:'center', gap:8, marginBottom:8 }}>
                      <span style={{ fontSize:20 }}>{chatAgent.emoji}</span>
                      <div>
                        <div style={{ fontSize:12, fontWeight:700 }}>{chatAgent.name}</div>
                        <div style={{ fontSize:10, color:'#6B7280' }}>{chatAgent.role}</div>
                      </div>
                      <button onClick={() => setChatAgent(null)}
                        style={{ marginLeft:'auto', fontSize:10, padding:'2px 8px',
                          border:'1px solid #E5E7EB', borderRadius:4, background:'#fff',
                          cursor:'pointer', color:'#9CA3AF' }}>← Back</button>
                    </div>
                    {/* Schema selector */}
                    <div style={{ display:'flex', alignItems:'center', gap:6, marginBottom:10,
                      padding:'6px 8px', background:'#F0F9FF', borderRadius:6,
                      border:'1px solid #BFDBFE' }}>
                      <span style={{ fontSize:10, color:'#185FA5', fontWeight:600 }}>🗄️ Schema:</span>
                      <select value={chatConnector} onChange={e => setChatConnector(e.target.value)}
                        style={{ fontSize:11, padding:'2px 6px', border:'1px solid #BFDBFE',
                          borderRadius:4, background:'#fff', flex:1, cursor:'pointer' }}>
                        <option value="">No schema selected</option>
                        {connectors.map(c => (
                          <option key={c.id} value={c.id}>{c.name} ({c.source_schema || c.database_name})</option>
                        ))}
                      </select>
                      <span style={{ fontSize:9, color:'#9CA3AF' }}>
                        {chatConnector ? 'Agent will query this schema' : 'Select to give agent data access'}
                      </span>
                    </div>
                    <div style={{ height:250, overflowY:'auto', marginBottom:10, fontSize:13,
                      border:'1px solid #E5E7EB', borderRadius:6, padding:10 }}>
                      {chatHistory.length === 0 && (
                        <div style={{ fontSize:11, color:'#9CA3AF', fontStyle:'italic' }}>
                          {chatAgent.personality}
                        </div>
                      )}
                      {chatHistory.map((m, i) => (
                        <div key={i} style={{ marginBottom:8,
                          textAlign: m.role==='user' ? 'right' : 'left' }}>
                          <div style={{ display:'inline-block', maxWidth:'85%',
                            padding:'6px 10px', borderRadius:8,
                            background: m.role==='user' ? '#185FA5' : '#F3F4F6',
                            color: m.role==='user' ? '#fff' : '#374151', fontSize:13, whiteSpace:'pre-wrap', textAlign:'left' }}>
                            {m.role === 'assistant' && (
                              <div style={{ fontSize:9, fontWeight:700,
                                marginBottom:2, opacity:0.7 }}>{m.agent}</div>
                            )}
                            {m.content}
                          </div>
                        </div>
                      ))}
                      {chatLoading && (
                        <div style={{ fontSize:11, color:'#9CA3AF', fontStyle:'italic' }}>
                          {chatAgent.name} is typing...
                        </div>
                      )}
                    </div>
                    <div style={{ display:'flex', gap:6 }}>
                      <input value={chatMsg} onChange={e => setChatMsg(e.target.value)}
                        onKeyDown={e => e.key==='Enter' && sendChat()}
                        placeholder={`Message ${chatAgent.name}...`}
                        style={{ flex:1, padding:'7px 10px', fontSize:11,
                          border:'1px solid #D1D5DB', borderRadius:6 }} />
                      <button onClick={sendChat} disabled={chatLoading}
                        style={{ padding:'7px 14px', background:'#185FA5', color:'#fff',
                          border:'none', borderRadius:6, fontSize:11, cursor:'pointer',
                          fontWeight:600 }}>Send</button>
                      {engineKey(chatAgent, rosterKeys) && (
                        <button onClick={assignTask} disabled={!chatMsg.trim()}
                          title="Give this agent a task to carry out (not just a chat reply)"
                          style={{ padding:'7px 12px', background:'#fff', color:'#185FA5',
                            border:'1px solid #185FA5', borderRadius:6, fontSize:11, cursor:'pointer',
                            fontWeight:600, whiteSpace:'nowrap' }}>▶ Assign task</button>
                      )}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </div>
        )}

        {/* ── TIMELINE ── */}
        {!loading && view === 'timeline' && (
          <div>
            <div style={{ fontSize:10, fontWeight:700, color:'#6B7280',
              textTransform:'uppercase', letterSpacing:'0.06em', marginBottom:12 }}>
              Today's Activity Timeline
            </div>
            {tasks.length === 0 ? (
              <div style={{ ...card, textAlign:'center', padding:'40px', color:'#9CA3AF' }}>
                No activity today yet
              </div>
            ) : (
              <div style={{ position:'relative', paddingLeft:24 }}>
                <div style={{ position:'absolute', left:8, top:0, bottom:0,
                  width:2, background:'#E5E7EB' }} />
                {tasks.map((t, i) => (
                  <div key={i} style={{ position:'relative', marginBottom:16 }}>
                    <div style={{ position:'absolute', left:-20, top:4,
                      width:10, height:10, borderRadius:'50%',
                      background: t.status==='done' ? '#16A34A' : t.status==='failed' ? '#DC2626' : '#CA8A04',
                      border:'2px solid #fff', boxShadow:'0 0 0 2px #E5E7EB' }} />
                    <div style={{ ...card, marginLeft:8 }}>
                      <div style={{ display:'flex', justifyContent:'space-between',
                        alignItems:'center', marginBottom:4 }}>
                        <span style={{ fontSize:11, fontWeight:700, color:'#374151' }}>
                          {t.agent_name} — {t.task_type}
                        </span>
                        <span style={{ fontSize:10, color:'#9CA3AF' }}>
                          {new Date(t.created_at).toLocaleTimeString()}
                        </span>
                      </div>
                      <div style={{ fontSize:11, color:'#6B7280' }}>{t.description}</div>
                      {t.hil_required && (
                        <div style={{ fontSize:10, marginTop:4,
                          color: t.hil_approved ? '#15803D' : '#D97706' }}>
                          {t.hil_approved ? '✅ HIL Approved' : '⏳ Awaiting HIL Approval'}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

      </PageBody>
    </>
  )
}

function AgentCard({ agent, onChat }) {
  const sc = STATUS_COLORS[agent.status] || STATUS_COLORS.online

  return (
    <div style={{ border:'1px solid #E5E7EB', borderRadius:10, padding:'14px',
      background:'#fff', display:'flex', flexDirection:'column', gap:8 }}>
      {/* Header */}
      <div style={{ display:'flex', alignItems:'center', gap:10 }}>
        <div style={{ fontSize:28 }}>{agent.emoji}</div>
        <div style={{ flex:1 }}>
          <div style={{ fontSize:12, fontWeight:700, color:'#111' }}>{agent.name}</div>
          <div style={{ fontSize:10, color:'#6B7280' }}>{agent.role}</div>
        </div>
        <div style={{ display:'flex', alignItems:'center', gap:4,
          padding:'2px 8px', borderRadius:20, background: sc.bg }}>
          <div style={{ width:6, height:6, borderRadius:'50%', background: sc.dot }} />
          <span style={{ fontSize:9, fontWeight:700, color: sc.text,
            textTransform:'uppercase' }}>{agent.status}</span>
        </div>
      </div>

      {/* Current task */}
      <div style={{ fontSize:11, color:'#6B7280', fontStyle:'italic', minHeight:16 }}>
        {agent.current_task || 'Waiting for tasks...'}
      </div>

      {/* Stats */}
      <div style={{ display:'flex', gap:12 }}>
        <div style={{ textAlign:'center' }}>
          <div style={{ fontSize:16, fontWeight:700, color:'#185FA5' }}>
            {agent.tasks_today || 0}
          </div>
          <div style={{ fontSize:9, color:'#9CA3AF', textTransform:'uppercase' }}>Today</div>
        </div>
        <div style={{ textAlign:'center' }}>
          <div style={{ fontSize:16, fontWeight:700, color:'#374151' }}>
            {agent.tasks_total || 0}
          </div>
          <div style={{ fontSize:9, color:'#9CA3AF', textTransform:'uppercase' }}>Total</div>
        </div>
        <div style={{ marginLeft:'auto' }}>
          <div style={{ fontSize:10, color:'#9CA3AF' }}>
            {agent.last_active ? new Date(agent.last_active).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'}) : '--'}
          </div>
          <div style={{ fontSize:9, color:'#9CA3AF', textTransform:'uppercase' }}>Last active</div>
        </div>
      </div>

      {/* Capabilities */}
      <div style={{ display:'flex', gap:4, flexWrap:'wrap' }}>
        {(agent.capabilities || []).slice(0, 3).map((cap, i) => (
          <span key={i} style={{ fontSize:9, padding:'2px 6px', borderRadius:8,
            background:'#F3F4F6', color:'#6B7280' }}>
            {cap.replace(/_/g, ' ')}
          </span>
        ))}
        {(agent.capabilities || []).length > 3 && (
          <span style={{ fontSize:9, padding:'2px 6px', borderRadius:8,
            background:'#F3F4F6', color:'#9CA3AF' }}>
            +{agent.capabilities.length - 3} more
          </span>
        )}
      </div>

      {/* Actions */}
      <button onClick={onChat}
        style={{ padding:'6px', background:'#EBF4FF', color:'#185FA5',
          border:'1px solid #BFDBFE', borderRadius:6, fontSize:11,
          cursor:'pointer', fontWeight:600 }}>
        💬 Chat with {agent.name.split(' ')[0]}
      </button>
    </div>
  )
}
