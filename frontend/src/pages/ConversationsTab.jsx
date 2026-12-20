import { useCallback, useEffect, useState } from 'react'
import api from '../api/api'

// Data Governance → 💬 Conversations (admins): every chat with the department assistants, and where they fall short.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const input = { fontSize: 12, padding: '6px 8px', border: '1px solid #D1D5DB', borderRadius: 6 }
const btn = { fontSize: 12, padding: '6px 12px', background: '#185FA5', color: '#fff', border: 'none', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'
const OUTCOME = {
  answered: { icon: '✅', text: 'Answered', fg: '#15803D' }, refused: { icon: '🚫', text: 'Refused', fg: '#B45309' },
  no_documents: { icon: '📄', text: 'No documents', fg: '#7C3AED' }, error: { icon: '⚠️', text: "Couldn't answer", fg: '#B91C1C' },
}
const CHANNEL = { web: '🌐 Web', try: '🧪 Try it', telegram: '✈️ Telegram', whatsapp: '🟢 WhatsApp' }
const when = (iso) => new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })

function Tile({ value, text, color = '#111827' }) {
  return (
    <div style={{ ...card, padding: '10px 14px', minWidth: 130 }}>
      <div style={{ fontSize: 24, fontWeight: 800, color }}>{value ?? '—'}</div>
      <div style={{ fontSize: 11, color: '#6B7280' }}>{text}</div>
    </div>
  )
}

function ChatRow({ c }) {
  const [open, setOpen] = useState(false)
  const o = OUTCOME[c.outcome] || OUTCOME.answered
  return (
    <div style={{ borderTop: '1px solid #F3F4F6', padding: '8px 4px', fontSize: 12 }}>
      <div style={{ display: 'flex', gap: 10, cursor: 'pointer', alignItems: 'baseline' }} onClick={() => setOpen(!open)}>
        <span style={{ color: '#9CA3AF', whiteSpace: 'nowrap', width: 120, flexShrink: 0 }}>{when(c.at)}</span>
        <span style={{ width: 150, flexShrink: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={c.user_email || c.user_key}>{c.user_email || c.user_key}</span>
        <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, background: '#EFF6FF', color: '#1D4ED8', whiteSpace: 'nowrap' }}>{c.department_name || '—'}</span>
        <span style={{ flex: 1, color: c.superseded ? '#9CA3AF' : undefined }}>{c.question}
          {c.superseded && <span title="The person edited this question; the edited version replaced it" style={{ fontSize: 10, marginLeft: 6, color: '#6B7280' }}>✏️ edited away</span>}
          {c.edited_from && <span title="An edited version of an earlier question" style={{ fontSize: 10, marginLeft: 6, color: '#185FA5' }}>✏️ edited</span>}
          {c.routed_from && <span title="Asked in another department and answered here" style={{ fontSize: 10, marginLeft: 6, color: '#7C3AED' }}>↪ from {c.routed_from}</span>}
        </span>
        <span style={{ color: o.fg, fontWeight: 600, whiteSpace: 'nowrap' }}>{o.icon} {o.text}{c.belongs_to ? ` → ${c.belongs_to}` : ''}</span>
        <span style={{ color: '#9CA3AF', whiteSpace: 'nowrap', width: 48, textAlign: 'right' }}>{c.seconds != null ? `${Math.round(c.seconds)}s` : ''}</span>
      </div>
      {open && (
        <div style={{ margin: '8px 0 4px 130px', padding: '8px 10px', background: '#F9FAFB', borderRadius: 8 }}>
          <div style={{ color: '#6B7280', fontSize: 11, marginBottom: 4 }}>{CHANNEL[c.channel] || c.channel}{c.rewritten ? ` · understood as “${c.rewritten}”` : ''}{(c.terms_used || []).length ? ` · meaning used: ${c.terms_used.join(', ')}` : ''}</div>
          <div style={{ whiteSpace: 'pre-wrap' }}>🤖 {c.answer || '(no answer)'}</div>
          {(c.sources || []).length > 0 && <div style={{ fontSize: 11, color: '#4B5563', marginTop: 4 }}>📄 {c.sources.map(s => `[${s.n}] ${s.title}`).join(' · ')}</div>}
          {c.sql && <pre style={{ background: '#0F172A', color: '#E2E8F0', padding: 8, borderRadius: 6, whiteSpace: 'pre-wrap', fontSize: 11, marginTop: 6 }}>{c.sql}</pre>}
        </div>
      )}
    </div>
  )
}

