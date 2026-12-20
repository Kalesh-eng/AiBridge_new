import { Fragment, useCallback, useEffect, useState } from 'react'
import { LineChart, Line, BarChart, Bar, XAxis, YAxis, Tooltip, Legend, CartesianGrid, ResponsiveContainer } from 'recharts'
import { PageHeader, PageBody } from '../components/Layout'
import api from '../api/api'

// 📡 AI Observability (admins): how the AI assistants are used, how well they answer, what they cost,
// what the guardrails stopped, and alerts when something drifts.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const input = { fontSize: 12, padding: '6px 8px', border: '1px solid #D1D5DB', borderRadius: 6 }
const btn = (bg = '#185FA5', fg = '#fff', border = 'none') => ({ fontSize: 12, padding: '7px 14px', background: bg, color: fg, border, borderRadius: 6, cursor: 'pointer', fontWeight: 600 })
const th = { textAlign: 'left', padding: '6px 8px', fontWeight: 600, color: '#6B7280', fontSize: 11, whiteSpace: 'nowrap' }
const td = { padding: '6px 8px', borderTop: '1px solid #F3F4F6', fontSize: 12, verticalAlign: 'top' }
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'
const when = (iso) => iso ? new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '—'
const usd = (v) => v == null ? '—' : v === 0 ? '$0' : v < 0.01 ? `$${Number(v).toFixed(5)}` : `$${Number(v).toFixed(2)}`
const num = (v) => v == null ? '—' : Number(v).toLocaleString()
const pct = (v) => v == null ? '—' : `${v}%`
const OUTCOME = { answered: '✅ Answered', refused: '🚫 Refused', no_documents: '📄 No documents', error: "⚠️ Couldn't answer" }
const GUARD = {
  scope_blocked: { icon: '🧱', text: 'Blocked by department limits', hint: 'SQL that tried to read outside the department' },
  unsafe_sql: { icon: '⛔', text: 'Blocked by safety check', hint: 'Writes, system tables, risky functions' },
  pii_masked: { icon: '🙈', text: 'Sensitive values masked', hint: 'PAN, Aadhaar, cards, phones… in questions' },
}

function Tile({ value, text, sub, color = '#111827' }) {
  return (
    <div style={{ ...card, padding: '10px 14px', minWidth: 130, flex: '1 1 130px' }}>
      <div style={{ fontSize: 22, fontWeight: 800, color }}>{value ?? '—'}</div>
      <div style={{ fontSize: 11, color: '#6B7280' }}>{text}</div>
      {sub && <div style={{ fontSize: 10, color: '#9CA3AF', marginTop: 2 }}>{sub}</div>}
    </div>
  )
}

function useData(path, days, deps = []) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const load = useCallback(() => {
    setError('')
    api.get(`${path}${path.includes('?') ? '&' : '?'}days=${days}`).then(r => setData(r.data)).catch(e => setError(err(e)))
  }, [path, days, ...deps]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { load() }, [load])
  return [data, error, load]
}

