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

const OUTCOME_MARK = { answered: '✅', refused: '🚫', no_documents: '📄', error: '⚠️' }

function dayLabel(iso) {
  const d = new Date(iso), today = new Date()
  const y = new Date(); y.setDate(today.getDate() - 1)
  if (d.toDateString() === today.toDateString()) return 'Today'
  if (d.toDateString() === y.toDateString()) return 'Yesterday'
  return d.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: d.getFullYear() === today.getFullYear() ? undefined : 'numeric' })
}

// Past chats, newest first, grouped by day: one entry per conversation
function Recent({ items, current, onOpen, onNew, onDelete, retention }) {
  const convs = []
  const seen = {}
  for (const i of items.filter(x => !x.superseded)) {  // edited-away turns aren't part of the chat any more
    if (seen[i.conversation_id]) { seen[i.conversation_id].n++; seen[i.conversation_id].question = i.question; continue }  // title = first question
    seen[i.conversation_id] = { ...i, n: 1 }
    convs.push(seen[i.conversation_id])
  }
  let lastDay = null
  return (
    <div style={{ border: '1px solid #E5E7EB', borderRadius: 10, padding: 10, background: '#fff', alignSelf: 'start', position: 'sticky', top: 8, maxHeight: '80vh', overflowY: 'auto' }}>
      <button onClick={onNew} style={{ width: '100%', fontSize: 12, padding: '7px 10px', border: '1px solid #185FA5', color: '#185FA5', background: '#fff', borderRadius: 6, cursor: 'pointer', fontWeight: 600, marginBottom: 8 }}>＋ New chat</button>
      <div style={{ fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', margin: '4px 2px' }}>Recent</div>
      {convs.length === 0 && <div style={{ fontSize: 11, color: '#9CA3AF', padding: '4px 2px' }}>Your questions will appear here.</div>}
      {convs.map(c => {
        const day = dayLabel(c.at)
        const head = day !== lastDay ? <div key={'d' + c.conversation_id} style={{ fontSize: 10, color: '#9CA3AF', margin: '8px 2px 2px' }}>{day}</div> : null
        lastDay = day
        return (
          <div key={c.conversation_id}>
            {head}
            <div onClick={() => onOpen(c.conversation_id)} title={c.question}
              style={{ padding: '6px 8px', borderRadius: 6, cursor: 'pointer', fontSize: 12, background: current === c.conversation_id ? '#EFF6FF' : 'transparent' }}>
              <div style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{OUTCOME_MARK[c.outcome] || '•'} {c.question}</div>
              <div style={{ fontSize: 10, color: '#9CA3AF' }}>{c.department_name || '—'}{c.n > 1 ? ` · ${c.n} questions` : ''}{c.channel === 'try' ? ' · Try it' : ''}</div>
            </div>
          </div>
        )
      })}
      <div style={{ fontSize: 10, color: '#9CA3AF', marginTop: 10, lineHeight: 1.5 }}>
        {retention ? `Kept ${retention} days` : 'Saved'}, sensitive values masked.{' '}
        {items.length > 0 && <span onClick={onDelete} style={{ color: '#B91C1C', cursor: 'pointer' }}>Delete my history</span>}
      </div>
    </div>
  )
}

export default function Assistant() {
  const [me, setMe] = useState(null)
  const [switching, setSwitching] = useState(false)
  const [messages, setMessages] = useState([])
  const [question, setQuestion] = useState('')
  const [busy, setBusy] = useState(false)
  const [conversation, setConversation] = useState('new')
  const [recent, setRecent] = useState({ items: [], retention_days: 0 })
  const [editing, setEditing] = useState(null)  // { index, text }
  const [noting, setNoting] = useState(null)  // { index, text } for a 👎 note

  const rate = async (i, rating, note) => {
    const m = messages[i]
    const next = m.feedback === rating && note === undefined ? 0 : rating  // click again to clear
    setMessages(ms => ms.map((x, k) => k === i ? { ...x, feedback: next || null } : x))
    if (next === -1 && note === undefined) setNoting({ index: i, text: '' })
    else setNoting(null)
    await api.post(`/departments/history/${m.history_id}/feedback`, { rating: next, note: note || null }).catch(() => {})
  }
  const end = useRef(null)

  const loadRecent = () => api.get('/departments/history/mine?limit=300').then(r => setRecent(r.data)).catch(() => {})
  const openChat = (cid) => {
    const turns = recent.items.filter(i => i.conversation_id === cid && !i.superseded).reverse()
    const msgs = []
    for (const t of turns) {
      msgs.push({ who: 'you', text: t.question, at: t.at, history_id: t.id, edited: !!t.edited_from })
      msgs.push({ who: 'ai', type: t.outcome === 'refused' ? 'refused' : t.outcome === 'error' ? 'error' : 'answer',
        text: t.answer, department: t.department_name, terms_used: t.terms_used, sources: t.sources, belongs_to: t.belongs_to,
        rewritten: t.rewritten, history_id: t.id, feedback: t.feedback })
    }
    setMessages([{ who: 'ai', type: 'info', text: `Earlier chat with ${turns[0]?.department_name || 'your department'}. Ask a follow-up to continue it${me?.current?.name && me.current.name !== turns[0]?.department_name ? ` (switch to ${turns[0]?.department_name} first: follow-ups stay within one department)` : ''}.` }, ...msgs])
    setConversation(cid)
  }
  const newChat = () => { setMessages([]); setConversation('new'); setEditing(null) }
  const deleteMine = async () => {
    if (!window.confirm('Delete all your saved questions and answers? This can\'t be undone.')) return
    await api.delete('/departments/history/mine').catch(() => {})
    newChat(); loadRecent()
  }

  const loadMe = () => api.get('/departments/me').then(r => setMe(r.data)).catch(() => setMe({ has_departments: false }))
  useEffect(() => {
    loadMe()
    loadRecent()
    const onChange = () => loadMe()
    window.addEventListener('aibridge-department-changed', onChange)
    return () => window.removeEventListener('aibridge-department-changed', onChange)
  }, [])
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [messages])

  // editOf: { index, history_id } = replace that question and everything after it
  const send = async (text, editOf) => {
    const q = (text || '').trim()
    if (!q || busy) return
    setBusy(true); setEditing(null)
    if (!editOf) setQuestion('')
    setMessages(m => [...(editOf ? m.slice(0, editOf.index) : m), { who: 'you', text: q, edited: !!editOf }])
    try {
      const { data } = await api.post('/departments/ask', { question: q, conversation_id: conversation,
        ...(editOf ? { edit_of: editOf.history_id } : {}) })
      if (data.type === 'need_department') { setSwitching(true); loadMe() }
      if (data.conversation_id) setConversation(data.conversation_id)
      setMessages(m => {
        const out = [...m]
        for (let k = out.length - 1; k >= 0; k--) if (out[k].who === 'you') { out[k] = { ...out[k], history_id: data.history_id }; break }
        return [...out, { who: 'ai', ...data }]
      })
      loadRecent()
    } catch (e) {
      setMessages(m => [...m, { who: 'ai', type: 'error', text: e?.response?.data?.detail || 'Something went wrong' }])
    }
    setBusy(false)
  }

  const ask = () => send(question)

  // a refusal that offered another department: ask it there (once), or switch to it
  const routeAsk = async (i) => {
    const m = messages[i]
    if (busy || !m.route) return
    setBusy(true)
    setMessages(ms => ms.map((x, k) => k === i ? { ...x, routeUsed: true } : x))
    try {
      const { data } = await api.post('/departments/ask', { question: m.question, conversation_id: conversation, route_to: m.route.department_id })
      setMessages(ms => [...ms.slice(0, i + 1), { who: 'ai', ...data }, ...ms.slice(i + 1)])
      loadRecent()
    } catch (e) {
      setMessages(ms => [...ms.slice(0, i + 1), { who: 'ai', type: 'error', text: e?.response?.data?.detail || 'Something went wrong' }, ...ms.slice(i + 1)])
    }
    setBusy(false)
  }
  const switchTo = async (m) => {
    await api.post('/departments/select', { choice: m.route.department_id }).catch(() => {})
    loadMe(); setConversation('new')
    window.dispatchEvent(new Event('aibridge-department-changed'))
    setMessages(ms => [...ms, { who: 'ai', type: 'info', text: `You're with ${m.route.department} now. New chat started: ask away.` }])
  }
  const current = me?.current?.name
  return (
    <>
      <PageHeader title="💬 Ask AIBridge" subtitle={current ? `You're asking as ${current}` : 'Your department assistant'}
        action={me?.has_departments && <button onClick={() => setSwitching(!switching)} style={{ fontSize: 12, padding: '6px 12px', border: '1px solid #D1D5DB', borderRadius: 6, background: '#fff', cursor: 'pointer' }}>Switch department</button>} />
      <PageBody>
        <div style={{ maxWidth: 1100, margin: '0 auto', display: 'grid', gridTemplateColumns: me?.has_departments ? '250px 1fr' : '1fr', gap: 16 }}>
        {me?.has_departments && <Recent items={recent.items} current={conversation} onOpen={openChat} onNew={newChat} onDelete={deleteMine} retention={recent.retention_days} />}
        <div style={{ display: 'grid', gap: 12, alignContent: 'start' }}>
          {me && !me.has_departments && (
            <div style={{ fontSize: 13, color: '#6B7280', border: '1px solid #E5E7EB', borderRadius: 10, padding: 14 }}>
              No departments are set up yet. An admin can add them in Data Governance → 🏢 Departments.
            </div>
          )}
          {switching && me?.options && (
            <div style={{ border: '1px solid #E5E7EB', borderRadius: 10, padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>Which department do you belong to?</div>
              <DepartmentOptions options={me.options} onPicked={(name) => { setSwitching(false); loadMe(); setConversation('new'); setMessages(m => [...m, { who: 'ai', type: 'info', text: `You're with ${name}. New chat started.` }]) }} />
            </div>
          )}
          {messages.map((m, i) => (
            <div key={i} style={{ justifySelf: m.who === 'you' ? 'end' : 'start', maxWidth: '85%', background: m.who === 'you' ? '#EFF6FF' : m.type === 'refused' ? '#FFF7ED' : m.type === 'error' ? '#FEF2F2' : '#F9FAFB', border: '1px solid #E5E7EB', borderRadius: 10, padding: '10px 12px', fontSize: 13, whiteSpace: 'pre-wrap' }}>
              {m.who === 'ai' && m.department && <div style={{ fontSize: 10, color: '#6B7280', marginBottom: 4 }}>{m.department} assistant{m.terms_used?.length ? ` · read as: ${m.terms_used.join(', ')}` : ''}{m.follow_up_of ? ' · follow-up' : ''}</div>}
              {m.who === 'ai' && m.routed_from && <div style={{ fontSize: 11, color: '#7C3AED', marginBottom: 4 }}>↪ Answered by the {m.department} assistant{m.routed === 'auto' ? ' (routed automatically)' : ''}. You're still with {m.routed_from}.</div>}
              {m.who === 'ai' && m.rewritten && <div style={{ fontSize: 11, color: '#6B7280', fontStyle: 'italic', marginBottom: 4 }}>Understood as: “{m.rewritten}”</div>}
              {m.who === 'you' && editing?.index === i ? (
                <div style={{ display: 'grid', gap: 6, minWidth: 320 }}>
                  <textarea autoFocus rows={2} value={editing.text} onChange={e => setEditing({ ...editing, text: e.target.value })}
                    onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(editing.text, { index: i, history_id: m.history_id }) } if (e.key === 'Escape') setEditing(null) }}
                    style={{ fontSize: 13, padding: '6px 8px', border: '1px solid #93C5FD', borderRadius: 6, resize: 'vertical', fontFamily: 'inherit' }} />
                  <div style={{ display: 'flex', gap: 6, justifyContent: 'flex-end' }}>
                    <button onClick={() => setEditing(null)} style={{ fontSize: 12, padding: '4px 10px', border: '1px solid #D1D5DB', background: '#fff', borderRadius: 6, cursor: 'pointer' }}>Cancel</button>
                    <button disabled={!editing.text.trim() || editing.text.trim() === m.text} onClick={() => send(editing.text, { index: i, history_id: m.history_id })}
                      style={{ fontSize: 12, padding: '4px 10px', border: 'none', background: '#185FA5', color: '#fff', borderRadius: 6, cursor: 'pointer', fontWeight: 600 }}>Save &amp; ask</button>
                  </div>
                  {i < messages.length - 2 && <div style={{ fontSize: 10, color: '#6B7280' }}>The answers after this question will be replaced.</div>}
                </div>
              ) : m.type === 'need_department' ? 'Pick your department above first.' : m.text}
              {m.who === 'you' && editing?.index !== i && (m.edited || (m.history_id && !busy)) && (
                <div style={{ fontSize: 10, color: '#6B7280', marginTop: 4, textAlign: 'right' }}>
                  {m.edited && <span>edited</span>}
                  {m.history_id && !busy && <span onClick={() => setEditing({ index: i, text: m.text })} style={{ cursor: 'pointer', color: '#185FA5', marginLeft: 8 }}>✏️ Edit</span>}
                </div>
              )}
              <Table columns={m.columns || []} rows={m.rows || []} />
              {m.sources?.length > 0 && <div style={{ fontSize: 11, color: '#6B7280', marginTop: 6 }}>{m.sources.map(s => `[${s.n}] ${s.title}`).join('  ')}</div>}
              {m.who === 'ai' && m.type === 'refused' && m.route?.allowed && (
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 8, flexWrap: 'wrap' }}>
                  <button disabled={busy || m.routeUsed} onClick={() => routeAsk(i)}
                    style={{ fontSize: 12, padding: '6px 12px', border: 'none', background: m.routeUsed ? '#C4B5FD' : '#7C3AED', color: '#fff', borderRadius: 6, cursor: busy || m.routeUsed ? 'default' : 'pointer', fontWeight: 600 }}>
                    {m.routeUsed ? `Asked the ${m.route.department} assistant` : `Ask the ${m.route.department} assistant →`}
                  </button>
                  <span onClick={() => switchTo(m)} style={{ fontSize: 11, color: '#6B7280', cursor: 'pointer', textDecoration: 'underline' }}>or switch to {m.route.department}</span>
                </div>
              )}
              {m.who === 'ai' && m.history_id && m.type !== 'need_department' && (
                <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 6, fontSize: 12 }}>
                  <span title="Good answer" onClick={() => rate(i, 1)} style={{ cursor: 'pointer', opacity: m.feedback === 1 ? 1 : 0.35 }}>👍</span>
                  <span title="Wrong or unhelpful" onClick={() => rate(i, -1)} style={{ cursor: 'pointer', opacity: m.feedback === -1 ? 1 : 0.35 }}>👎</span>
                  {m.feedback === 1 && <span style={{ fontSize: 10, color: '#15803D' }}>Thanks!</span>}
                  {m.feedback === -1 && noting?.index !== i && <span style={{ fontSize: 10, color: '#B45309' }}>Noted, thanks: it helps us improve.</span>}
                </div>
              )}
              {noting?.index === i && (
                <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
                  <input autoFocus value={noting.text} onChange={e => setNoting({ ...noting, text: e.target.value })}
                    onKeyDown={e => e.key === 'Enter' && rate(i, -1, noting.text)} placeholder="What was wrong? (optional)"
                    style={{ flex: 1, fontSize: 12, padding: '5px 8px', border: '1px solid #FCD34D', borderRadius: 6 }} />
                  <button onClick={() => rate(i, -1, noting.text)} style={{ fontSize: 11, padding: '4px 10px', border: 'none', background: '#B45309', color: '#fff', borderRadius: 6, cursor: 'pointer' }}>Send</button>
                  <button onClick={() => setNoting(null)} style={{ fontSize: 11, padding: '4px 8px', border: '1px solid #D1D5DB', background: '#fff', borderRadius: 6, cursor: 'pointer' }}>Skip</button>
                </div>
              )}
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
        </div>
      </PageBody>
    </>
  )
}
