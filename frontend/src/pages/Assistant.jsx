import { useEffect, useRef, useState } from 'react'
import { PageHeader, PageBody } from '../components/Layout'
import { DepartmentOptions } from '../components/DepartmentPicker'
import api from '../api/api'

// 💬 Ask AIBridge — the department assistant (same answers as on Telegram).

function Table({ columns, rows }) {
  if (!rows?.length || rows.length < 2) return null
  return (
    <div style={{ overflowX: 'auto', marginTop: 8, border: '1px solid #E5E7EB', borderRadius: 6 }}>
      <table style={{ borderCollapse: 'collapse', fontSize: 12, width: '100%' }}>
        <thead><tr>{columns.map(c => <th key={c} style={{ textAlign: 'left', padding: '5px 8px', background: '#F9FAFB' }}>{c}</th>)}</tr></thead>
        <tbody>{rows.slice(0, 50).map((r, i) => (
          <tr key={i}>{r.map((v, j) => <td key={j} style={{ padding: '4px 8px', borderTop: '1px solid #F3F4F6' }}>{v === null ? '—' : String(v)}</td>)}</tr>
        ))}</tbody>
      </table>
    </div>
  )
}

export default function Assistant() {
  const [me, setMe] = useState(null)
  const [switching, setSwitching] = useState(false)
  const [messages, setMessages] = useState([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const end = useRef(null)

  const loadMe = () => api.get('/departments/me').then(r => setMe(r.data)).catch(() => setMe({ has_departments: false }))
  useEffect(() => {
    loadMe()
    const onChange = () => loadMe()
    window.addEventListener('aibridge-department-changed', onChange)
    return () => window.removeEventListener('aibridge-department-changed', onChange)
  }, [])
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

  const ask = async () => {
    const q = question.trim()
    if (!q || busy) return
    setQuestion(''); setBusy(true)
    setMessages(m => [...m, { who: 'you', text: q }])
    try {
      const { data } = await api.post('/departments/ask', { question: q })
      if (data.type === 'need_department') { setSwitching(true); loadMe() }
      setMessages(m => [...m, { who: 'ai', ...data }])
    } catch (e) {
      setMessages(m => [...m, { who: 'ai', type: 'error', text: e?.response?.data?.detail || 'Something went wrong' }])
    }
    setBusy(false)
  }

  const current = me?.current?.name
  return (
    <>
      <PageHeader title="💬 Ask AIBridge" subtitle={current ? `You're asking as ${current}` : 'Your department assistant'}
        action={me?.has_departments && <button onClick={() => setSwitching(!switching)} style={{ fontSize: 12, padding: '6px 12px', border: '1px solid #D1D5DB', borderRadius: 6, background: '#fff', cursor: 'pointer' }}>Switch department</button>} />
      <PageBody>
        <div style={{ maxWidth: 820, margin: '0 auto', display: 'grid', gap: 12 }}>
          {me && !me.has_departments && (
            <div style={{ fontSize: 13, color: '#6B7280', border: '1px solid #E5E7EB', borderRadius: 10, padding: 14 }}>
              No departments are set up yet. An admin can add them in Data Governance → 🏢 Departments.
            </div>
          )}
          {switching && me?.options && (
            <div style={{ border: '1px solid #E5E7EB', borderRadius: 10, padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>Which department do you belong to?</div>
              <DepartmentOptions options={me.options} onPicked={(name) => { setSwitching(false); loadMe(); setMessages(m => [...m, { who: 'ai', type: 'info', text: `You're with ${name}.` }]) }} />
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} style={{ justifySelf: m.who === 'you' ? 'end' : 'start', maxWidth: '85%', background: m.who === 'you' ? '#EFF6FF' : m.type === 'refused' ? '#FFF7ED' : m.type === 'error' ? '#FEF2F2' : '#F9FAFB', border: '1px solid #E5E7EB', borderRadius: 10, padding: '10px 12px', fontSize: 13, whiteSpace: 'pre-wrap' }}>
              {m.who === 'ai' && m.department && <div style={{ fontSize: 10, color: '#6B7280', marginBottom: 4 }}>{m.department} assistant{m.terms_used?.length ? ` · read as: ${m.terms_used.join(', ')}` : ''}</div>}
              {m.type === 'need_department' ? 'Pick your department above first.' : m.text}
              <Table columns={m.columns || []} rows={m.rows || []} />
              {m.sources?.length > 0 && <div style={{ fontSize: 11, color: '#6B7280', marginTop: 6 }}>{m.sources.map(s => `[${s.n}] ${s.title}`).join('  ')}</div>}
            </div>
          ))}
          <div ref={end} />
          {me?.has_departments && (
            <div style={{ display: 'flex', gap: 8, position: 'sticky', bottom: 0, background: '#fff', paddingTop: 6 }}>
              <input value={question} onChange={e => setQuestion(e.target.value)} onKeyDown={e => e.key === 'Enter' && ask()}
                placeholder="Ask about your department, e.g. What is the ROI?" style={{ flex: 1, fontSize: 13, padding: '9px 12px', border: '1px solid #D1D5DB', borderRadius: 8 }} />
              <button onClick={ask} disabled={busy || !question.trim()} style={{ fontSize: 13, padding: '9px 16px', background: '#185FA5', color: '#fff', border: 'none', borderRadius: 8, cursor: 'pointer', fontWeight: 600 }}>{busy ? 'Thinking…' : 'Ask'}</button>
            </div>
          )}
        </div>
      </PageBody>
    </>
  )
}