export default function ConversationsTab() {
  const [days, setDays] = useState(30)
  const [ins, setIns] = useState(null)
  const [depts, setDepts] = useState([])
  const [f, setF] = useState({ department_id: '', outcome: '', channel: '', person: '', q: '' })
  const [list, setList] = useState({ total: 0, items: [] })
  const [page, setPage] = useState(0)
  const [keep, setKeep] = useState('')
  const [msg, setMsg] = useState('')
  const PAGE = 50

  const loadInsights = useCallback(() => api.get(`/departments/history/insights?days=${days}`)
    .then(r => { setIns(r.data); setKeep(String(r.data.retention_days)) }).catch(e => setMsg('⚠ ' + err(e))), [days])
  const loadList = useCallback(() => {
    const qs = new URLSearchParams({ days, limit: PAGE, offset: page * PAGE })
    Object.entries(f).forEach(([k, v]) => v && qs.set(k, v))
    api.get('/departments/history?' + qs).then(r => setList(r.data)).catch(e => setMsg('⚠ ' + err(e)))
  }, [days, f, page])

  useEffect(() => { api.get('/departments').then(r => setDepts(r.data.departments || [])).catch(() => {}) }, [])
  useEffect(() => { loadInsights() }, [loadInsights])
  useEffect(() => { loadList() }, [loadList])

  const saveKeep = async () => {
    setMsg('')
    try {
      const { data } = await api.put('/departments/history/settings', { retention_days: Number(keep) })
      setMsg(data.retention_days ? `✓ Chats are now kept ${data.retention_days} days; older ones were deleted.`
        : '✓ Chats are now kept until you delete them.'); loadInsights(); loadList()
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const filter = (patch) => { setPage(0); setF({ ...f, ...patch }) }
  const t = ins?.totals || {}

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={{ ...card, display: 'flex', gap: 12, alignItems: 'center', flexWrap: 'wrap' }}>
        <div style={{ fontSize: 13 }}>
          Every question to the department assistants (web, Try it, Telegram, WhatsApp). Sensitive values are masked before saving; result rows aren't saved.
        </div>
        <select style={{ ...input, marginLeft: 'auto' }} value={days} onChange={e => { setPage(0); setDays(Number(e.target.value)) }}>
          {[1, 7, 30, 90, 365].map(d => <option key={d} value={d}>Last {d === 1 ? 'day' : `${d} days`}</option>)}
        </select>
        <span style={{ fontSize: 12, color: '#374151' }}>Keep chats</span>
        <select style={input} value={keep} onChange={e => setKeep(e.target.value)}>
          {[['0', 'Forever (to improve accuracy)'], ['365', '1 year'], ['730', '2 years'], ['1825', '5 years'], ['2555', '7 years'],
            ['180', '6 months'], ['90', '90 days']].map(([v, t]) => <option key={v} value={v}>{t}</option>)}
          {keep && !['0', '365', '730', '1825', '2555', '180', '90'].includes(keep) && <option value={keep}>{keep} days</option>}
        </select>
        <button style={btn} disabled={keep === '' || Number(keep) === ins?.retention_days} onClick={saveKeep}>Save</button>
        {msg && <div style={{ width: '100%', fontSize: 12, color: msg.startsWith('⚠') ? '#B91C1C' : '#15803D' }}>{msg}</div>}
      </div>

      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <Tile value={t.chats} text="questions" />
        <Tile value={t.people} text="people" />
        <Tile value={t.refused} text="refused (other department)" color="#B45309" />
        <Tile value={t.unanswered} text="couldn't answer" color="#B91C1C" />
        <Tile value={t.edited} text="questions rephrased" color="#185FA5" />
      </div>

      {ins && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(360px, 1fr))', gap: 14 }}>
          <div style={{ ...card, gridColumn: '1 / -1', overflowX: 'auto' }}>
            <div style={label}>By department</div>
            {ins.departments.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No chats in this period.</div> : (
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                <thead><tr style={{ color: '#6B7280', textAlign: 'left' }}>{['Department', 'Questions', 'Answered', 'Refused', "Couldn't", 'Routed in', 'Avg time', 'People'].map(h => <th key={h} style={{ padding: '4px 6px', fontWeight: 600 }}>{h}</th>)}</tr></thead>
                <tbody>{ins.departments.map(d => (
                  <tr key={d.department_name || 'x'} style={{ borderTop: '1px solid #F3F4F6' }}>
                    <td style={{ padding: '5px 6px', fontWeight: 600 }}>{d.department_name || '—'}</td>
                    <td style={{ padding: '5px 6px' }}>{d.chats}</td>
                    <td style={{ padding: '5px 6px', color: '#15803D' }}>{d.answered}</td>
                    <td style={{ padding: '5px 6px', color: '#B45309' }}>{d.refused}</td>
                    <td style={{ padding: '5px 6px', color: '#B91C1C' }}>{d.unanswered}</td>
                    <td style={{ padding: '5px 6px', color: '#7C3AED' }}>{d.routed_in || 0}</td>
                    <td style={{ padding: '5px 6px' }}>{d.avg_seconds != null ? `${d.avg_seconds}s` : '—'}</td>
                    <td style={{ padding: '5px 6px' }}>{d.people}</td>
                  </tr>
                ))}</tbody>
              </table>
            )}
          </div>

          <div style={card}>
            <div style={label}>🔎 Gaps: most-refused questions</div>
            <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 6 }}>Many refusals to the same team mean people are in the wrong department, or this department needs that data or document.</div>
            {ins.refused.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No refusals.</div> : ins.refused.map((r, i) => (
              <div key={i} style={{ borderTop: '1px solid #F3F4F6', padding: '6px 0', fontSize: 12 }}>
                <b>{r.department_name}</b> refused <b>{r.n}</b> → {r.belongs_to ? <>pointed to <b>{r.belongs_to}</b></> : 'not a business question'}
                <div style={{ color: '#6B7280', fontSize: 11 }}>{(r.examples || []).map(e => `“${e}”`).join('  ·  ')}</div>
              </div>
            ))}
          </div>

          <div style={card}>
            <div style={label}>Couldn't answer</div>
            <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 6 }}>📄 = no policy documents yet (upload them); ⚠️ = the data didn't answer it (missing table, or the AI struggled).</div>
            {ins.unanswered.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>Nothing unanswered.</div> : ins.unanswered.map((u, i) => (
              <div key={i} style={{ borderTop: '1px solid #F3F4F6', padding: '6px 0', fontSize: 12 }}>
                {(OUTCOME[u.outcome] || {}).icon} <b>{u.department_name}</b>: {u.question}
                <span style={{ color: '#9CA3AF' }}> · {when(u.at)}</span>
              </div>
            ))}
          </div>

          <div style={card}>
            <div style={label}>✏️ Questions people rephrased</div>
            <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 6 }}>People edit a question when the first answer missed. Compare the two to see what the assistant misread; a glossary term or document often fixes it.</div>
            {(ins.rephrased || []).length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No edited questions.</div> : ins.rephrased.map((r, i) => (
              <div key={i} style={{ borderTop: '1px solid #F3F4F6', padding: '6px 0', fontSize: 12 }}>
                <b>{r.department_name}</b>: <span style={{ color: '#9CA3AF', textDecoration: 'line-through' }}>{r.original}</span>
                <span style={{ color: '#6B7280' }}> ({(OUTCOME[r.original_outcome] || {}).text || r.original_outcome})</span>
                <div>→ {r.edited} <span style={{ color: '#6B7280' }}>({(OUTCOME[r.edited_outcome] || {}).text || r.edited_outcome})</span></div>
              </div>
            ))}
          </div>

          <div style={card}>
            <div style={label}>Slowest answers</div>
            {ins.slowest.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>—</div> : ins.slowest.map((s, i) => (
              <div key={i} style={{ borderTop: '1px solid #F3F4F6', padding: '6px 0', fontSize: 12, display: 'flex', gap: 8 }}>
                <span style={{ width: 44, color: '#B45309', fontWeight: 700 }}>{Math.round(s.seconds)}s</span>
                <span><b>{s.department_name}</b>: {s.question}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      <div style={card}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 6 }}>
          <div style={{ ...label, marginBottom: 0 }}>All chats ({list.total})</div>
          <select style={{ ...input, marginLeft: 'auto' }} value={f.department_id} onChange={e => filter({ department_id: e.target.value })}>
            <option value="">All departments</option>
            {depts.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
          <select style={input} value={f.outcome} onChange={e => filter({ outcome: e.target.value })}>
            <option value="">Any result</option>
            {Object.entries(OUTCOME).map(([k, o]) => <option key={k} value={k}>{o.icon} {o.text}</option>)}
          </select>
          <select style={input} value={f.channel} onChange={e => filter({ channel: e.target.value })}>
            <option value="">All channels</option>
            {Object.entries(CHANNEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <input style={{ ...input, width: 150 }} placeholder="Person" value={f.person} onChange={e => filter({ person: e.target.value })} />
          <input style={{ ...input, width: 180 }} placeholder="Search questions/answers" value={f.q} onChange={e => filter({ q: e.target.value })} />
        </div>
        {list.items.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF', padding: '8px 0' }}>No chats match.</div>
          : list.items.map(c => <ChatRow key={c.id} c={c} />)}
        {list.total > PAGE && (
          <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end', marginTop: 8, fontSize: 12, alignItems: 'center' }}>
            <button style={{ ...btn, background: '#fff', color: '#185FA5', border: '1px solid #185FA5' }} disabled={page === 0} onClick={() => setPage(page - 1)}>‹ Newer</button>
            <span>{page * PAGE + 1}–{Math.min((page + 1) * PAGE, list.total)} of {list.total}</span>
            <button style={{ ...btn, background: '#fff', color: '#185FA5', border: '1px solid #185FA5' }} disabled={(page + 1) * PAGE >= list.total} onClick={() => setPage(page + 1)}>Older ›</button>
          </div>
        )}
      </div>
    </div>
  )
}