// ─────────────────────────────────────────────────────── Overview
function Overview({ days, openTab }) {
  const [d, e] = useData('/observability/overview', days)
  if (e) return <div style={{ color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…</div>
  const t = d.tiles
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <Tile value={num(t.questions)} text="questions" sub={`${num(t.people)} people`} />
        <Tile value={pct(t.answer_rate)} text="answered" sub={`${num(t.refused)} refused · ${num(t.unanswered)} couldn't`} color="#15803D" />
        <Tile value={pct(t.satisfaction)} text="👍 satisfaction" sub={`${num(t.thumbs_up)} 👍 · ${num(t.thumbs_down)} 👎`} color={t.satisfaction != null && t.satisfaction < 70 ? '#B45309' : '#15803D'} />
        <Tile value={t.avg_seconds != null ? `${t.avg_seconds}s` : '—'} text="average answer" sub={`90% under ${t.p90_seconds ?? '—'}s`} />
        <Tile value={num(t.ai_calls)} text="AI calls" sub={`${num(t.ai_errors)} failed`} color={t.ai_errors ? '#B45309' : '#111827'} />
        <Tile value={usd(t.cost_usd)} text="AI cost" sub={`${num(t.tokens)} tokens`} />
        <Tile value={num(t.blocked)} text="blocked attempts" sub={<span style={{ cursor: 'pointer', color: '#185FA5' }} onClick={() => openTab('guardrails')}>see guardrails</span>} color={t.blocked ? '#B91C1C' : '#111827'} />
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 14 }}>
        <div style={card}>
          <div style={label}>Questions per day</div>
          {d.daily.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No questions in this period.</div> : (
            <ResponsiveContainer width="100%" height={220}>
              <BarChart data={d.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#F3F4F6" />
                <XAxis dataKey="day" tick={{ fontSize: 10 }} tickFormatter={v => v.slice(5)} />
                <YAxis tick={{ fontSize: 10 }} allowDecimals={false} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="answered" stackId="a" fill="#16A34A" name="Answered" />
                <Bar dataKey="refused" stackId="a" fill="#F59E0B" name="Refused" />
                <Bar dataKey="unanswered" stackId="a" fill="#DC2626" name="Couldn't answer" />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
        <div style={card}>
          <div style={label}>Speed and satisfaction per day</div>
          {d.daily.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>—</div> : (
            <ResponsiveContainer width="100%" height={220}>
              <LineChart data={d.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#F3F4F6" />
                <XAxis dataKey="day" tick={{ fontSize: 10 }} tickFormatter={v => v.slice(5)} />
                <YAxis yAxisId="s" tick={{ fontSize: 10 }} />
                <YAxis yAxisId="n" orientation="right" tick={{ fontSize: 10 }} allowDecimals={false} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Line yAxisId="s" type="monotone" dataKey="avg_seconds" stroke="#185FA5" name="Avg seconds" dot={false} />
                <Line yAxisId="n" type="monotone" dataKey="thumbs_up" stroke="#16A34A" name="👍" dot={false} />
                <Line yAxisId="n" type="monotone" dataKey="thumbs_down" stroke="#DC2626" name="👎" dot={false} />
                <Line yAxisId="n" type="monotone" dataKey="ai_errors" stroke="#F59E0B" name="AI errors" dot={false} />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>
      <div style={card}>
        <div style={label}>By department</div>
        {d.departments.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>—</div> : (
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>{['Department', 'Questions', 'Answered', 'Refused', "Couldn't", 'Avg time', '👍', '👎'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{d.departments.map(r => (
              <tr key={r.department_name || '—'}>
                <td style={{ ...td, fontWeight: 600 }}>{r.department_name || '—'}</td><td style={td}>{r.questions}</td>
                <td style={{ ...td, color: '#15803D' }}>{pct(r.answer_rate)}</td><td style={{ ...td, color: '#B45309' }}>{r.refused}</td>
                <td style={{ ...td, color: '#B91C1C' }}>{r.unanswered}</td><td style={td}>{r.avg_seconds != null ? `${r.avg_seconds}s` : '—'}</td>
                <td style={td}>{r.thumbs_up}</td><td style={td}>{r.thumbs_down}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Most-asked
function Questions({ days, showChats }) {
  const [d, e] = useData('/observability/questions?limit=50', days)
  const [open, setOpen] = useState(null)
  if (e) return <div style={{ color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…</div>
  const trend = (q) => q.trend == null ? <span style={{ color: '#7C3AED', fontSize: 10 }}>new</span>
    : <span style={{ color: q.trend > 0 ? '#15803D' : q.trend < 0 ? '#B91C1C' : '#6B7280', fontSize: 10 }}>{q.trend > 0 ? '▲' : q.trend < 0 ? '▼' : '='} {Math.abs(q.trend)}%</span>
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      {d.rising.length > 0 && (
        <div style={{ ...card, background: '#F5F3FF', borderColor: '#DDD6FE' }}>
          <div style={label}>📈 Rising this period</div>
          {d.rising.map((q, i) => <div key={i} style={{ fontSize: 12, padding: '3px 0' }}>“{q.question}” · asked <b>{q.asked}</b> times (was {q.previous}) {trend(q)}</div>)}
        </div>
      )}
      <div style={card}>
        <div style={label}>Most-asked questions ({d.distinct} different questions in the last {d.days} days)</div>
        <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 6 }}>Similar wordings are counted together; follow-ups count as what they were understood as. Trend compares with the previous {d.days} days.</div>
        {d.questions.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No questions yet.</div> : (
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <thead><tr>{['Question', 'Asked', 'People', 'Departments', 'Answered', '👍 / 👎', 'Avg time', 'Last asked', ''].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
            <tbody>{d.questions.map((q, i) => (
              <Fragment key={i}>
                <tr onClick={() => setOpen(open === i ? null : i)} style={{ cursor: 'pointer' }}>
                  <td style={{ ...td, maxWidth: 380 }}><b>{q.question}</b>{q.understood_as && q.understood_as !== q.question && <div style={{ fontSize: 10, color: '#6B7280' }}>understood as “{q.understood_as}”</div>}</td>
                  <td style={td}><b>{q.asked}</b> {trend(q)}</td>
                  <td style={td}>{q.people}</td>
                  <td style={td}>{Object.entries(q.departments).map(([k, v]) => <span key={k} style={{ fontSize: 10, background: '#EFF6FF', color: '#1D4ED8', borderRadius: 8, padding: '1px 6px', marginRight: 4, whiteSpace: 'nowrap' }}>{k} {v}</span>)}</td>
                  <td style={td}>
                    <div style={{ width: 70, height: 6, background: '#FEE2E2', borderRadius: 3 }}><div style={{ width: `${q.answer_rate}%`, height: 6, background: '#16A34A', borderRadius: 3 }} /></div>
                    <span style={{ fontSize: 10, color: '#6B7280' }}>{q.answer_rate}%{q.refused ? ` · ${q.refused} refused` : ''}{q.unanswered ? ` · ${q.unanswered} couldn't` : ''}</span>
                  </td>
                  <td style={td}>{q.thumbs_up} / {q.thumbs_down}</td>
                  <td style={td}>{q.avg_seconds != null ? `${q.avg_seconds}s` : '—'}</td>
                  <td style={{ ...td, whiteSpace: 'nowrap' }}>{when(q.last_asked)}</td>
                  <td style={td}><span style={{ color: '#185FA5', fontSize: 11 }}>{open === i ? '▾' : '▸'}</span></td>
                </tr>
                {open === i && (
                  <tr><td colSpan={9} style={{ ...td, background: '#F9FAFB' }}>
                    <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 4 }}>Asked as:</div>
                    {q.phrasings.map(p => <div key={p} style={{ fontSize: 12 }}>· “{p}”</div>)}
                    <button style={{ ...btn('#fff', '#185FA5', '1px solid #185FA5'), marginTop: 6 }} onClick={() => showChats(q.phrasings[0])}>See these chats and their traces</button>
                  </td></tr>
                )}
              </Fragment>
            ))}</tbody>
          </table>
        )}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Quality
function Quality({ days, openTrace }) {
  const [d, e] = useData('/observability/quality', days)
  if (e) return <div style={{ color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…</div>
  const t = d.last_test
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 14 }}>
      <div style={card}>
        <div style={label}>👍 satisfaction by department</div>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr>{['Department', 'Questions', '👍', '👎', 'Satisfaction'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{d.departments.map(r => (
            <tr key={r.department_name || '—'}><td style={{ ...td, fontWeight: 600 }}>{r.department_name || '—'}</td><td style={td}>{r.questions}</td>
              <td style={td}>{r.thumbs_up}</td><td style={td}>{r.thumbs_down}</td>
              <td style={{ ...td, color: r.satisfaction == null ? '#9CA3AF' : r.satisfaction < 70 ? '#B91C1C' : '#15803D', fontWeight: 600 }}>{r.satisfaction == null ? 'no ratings' : `${r.satisfaction}%`}</td></tr>
          ))}</tbody>
        </table>
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>People rate answers with 👍/👎 in 💬 Ask AIBridge.</div>
      </div>
      <div style={card}>
        <div style={label}>🧪 Last Department Test</div>
        {!t ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>Not run yet: Data Governance → 🧪 Department Test.</div> : (
          <div>
            <div style={{ fontSize: 28, fontWeight: 800 }}>{t.score?.PASS ?? 0}<span style={{ fontSize: 14, color: '#6B7280' }}> / {t.score?.total ?? 0} passed</span></div>
            <div style={{ fontSize: 11, color: '#6B7280' }}>{(t.businesses || []).join(', ')} · {when(t.started_at)}</div>
            {Object.entries(t.score?.businesses || {}).map(([b, s]) => (
              <div key={b} style={{ fontSize: 12, marginTop: 4 }}><b>{b}</b>: data {s.answers_right}/{s.answers}{s.policies ? ` · policies ${s.policies_right}/${s.policies}` : ''} · stayed in lane {s.stayed_in_lane}/{s.refusals}</div>
            ))}
          </div>
        )}
      </div>
      <div style={{ ...card, gridColumn: '1 / -1' }}>
        <div style={label}>👎 Answers people marked wrong</div>
        {d.thumbs_down.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>None in this period.</div> : d.thumbs_down.map(r => (
          <div key={r.id} style={{ borderTop: '1px solid #F3F4F6', padding: '8px 0', fontSize: 12 }}>
            <div><b>{r.department_name}</b> · {r.person} · {when(r.at)} <span style={{ color: '#185FA5', cursor: 'pointer', marginLeft: 8 }} onClick={() => openTrace(r.id)}>trace ›</span></div>
            <div style={{ marginTop: 2 }}>🧑 {r.question}</div>
            <div style={{ color: '#4B5563' }}>🤖 {(r.answer || '').slice(0, 300)}</div>
            {r.feedback_note && <div style={{ color: '#B91C1C', marginTop: 2 }}>💬 “{r.feedback_note}”</div>}
          </div>
        ))}
      </div>
      <div style={{ ...card, gridColumn: '1 / -1' }}>
        <div style={label}>✏️ Questions people rephrased</div>
        {(d.rephrased || []).length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>None in this period.</div> : d.rephrased.map((r, i) => (
          <div key={i} style={{ borderTop: '1px solid #F3F4F6', padding: '6px 0', fontSize: 12 }}>
            <b>{r.department_name}</b>: <span style={{ color: '#9CA3AF', textDecoration: 'line-through' }}>{r.original}</span> ({OUTCOME[r.original_outcome] || r.original_outcome}) → {r.edited} ({OUTCOME[r.edited_outcome] || r.edited_outcome})
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Traces
function TraceView({ id, onClose }) {
  const [d, setD] = useState(null)
  const [e, setE] = useState('')
  useEffect(() => { setD(null); api.get(`/observability/trace/${id}`).then(r => setD(r.data)).catch(x => setE(err(x))) }, [id])
  if (e) return <div style={{ ...card, color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ ...card, fontSize: 12, color: '#9CA3AF' }}>Loading trace…</div>
  const c = d.chat
  const starts = d.calls.map(x => new Date(x.at).getTime() - (x.ms || 0))
  const t0 = starts.length ? Math.min(...starts) : 0
  const t1 = d.calls.length ? Math.max(...d.calls.map(x => new Date(x.at).getTime())) : 1
  const span = Math.max(t1 - t0, 1)
  return (
    <div style={{ ...card, borderColor: '#BFDBFE' }}>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
        <div style={label}>Trace · {when(c.at)} · {c.department_name} · {c.user_email || c.user_key}</div>
        <span style={{ marginLeft: 'auto', cursor: 'pointer', color: '#6B7280', fontSize: 12 }} onClick={onClose}>✕ close</span>
      </div>
      <div style={{ fontSize: 13 }}>🧑 <b>{c.question}</b></div>
      {c.rewritten && <div style={{ fontSize: 11, color: '#6B7280', fontStyle: 'italic' }}>Understood as “{c.rewritten}”</div>}
      <div style={{ fontSize: 12, color: '#374151', marginTop: 4 }}>🤖 {(c.answer || '').slice(0, 400)}</div>
      <div style={{ display: 'flex', gap: 14, fontSize: 12, margin: '10px 0', flexWrap: 'wrap' }}>
        <span>{OUTCOME[c.outcome] || c.outcome}</span><span>⏱ {c.seconds}s end to end</span>
        <span>{d.totals.ai_calls} AI calls · {(d.totals.ai_ms / 1000).toFixed(1)}s in the model</span>
        <span>{num(d.totals.tokens)} tokens · {usd(d.totals.cost_usd)}</span>
        {d.totals.errors > 0 && <span style={{ color: '#B91C1C' }}>{d.totals.errors} failed calls</span>}
        {c.feedback && <span>{c.feedback > 0 ? '👍' : '👎'} {c.feedback_note ? `“${c.feedback_note}”` : ''}</span>}
      </div>
      <div style={label}>Steps</div>
      {d.calls.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No AI calls recorded for this answer (it was saved before tracing was switched on).</div> : d.calls.map((x, i) => {
        const left = ((new Date(x.at).getTime() - (x.ms || 0) - t0) / span) * 100
        const width = Math.max(((x.ms || 0) / span) * 100, 0.8)
        return (
          <div key={x.id} style={{ display: 'grid', gridTemplateColumns: '220px 1fr 140px', gap: 8, alignItems: 'center', fontSize: 11, padding: '3px 0' }}>
            <div><b>{i + 1}. {x.agent}</b> <span style={{ color: '#6B7280' }}>{x.purpose}</span></div>
            <div style={{ position: 'relative', height: 12, background: '#F3F4F6', borderRadius: 3 }}>
              <div style={{ position: 'absolute', left: `${left}%`, width: `${width}%`, height: 12, borderRadius: 3, background: !x.ok ? '#DC2626' : x.chat_step ? '#7C3AED' : '#185FA5' }} title={`${x.ms} ms`} />
            </div>
            <div style={{ color: x.ok ? '#374151' : '#B91C1C' }}>{(x.ms / 1000).toFixed(1)}s{x.input_tokens != null ? ` · ${num((x.input_tokens || 0) + (x.output_tokens || 0))} tok` : ''}{x.ok ? '' : ` · ${x.error?.slice(0, 60)}`}</div>
          </div>
        )
      })}
      <div style={{ fontSize: 10, color: '#6B7280', marginTop: 4 }}>🟪 department assistant (gatekeeper, documents) · 🟦 data team agents · 🟥 failed. Only sizes are logged, never the prompts or answers.</div>
      {d.tasks.length > 0 && (<>
        <div style={{ ...label, marginTop: 12 }}>Agent tasks</div>
        {d.tasks.map(t => <div key={t.id} style={{ fontSize: 12 }}>· <b>{t.agent}</b> {t.kind}: {t.status}{t.error ? <span style={{ color: '#B91C1C' }}> — {t.error}</span> : ''}</div>)}
      </>)}
      {d.guards.length > 0 && (<>
        <div style={{ ...label, marginTop: 12 }}>Guardrails on this answer</div>
        {d.guards.map((g, i) => <div key={i} style={{ fontSize: 12 }}>{(GUARD[g.kind] || {}).icon || '🛡️'} {(GUARD[g.kind] || {}).text || g.kind}: <span style={{ color: '#6B7280' }}>{g.detail}</span></div>)}
      </>)}
      {c.sql && <pre style={{ background: '#0F172A', color: '#E2E8F0', padding: 10, borderRadius: 6, whiteSpace: 'pre-wrap', fontSize: 11, marginTop: 10 }}>{c.sql}</pre>}
    </div>
  )
}

function Traces({ days, search, setSearch, traceId, setTraceId }) {
  const [list, setList] = useState({ total: 0, items: [] })
  const [outcome, setOutcome] = useState('')
  useEffect(() => {
    const qs = new URLSearchParams({ days, limit: 50 })
    if (search) qs.set('q', search)
    if (outcome) qs.set('outcome', outcome)
    api.get('/departments/history?' + qs).then(r => setList(r.data)).catch(() => {})
  }, [days, search, outcome])
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      {traceId && <TraceView id={traceId} onClose={() => setTraceId(null)} />}
      <div style={card}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 6 }}>
          <div style={{ ...label, marginBottom: 0 }}>Answers ({list.total}): pick one to see its trace</div>
          <select style={{ ...input, marginLeft: 'auto' }} value={outcome} onChange={e => setOutcome(e.target.value)}>
            <option value="">Any result</option>{Object.entries(OUTCOME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <input style={{ ...input, width: 220 }} placeholder="Search questions/answers" value={search} onChange={e => setSearch(e.target.value)} />
        </div>
        {list.items.map(c => (
          <div key={c.id} onClick={() => setTraceId(c.id)} style={{ display: 'flex', gap: 10, fontSize: 12, padding: '6px 4px', borderTop: '1px solid #F3F4F6', cursor: 'pointer', background: traceId === c.id ? '#EFF6FF' : undefined }}>
            <span style={{ color: '#9CA3AF', width: 110, flexShrink: 0 }}>{when(c.at)}</span>
            <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, background: '#EFF6FF', color: '#1D4ED8', whiteSpace: 'nowrap', height: 'fit-content' }}>{c.department_name || '—'}</span>
            <span style={{ flex: 1 }}>{c.question}</span>
            <span style={{ whiteSpace: 'nowrap' }}>{OUTCOME[c.outcome] || c.outcome}</span>
            <span style={{ width: 28 }}>{c.feedback > 0 ? '👍' : c.feedback < 0 ? '👎' : ''}</span>
            <span style={{ color: '#9CA3AF', width: 40, textAlign: 'right' }}>{c.seconds != null ? `${Math.round(c.seconds)}s` : ''}</span>
          </div>
        ))}
        {list.items.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF' }}>No answers match.</div>}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Cost & speed
function Cost({ days }) {
  const [d, e] = useData('/observability/cost', days)
  if (e) return <div style={{ color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…</div>
  const local = d.providers.every(p => ['ollama', 'test', '?'].includes((p.provider || '').toLowerCase()))
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      {local && <div style={{ ...card, fontSize: 12, background: '#F0FDF4' }}>Your assistants run on a local model (Ollama), so AI cost is $0. Time per step below is what you're paying instead.</div>}
      <div style={card}>
        <div style={label}>Cost per department</div>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr>{['Department', 'Questions', 'AI calls / question', 'Tokens', 'Cost', 'Cost / question'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{d.departments.map(r => (
            <tr key={r.department_name || '—'}><td style={{ ...td, fontWeight: 600 }}>{r.department_name || '—'}</td><td style={td}>{r.questions}</td>
              <td style={td}>{r.calls_per_question ?? '—'}</td><td style={td}>{num(r.tokens)}</td><td style={td}>{usd(r.cost_usd)}</td><td style={td}>{usd(r.cost_per_question)}</td></tr>
          ))}</tbody>
        </table>
      </div>
      <div style={card}>
        <div style={label}>Speed and reliability per agent</div>
        <table style={{ width: '100%', borderCollapse: 'collapse' }}>
          <thead><tr>{['Agent', 'Calls', 'Failed', 'Avg time', '90% under', 'Tokens', 'Cost'].map(h => <th key={h} style={th}>{h}</th>)}</tr></thead>
          <tbody>{d.agents.map(r => (
            <tr key={r.agent}><td style={{ ...td, fontWeight: 600 }}>{r.agent}</td><td style={td}>{r.calls}</td>
              <td style={{ ...td, color: r.errors ? '#B91C1C' : undefined }}>{r.errors}</td>
              <td style={td}>{r.avg_ms != null ? `${(r.avg_ms / 1000).toFixed(1)}s` : '—'}</td>
              <td style={td}>{r.p90_ms != null ? `${(r.p90_ms / 1000).toFixed(1)}s` : '—'}</td>
              <td style={td}>{num(r.tokens)}</td><td style={td}>{usd(r.cost_usd)}</td></tr>
          ))}</tbody>
        </table>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(380px, 1fr))', gap: 14 }}>
        <div style={card}>
          <div style={label}>Slowest steps (average)</div>
          {d.steps.map((s, i) => <div key={i} style={{ fontSize: 12, padding: '3px 0' }}><b style={{ display: 'inline-block', width: 54 }}>{s.avg_ms != null ? `${(s.avg_ms / 1000).toFixed(1)}s` : '—'}</b>{s.agent} · {s.purpose} <span style={{ color: '#9CA3AF' }}>({s.calls} calls)</span></div>)}
        </div>
        <div style={card}>
          <div style={label}>Models used</div>
          {d.providers.map((p, i) => <div key={i} style={{ fontSize: 12, padding: '3px 0' }}>{p.provider}{p.model ? ` · ${p.model}` : ''}: {p.calls} calls</div>)}
          {d.providers.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF' }}>—</div>}
        </div>
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Guardrails
function Guardrails({ days }) {
  const [d, e] = useData('/observability/guardrails', days)
  if (e) return <div style={{ color: '#B91C1C', fontSize: 12 }}>⚠ {e}</div>
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…</div>
  const k = Object.fromEntries(d.kinds.map(x => [x.kind, x.n]))
  const refusedTotal = d.refused.reduce((a, r) => a + r.n, 0)
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
        <Tile value={num(refusedTotal)} text="🚫 questions refused" sub="other department or off-topic" color="#B45309" />
        {Object.entries(GUARD).map(([key, g]) => <Tile key={key} value={num(k[key] || 0)} text={`${g.icon} ${g.text}`} sub={g.hint} color={key === 'pii_masked' ? '#111827' : (k[key] ? '#B91C1C' : '#111827')} />)}
        <Tile value={num(d.reveals.filter(r => r.outcome !== 'revealed').reduce((a, r) => a + r.n, 0))} text="🔐 reveal attempts refused" sub={`${num((d.reveals.find(r => r.outcome === 'revealed') || {}).n || 0)} values revealed (logged)`} />
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(420px, 1fr))', gap: 14 }}>
        <div style={card}>
          <div style={label}>Refusals by department</div>
          {d.refused.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>None.</div> : d.refused.map((r, i) => <div key={i} style={{ fontSize: 12, padding: '3px 0' }}><b>{r.department_name}</b> refused <b>{r.n}</b> → {r.belongs_to ? <>pointed to <b>{r.belongs_to}</b></> : 'not a business question'}</div>)}
        </div>
        <div style={card}>
          <div style={label}>Encrypted value reveals</div>
          {d.reveals.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>None.</div> : d.reveals.map((r, i) => <div key={i} style={{ fontSize: 12, padding: '3px 0' }}>{r.outcome}: <b>{r.n}</b></div>)}
        </div>
      </div>
      <div style={card}>
        <div style={label}>Recent guardrail events</div>
        {d.recent.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>None in this period.</div> : d.recent.map((g, i) => (
          <div key={i} style={{ fontSize: 12, borderTop: '1px solid #F3F4F6', padding: '5px 0', display: 'flex', gap: 10 }}>
            <span style={{ color: '#9CA3AF', width: 110, flexShrink: 0 }}>{when(g.at)}</span>
            <span style={{ width: 230, flexShrink: 0 }}>{(GUARD[g.kind] || {}).icon || '🛡️'} {(GUARD[g.kind] || {}).text || g.kind}{g.department ? ` · ${g.department}` : ''}</span>
            <span style={{ color: '#6B7280', fontFamily: 'monospace', fontSize: 11 }}>{g.detail}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── Alerts
const RULE_FIELDS = {
  refusal_rate: [['above_pct', 'refused above', '%'], ['min_questions', 'of at least', 'questions'], ['window_min', 'in', 'min']],
  unanswered: [['at_least', 'at least', "couldn't answer"], ['window_min', 'in', 'min']],
  slow_answers: [['above_seconds', 'average above', 's'], ['min_questions', 'over at least', 'questions'], ['window_min', 'in', 'min']],
  thumbs_down: [['above_pct', '👎 above', '%'], ['min_ratings', 'of at least', 'ratings'], ['window_min', 'in', 'min']],
  blocked: [['at_least', 'at least', 'blocked'], ['window_min', 'in', 'min']],
  ai_errors: [['at_least', 'at least', 'failed calls'], ['window_min', 'in', 'min']],
  question_spike: [['at_least', 'one question asked', 'times'], ['window_min', 'in', 'min']],
}

function Alerts() {
  const [d, setD] = useState(null)
  const [rules, setRules] = useState({})
  const [chat, setChat] = useState('')
  const [msg, setMsg] = useState('')
  const load = () => api.get('/observability/alerts').then(r => { setD(r.data); setRules(r.data.rules); setChat(r.data.chat_id || '') }).catch(e => setMsg('⚠ ' + err(e)))
  useEffect(() => { load() }, [])
  const set = (rule, key, value) => setRules({ ...rules, [rule]: { ...rules[rule], [key]: value } })
  const save = async () => {
    setMsg('')
    try { await api.put('/observability/alerts', { rules, chat_id: chat }); setMsg('✓ Alert rules saved'); load() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const check = async () => {
    setMsg('')
    try { const { data } = await api.post('/observability/alerts/check'); setMsg(data.fired.length ? `⚠ ${data.fired.length} new alert(s)` : `✓ Checked ${data.checked_rules} rules: nothing over the line`); load() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const test = async () => {
    setMsg('')
    try { await api.post('/observability/alerts/test'); setMsg('✓ Test message sent to Telegram') } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  if (!d) return <div style={{ fontSize: 12, color: '#9CA3AF' }}>Loading…{msg}</div>
  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={label}>Where alerts go</div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12 }}>Telegram chat id</span>
          <input style={{ ...input, width: 180 }} placeholder={d.sends_to ? `default: ${d.sends_to}` : 'e.g. 123456789'} value={chat} onChange={e => setChat(e.target.value)} />
          <button style={btn('#fff', '#185FA5', '1px solid #185FA5')} onClick={test}>Send test</button>
          <span style={{ fontSize: 11, color: d.telegram_ready ? '#15803D' : '#B45309' }}>{d.telegram_ready ? '✓ Telegram ready' : 'Needs TELEGRAM_BOT_TOKEN in backend/.env and a chat id'}</span>
        </div>
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 6 }}>Checked every 10 minutes. The same alert is sent at most once every 6 hours. Get a chat id by messaging your bot, then /start; or use a group's id.</div>
      </div>
      <div style={card}>
        <div style={label}>Rules</div>
        {Object.entries(rules).map(([key, r]) => (
          <div key={key} style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', padding: '6px 0', borderTop: '1px solid #F3F4F6', fontSize: 12, opacity: r.on ? 1 : 0.5 }}>
            <label style={{ width: 170, fontWeight: 600 }}><input type="checkbox" checked={!!r.on} onChange={e => set(key, 'on', e.target.checked)} /> {r.label}</label>
            {(RULE_FIELDS[key] || []).map(([f, before, after]) => (
              <span key={f}>{before} <input type="number" min={0} style={{ ...input, width: 64 }} value={r[f]} disabled={!r.on} onChange={e => set(key, f, e.target.value)} /> {after}</span>
            ))}
          </div>
        ))}
        <div style={{ display: 'flex', gap: 8, marginTop: 10 }}>
          <button style={btn()} onClick={save}>Save rules</button>
          <button style={btn('#fff', '#185FA5', '1px solid #185FA5')} onClick={check}>Check now</button>
          {msg && <span style={{ fontSize: 12, color: msg.startsWith('⚠') ? '#B45309' : '#15803D', alignSelf: 'center' }}>{msg}</span>}
        </div>
      </div>
      <div style={card}>
        <div style={label}>Recent alerts</div>
        {d.recent.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No alerts yet.</div> : d.recent.map(a => (
          <div key={a.id} style={{ fontSize: 12, borderTop: '1px solid #F3F4F6', padding: '6px 0', display: 'flex', gap: 10 }}>
            <span style={{ color: '#9CA3AF', width: 110, flexShrink: 0 }}>{when(a.at)}</span>
            <span style={{ width: 130, flexShrink: 0, fontWeight: 600 }}>{rules[a.rule]?.label || a.rule}</span>
            <span style={{ flex: 1 }}>{a.message}</span>
            <span style={{ color: a.sent ? '#15803D' : '#9CA3AF', whiteSpace: 'nowrap' }}>{a.sent ? '✓ sent' : 'not sent'}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────── page
const TABS = [['overview', '📊 Overview'], ['questions', '❓ Most-asked'], ['quality', '✅ Quality'], ['traces', '🔍 Traces'],
  ['cost', '💰 Cost & speed'], ['guardrails', '🛡️ Guardrails'], ['alerts', '🔔 Alerts']]

export default function AIObservability() {
  const [tab, setTab] = useState('overview')
  const [days, setDays] = useState(30)
  const [search, setSearch] = useState('')
  const [traceId, setTraceId] = useState(null)
  const openTrace = (id) => { setTraceId(id); setTab('traces') }
  const showChats = (q) => { setSearch(q); setTraceId(null); setTab('traces') }
  return (
    <>
      <PageHeader title="📡 AI Observability" subtitle="How the AI assistants are used, how well they answer, what they cost, and what the guardrails stopped"
        action={tab !== 'alerts' && <select style={input} value={days} onChange={e => setDays(Number(e.target.value))}>
          {[1, 7, 30, 90, 365].map(d => <option key={d} value={d}>Last {d === 1 ? 'day' : `${d} days`}</option>)}
        </select>} />
      <PageBody>
        <div style={{ display: 'flex', gap: 4, borderBottom: '1px solid #E5E7EB', marginBottom: 14, flexWrap: 'wrap' }}>
          {TABS.map(([k, t]) => (
            <button key={k} onClick={() => setTab(k)} style={{ fontSize: 13, padding: '8px 14px', border: 'none', background: 'none', cursor: 'pointer',
              borderBottom: tab === k ? '2px solid #185FA5' : '2px solid transparent', color: tab === k ? '#185FA5' : '#4B5563', fontWeight: tab === k ? 700 : 500 }}>{t}</button>
          ))}
        </div>
        {tab === 'overview' && <Overview days={days} openTab={setTab} />}
        {tab === 'questions' && <Questions days={days} showChats={showChats} />}
        {tab === 'quality' && <Quality days={days} openTrace={openTrace} />}
        {tab === 'traces' && <Traces days={days} search={search} setSearch={setSearch} traceId={traceId} setTraceId={setTraceId} />}
        {tab === 'cost' && <Cost days={days} />}
        {tab === 'guardrails' && <Guardrails days={days} />}
        {tab === 'alerts' && <Alerts />}
      </PageBody>
    </>
  )
}
