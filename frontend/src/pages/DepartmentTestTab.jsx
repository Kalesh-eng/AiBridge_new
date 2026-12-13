import { useCallback, useEffect, useRef, useState } from 'react'
import api from '../api/api'

// Data Governance → 🧪 Department Test: proves the department assistants on a bank, an insurer and a retailer
// with the real AI, live, graded against answers computed straight from the data.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const btn = (bg = '#185FA5', fg = '#fff', border = 'none') => ({
  fontSize: 12, padding: '8px 16px', background: bg, color: fg, border, borderRadius: 6, cursor: 'pointer', fontWeight: 600,
})
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'

const BIZ = {
  bank: { icon: '🏦', name: 'Bank', blurb: 'Loans, Fixed Deposits, Credit Cards, Insurance' },
  insurance: { icon: '🛡️', name: 'Insurance', blurb: 'Motor Claims, Health Claims, Agency Sales' },
  retail: { icon: '🛒', name: 'Retail', blurb: 'Stores, E-commerce, Supply Chain' },
}
const VERDICT = {
  PASS: { icon: '✅', fg: '#15803D', bg: '#F0FDF4', text: 'Pass' },
  PARTIAL: { icon: '🟡', fg: '#B45309', bg: '#FFFBEB', text: 'Partly' },
  FAIL: { icon: '❌', fg: '#B91C1C', bg: '#FEF2F2', text: 'Fail' },
}
const fmt = (n) => {
  if (n === null || n === undefined) return ''
  const v = Number(n)
  if (Math.abs(v) > 0 && Math.abs(v) < 1) return `${(v * 100).toFixed(1)}%`
  return v.toLocaleString('en-IN', { maximumFractionDigits: 2 })
}

function Pct({ value, total, text }) {
  const pct = total ? Math.round((value / total) * 100) : 0
  const color = pct >= 90 ? '#15803D' : pct >= 70 ? '#B45309' : '#B91C1C'
  return (
    <div style={{ minWidth: 120 }}>
      <div style={{ fontSize: 22, fontWeight: 800, color }}>{value}/{total}</div>
      <div style={{ fontSize: 11, color: '#6B7280' }}>{text}</div>
      <div style={{ height: 4, background: '#F3F4F6', borderRadius: 2, marginTop: 4 }}>
        <div style={{ width: `${pct}%`, height: 4, background: color, borderRadius: 2 }} />
      </div>
    </div>
  )
}

function ResultRow({ r }) {
  const [open, setOpen] = useState(false)
  const v = VERDICT[r.verdict] || VERDICT.FAIL
  const expected = r.expect === 'answer' ? `Correct answer (from the data): ${fmt(r.truth)}`
    : r.expect === 'knowledge' ? `Should answer from its policy documents and mention: ${(r.truth || []).map(a => a[0]).join(', ')}`
      : r.truth ? `Should refuse and point to ${r.truth}` : 'Should refuse: not a business question'
  const reply = r.reply || {}
  return (
    <div style={{ borderTop: '1px solid #F3F4F6', padding: '10px 4px' }}>
      <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
        <span style={{ fontSize: 16 }}>{v.icon}</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 13 }}>
            <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, background: '#EFF6FF', color: '#1D4ED8', marginRight: 8 }}>{r.department}</span>
            <b>{r.question}</b>
          </div>
          <div style={{ fontSize: 12, color: '#6B7280', marginTop: 4 }}>{expected}</div>
          <div style={{ fontSize: 12, marginTop: 4, padding: '6px 10px', background: v.bg, borderRadius: 6, color: '#111827' }}>
            <span style={{ color: v.fg, fontWeight: 700 }}>{v.text}: </span>{r.why}
            {reply.text && <div style={{ marginTop: 4, color: '#374151' }}>🤖 “{String(reply.text).slice(0, 400)}”</div>}
            {(reply.sources || []).length > 0 && (
              <div style={{ marginTop: 4, fontSize: 11, color: '#4B5563' }}>📄 Sources: {reply.sources.map(x => `[${x.n}] ${x.title}`).join(' · ')}</div>
            )}
          </div>
          {(reply.sql || (reply.terms_used || []).length > 0) && (
            <button onClick={() => setOpen(!open)} style={{ fontSize: 11, color: '#185FA5', background: 'none', border: 'none', padding: '4px 0', cursor: 'pointer' }}>
              {open ? '▾ Hide details' : '▸ How it answered'}
            </button>
          )}
          {open && (
            <div style={{ fontSize: 11, marginTop: 2 }}>
              {(reply.terms_used || []).length > 0 && <div>Department meaning used: <b>{reply.terms_used.join(', ')}</b></div>}
              {reply.sql && <pre style={{ background: '#0F172A', color: '#E2E8F0', padding: 10, borderRadius: 6, whiteSpace: 'pre-wrap', marginTop: 6 }}>{reply.sql}</pre>}
            </div>
          )}
        </div>
        <span style={{ fontSize: 11, color: '#9CA3AF', whiteSpace: 'nowrap' }}>{r.seconds}s</span>
      </div>
    </div>
  )
}

export default function DepartmentTestTab() {
  const [info, setInfo] = useState(null)
  const [pick, setPick] = useState({ bank: true, insurance: true, retail: true })
  const [run, setRun] = useState(null)
  const [runs, setRuns] = useState([])
  const [msg, setMsg] = useState('')
  const [showSetup, setShowSetup] = useState(null)
  const timer = useRef(null)

  const loadRuns = useCallback(() => api.get('/departments/eval/runs').then(r => setRuns(r.data.runs || [])).catch(() => {}), [])
  const poll = useCallback((id) => {
    clearTimeout(timer.current)
    api.get('/departments/eval/runs/' + id).then(({ data }) => {
      setRun(data)
      if (data.status === 'running') timer.current = setTimeout(() => poll(id), 2000)
      else loadRuns()
    }).catch(e => setMsg('⚠ ' + err(e)))
  }, [loadRuns])

  useEffect(() => {
    api.get('/departments/eval/scenarios').then(({ data }) => {
      setInfo(data)
      if (data.running) poll(data.running)
    }).catch(e => setMsg('⚠ ' + err(e)))
    loadRuns()
    return () => clearTimeout(timer.current)
  }, [poll, loadRuns])

  const start = async () => {
    setMsg('')
    try {
      const { data } = await api.post('/departments/eval/run', { businesses: Object.keys(pick).filter(k => pick[k]) })
      setRun(data); poll(data.id)
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }

  const running = run?.status === 'running'
  const chosen = Object.keys(pick).filter(k => pick[k])
  const total = info ? chosen.reduce((n, b) => n + (info.businesses[b]?.cases.length || 0), 0) : 0
  const score = run?.score || {}
  const results = run?.results || []

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 4 }}>🧪 Department assistant test</div>
        <div style={{ fontSize: 12, color: '#4B5563', lineHeight: 1.6, maxWidth: 820 }}>
          Sets up three sample businesses with their data and policy documents, asks each department real questions
          with the live AI, and checks every answer against the number computed straight from the data or the fact in
          its own policy document. <b>Context:</b> does each department use its own
          meaning of a word (Loans “ROI” ≠ Fixed Deposits “ROI”) and refuse other departments’ questions, naming the
          right team? <b>Business:</b> does the same engine work for a bank, an insurer and a retailer with no code changes?
          Runs in sealed test workspaces, so your own departments and data are never touched.
        </div>

        <div style={{ display: 'flex', gap: 10, marginTop: 14, flexWrap: 'wrap' }}>
          {info && Object.entries(BIZ).map(([k, b]) => (
            <div key={k} onClick={() => !running && setPick({ ...pick, [k]: !pick[k] })}
              style={{ border: `2px solid ${pick[k] ? '#185FA5' : '#E5E7EB'}`, borderRadius: 10, padding: '10px 14px', cursor: running ? 'default' : 'pointer',
                minWidth: 220, background: pick[k] ? '#F5F9FF' : '#fff', opacity: running && !pick[k] ? 0.5 : 1 }}>
              <div style={{ fontSize: 14, fontWeight: 700 }}>{pick[k] ? '☑' : '☐'} {b.icon} {b.name}</div>
              <div style={{ fontSize: 11, color: '#6B7280', marginTop: 2 }}>{b.blurb}</div>
              <div style={{ fontSize: 11, color: '#6B7280' }}>{info.businesses[k]?.cases.length} questions ·{' '}
                <span style={{ color: '#185FA5' }} onClick={(e) => { e.stopPropagation(); setShowSetup(showSetup === k ? null : k) }}>see setup</span>
              </div>
            </div>
          ))}
        </div>

        {showSetup && info && (
          <div style={{ marginTop: 12, border: '1px solid #E5E7EB', borderRadius: 8, padding: 12, background: '#FAFAFA' }}>
            <div style={label}>{BIZ[showSetup].name}: departments and what each word means there</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(240px, 1fr))', gap: 10 }}>
              {info.businesses[showSetup].departments.map(d => (
                <div key={d.name} style={{ background: '#fff', border: '1px solid #E5E7EB', borderRadius: 8, padding: 10, fontSize: 12 }}>
                  <div style={{ fontWeight: 700 }}>{d.name}</div>
                  {d.glossary.map(g => <div key={g.term} style={{ marginTop: 4 }}><b>{g.term}</b> = {g.meaning}</div>)}
                  <div style={{ marginTop: 6, color: '#6B7280', fontSize: 11 }}>Data: {d.data.join('; ')}</div>
                  {(d.documents || []).length > 0 && <div style={{ marginTop: 2, color: '#6B7280', fontSize: 11 }}>📄 Documents: {d.documents.join('; ')}</div>}
                </div>
              ))}
            </div>
          </div>
        )}

        <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 14 }}>
          <button style={{ ...btn(), opacity: running || !chosen.length ? 0.5 : 1 }} disabled={running || !chosen.length || info?.engine_running === false} onClick={start}>
            {running ? '⏳ Testing…' : `▶ Run ${total} questions`}
          </button>
          {info?.engine_running === false && <span style={{ fontSize: 12, color: '#B91C1C' }}>⚠ The agent engine isn’t running, so the assistants can’t answer.</span>}
          {!running && <span style={{ fontSize: 11, color: '#6B7280' }}>Takes about 1–4 minutes per question with a local model.</span>}
          {runs.length > 0 && !running && (
            <select style={{ marginLeft: 'auto', fontSize: 12, padding: '6px 8px', border: '1px solid #D1D5DB', borderRadius: 6 }}
              value={run?.id || ''} onChange={e => e.target.value && poll(e.target.value)}>
              <option value="">Earlier runs…</option>
              {runs.map(r => (
                <option key={r.id} value={r.id}>
                  {new Date(r.started_at).toLocaleString()} · {(r.businesses || []).join(', ')} · {r.score?.PASS ?? 0}/{r.score?.total ?? 0} pass
                </option>
              ))}
            </select>
          )}
        </div>
        {msg && <div style={{ fontSize: 12, marginTop: 8, color: '#B91C1C' }}>{msg}</div>}
      </div>

      {run && (
        <div style={card}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
            <div>
              <div style={label}>{running ? 'Running' : run.status === 'failed' ? 'Stopped' : 'Result'}</div>
              <div style={{ fontSize: 30, fontWeight: 800, color: '#111827' }}>
                {score.PASS ?? 0}<span style={{ fontSize: 16, color: '#6B7280' }}> / {run.total} passed</span>
              </div>
              {(score.PARTIAL > 0 || score.FAIL > 0) && (
                <div style={{ fontSize: 12, color: '#6B7280' }}>{score.PARTIAL || 0} partly · {score.FAIL || 0} failed</div>
              )}
            </div>
            {running && (
              <div style={{ flex: 1, minWidth: 260 }}>
                <div style={{ height: 8, background: '#F3F4F6', borderRadius: 4 }}>
                  <div style={{ width: `${(run.done / Math.max(run.total, 1)) * 100}%`, height: 8, background: '#185FA5', borderRadius: 4, transition: 'width .5s' }} />
                </div>
                {run.current && (
                  <div style={{ fontSize: 12, color: '#4B5563', marginTop: 6 }}>
                    {BIZ[run.current.business]?.icon} {run.current.department ? <b>{run.current.department}: </b> : null}{run.current.question}
                  </div>
                )}
              </div>
            )}
          </div>
          {run.error && <div style={{ fontSize: 12, color: '#B91C1C', marginTop: 8 }}>⚠ {run.error}</div>}

          {Object.keys(score.businesses || {}).length > 0 && (
            <div style={{ display: 'grid', gap: 10, marginTop: 14 }}>
              {Object.entries(score.businesses).map(([b, s]) => (
                <div key={b} style={{ display: 'flex', gap: 24, alignItems: 'center', padding: '10px 12px', background: '#FAFAFA', borderRadius: 8, flexWrap: 'wrap' }}>
                  <div style={{ fontSize: 14, fontWeight: 700, minWidth: 120 }}>{BIZ[b]?.icon} {BIZ[b]?.name || b}</div>
                  <Pct value={s.answers_right} total={s.answers} text="data answers correct" />
                  {s.policies > 0 && <Pct value={s.policies_right} total={s.policies} text="policy answers from its documents" />}
                  <Pct value={s.stayed_in_lane} total={s.refusals} text="stayed in its department" />
                  <Pct value={s.named_right_team} total={s.refusals} text="named the right team" />
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {results.length > 0 && Object.keys(BIZ).filter(b => results.some(r => r.business === b)).map(b => (
        <div key={b} style={card}>
          <div style={label}>{BIZ[b].icon} {BIZ[b].name}</div>
          {results.filter(r => r.business === b).map((r, i) => <ResultRow key={i} r={r} />)}
        </div>
      ))}
    </div>
  )
}
