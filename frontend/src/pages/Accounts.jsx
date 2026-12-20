/**
 * Accounts.jsx — every account on this AIBridge (all businesses), for the admins of the business that owns it.
 * Add someone to your business or as a new client business, turn accounts off/on, remove/restore, reset passwords.
 */
import { useState, useEffect, useMemo } from 'react'
import { PageHeader, PageBody } from '../components/Layout'
import { getErrorMessage } from '../components/ErrorBoundary'
import api from '../api/api'
import { LEVELS, Level, SecretBox, EndsPicker, nice } from './Team'

const card = { background: '#fff', border: '1px solid #e5e7eb', borderRadius: 10, padding: 16, marginBottom: 16 }
const input = { padding: '7px 10px', border: '1px solid #d1d5db', borderRadius: 6, fontSize: 12, fontFamily: 'inherit' }
const btn = (bg = '#185FA5', color = '#fff') => ({ padding: '6px 10px', borderRadius: 6, border: bg === '#fff' ? '1px solid #d1d5db' : 'none',
  background: bg, color, fontSize: 11.5, fontWeight: 600, cursor: 'pointer', whiteSpace: 'nowrap' })
const small = { fontSize: 11, color: '#6b7280' }
const STATUS = {
  active:      ['Active', '#166534', '#DCFCE7'],
  off:         ['Turned off', '#991B1B', '#FEE2E2'],
  ended:       ['Access ended', '#92400E', '#FEF3C7'],
  removed:     ['Removed', '#374151', '#E5E7EB'],
  no_business: ['No business', '#6b7280', '#F3F4F6'],
}
const JOIN_STYLE = {
  first: ['#7C3AED', '#F3E8FF', '⭐'], self: ['#B45309', '#FEF3C7', '🙋'], invited: ['#1D4ED8', '#DBEAFE', '✉️'],
  added: ['#0F766E', '#CCFBF1', '➕'], demo: ['#6b7280', '#F3F4F6', '✨'], client: ['#BE185D', '#FCE7F3', '🏢'],
}
const pill = ([t, c, b]) => <span style={{ fontSize: 10, fontWeight: 700, color: c, background: b, padding: '2px 8px', borderRadius: 10, whiteSpace: 'nowrap' }}>{t}</span>

function ago(iso) {
  if (!iso) return 'never'
  const m = Math.round((Date.now() - new Date(iso).getTime()) / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m} min ago`
  if (m < 1440) return `${Math.round(m / 60)} h ago`
  const d = Math.round(m / 1440)
  return d === 1 ? 'yesterday' : `${d} days ago`
}

export default function Accounts() {
  const [data, setData] = useState(null)
  const [departments, setDepartments] = useState([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [secret, setSecret] = useState(null)
  const [busy, setBusy] = useState(false)
  const [q, setQ] = useState('')
  const [statusF, setStatusF] = useState('')
  const [bizF, setBizF] = useState('')
  const [joinF, setJoinF] = useState('')
  const [moving, setMoving] = useState(null)  // { a, role, department_ids }
  const [form, setForm] = useState({ mode: 'mine', email: '', full_name: '', role: 'analyst', business_name: '', access_until: '', department_ids: [] })
  const [formKey, setFormKey] = useState(0)

  const load = async () => {
    try {
      const [a, d] = await Promise.all([api.get('/team/accounts'), api.get('/departments').catch(() => ({ data: { departments: [] } }))])
      setData(a.data); setDepartments(d.data.departments || []); setError('')
    } catch (e) { setError(getErrorMessage(e)) }
  }
  useEffect(() => { load() }, [])
  const flash = t => { setNotice(t); setTimeout(() => setNotice(''), 4000) }

  const accounts = data?.accounts || []
  const shown = useMemo(() => accounts.filter(a =>
    (!q || `${a.email} ${a.full_name} ${a.business || ''}`.toLowerCase().includes(q.toLowerCase())) &&
    (statusF ? a.status === statusF : a.status !== 'removed') && (!joinF || a.joined === joinF) &&
    (!bizF || (bizF === 'yours' ? a.your_business : bizF === 'others' ? !a.your_business : a.business_id === bizF))), [accounts, q, statusF, bizF, joinF])
  const count = s => accounts.filter(a => a.status === s).length

  const submit = async () => {
    if (!form.email.trim()) return setError('Enter an email address.')
    setBusy(true); setError('')
    try {
      const r = await api.post('/team/accounts', form)
      const d = r.data
      setSecret({ title: d.mode === 'client' ? `New business "${d.business}" is ready` : `${d.email} can sign in now`,
        lines: [`Sign-in email: ${d.email}`, ...(d.temp_password ? [`Temporary password: ${d.temp_password}`] : ['They already had an account: same password as before.']),
          ...(d.mode === 'client' ? [`They are the admin of "${d.business}": their own data, separate from yours.`] : []),
          ...(d.access_until ? [`Access ends after ${nice(d.access_until)}.`] : []), 'Change the password on Settings → Team after signing in.'] })
      setForm({ mode: form.mode, email: '', full_name: '', role: 'analyst', business_name: '', access_until: '', department_ids: [] }); setFormKey(k => k + 1)
      load()
    } catch (e) { setError(getErrorMessage(e)) }
    setBusy(false)
  }

  const moveIn = async () => {
    setError('')
    try {
      await api.post(`/team/accounts/${moving.a.id}/move-to-my-business`, { role: moving.role, department_ids: moving.department_ids })
      flash(`${moving.a.email} is now in your business as ${LEVELS[moving.role].label}. Their password is unchanged.`)
      setMoving(null); load()
    } catch (e) { setError(getErrorMessage(e)) }
  }

  const act = async (a, action) => {
    const ask = {
      off: `Turn off ${a.email}? They can't sign in, and an open session stops.${a.is_business_owner && !a.your_business ? ` Their business "${a.business}" can't be used while they're off.` : ''}`,
      remove: `Remove ${a.email}? They lose all access. Nothing they made is deleted, so you can restore them later.${a.is_business_owner && !a.your_business ? ` Their business "${a.business}" becomes unreachable.` : ''}`,
      'reset-password': `Give ${a.email} a new temporary password? The old one stops working.`,
    }[action]
    if (ask && !window.confirm(ask)) return
    setError('')
    try {
      const r = await api.post(`/team/accounts/${a.id}/${action}`, {})
      if (action === 'reset-password') setSecret({ title: `New password for ${a.email}`, lines: [`Sign-in email: ${a.email}`, `Temporary password: ${r.data.temp_password}`] })
      else flash({ off: `${a.email} is turned off.`, on: `${a.email} can sign in again.`, remove: `${a.email} removed.`, restore: `${a.email} restored.` }[action])
      load()
    } catch (e) { setError(getErrorMessage(e)) }
  }

  return (<>
    <PageHeader title="👥 All accounts" subtitle="Everyone who can sign in to this AIBridge, in every business. Only your business's admins see this page." />
    <PageBody>
      {secret && <SecretBox {...secret} onClose={() => setSecret(null)} />}
      {notice && <div style={{ ...card, background: '#F0FDF4', borderColor: '#BBF7D0', color: '#166534', fontSize: 12, padding: 10 }}>{notice}</div>}
      {error && <div style={{ ...card, background: '#FEF2F2', borderColor: '#FECACA', color: '#B91C1C', fontSize: 12, padding: 10 }}>{error}</div>}

      <div style={{ display: 'flex', gap: 10, marginBottom: 16, flexWrap: 'wrap' }}>
        {[['Accounts', accounts.filter(a => a.status !== 'removed').length, ''], ['Active', count('active'), 'active'], ['Turned off', count('off'), 'off'],
          ['Access ended', count('ended'), 'ended'], ['Removed', count('removed'), 'removed'], ['Businesses', (data?.businesses || []).length, null]].map(([l, n, f]) => (
          <div key={l} onClick={() => f !== null && setStatusF(f)} style={{ ...card, marginBottom: 0, padding: '10px 14px', minWidth: 100, cursor: f !== null ? 'pointer' : 'default',
            borderColor: f !== null && statusF === f ? '#185FA5' : '#e5e7eb' }}>
            <div style={{ fontSize: 20, fontWeight: 700, color: '#111' }}>{n}</div><div style={small}>{l}</div>
          </div>))}
      </div>

      <div style={card} data-help="add-account">
        <div style={{ display: 'flex', gap: 6, marginBottom: 10 }}>
          {[['mine', '➕ Person in my business'], ['client', '🏢 New client business']].map(([k, l]) => (
            <span key={k} onClick={() => setForm({ ...form, mode: k })} style={{ fontSize: 12, fontWeight: 600, padding: '6px 12px', borderRadius: 6, cursor: 'pointer',
              background: form.mode === k ? '#185FA5' : '#f3f4f6', color: form.mode === k ? '#fff' : '#555' }}>{l}</span>))}
        </div>
        <div style={{ ...small, marginBottom: 10 }}>
          {form.mode === 'mine' ? 'Adds them to your business with the access you choose (same as Settings → Team). Shows a one-time temporary password.'
            : 'Creates a separate business with this person as its owner and admin: its own connectors, departments and data, which nobody else can see. Use it for a client company or a pilot.'}
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input style={{ ...input, width: 220 }} placeholder="Email" name="acct-email" autoComplete="off" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} />
          <input style={{ ...input, width: 170 }} placeholder="Name" name="acct-name" autoComplete="off" value={form.full_name} onChange={e => setForm({ ...form, full_name: e.target.value })} />
          {form.mode === 'mine'
            ? <select style={input} value={form.role} onChange={e => setForm({ ...form, role: e.target.value })}>
                {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
            : <input style={{ ...input, width: 200 }} placeholder="Business name, e.g. City Bank pilot" value={form.business_name} onChange={e => setForm({ ...form, business_name: e.target.value })} />}
          <button style={{ ...btn(), padding: '7px 12px', fontSize: 12 }} disabled={busy} onClick={submit}>{form.mode === 'mine' ? 'Add person' : 'Create business'}</button>
        </div>
        {form.mode === 'mine' && <>
          <div style={{ ...small, margin: '6px 0' }}>{LEVELS[form.role].text}</div>
          <EndsPicker key={formKey} value={form.access_until} onChange={v => setForm({ ...form, access_until: v })} />
          {departments.length > 0 && <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 8, alignItems: 'center' }}>
            <span style={small}>Departments:</span>
            {departments.map(d => { const on = form.department_ids.includes(d.id); return (
              <span key={d.id} onClick={() => setForm({ ...form, department_ids: on ? form.department_ids.filter(x => x !== d.id) : [...form.department_ids, d.id] })}
                style={{ fontSize: 11, padding: '3px 9px', borderRadius: 12, cursor: 'pointer', border: `1px solid ${on ? '#185FA5' : '#d1d5db'}`,
                  background: on ? '#E6F1FB' : '#fff', color: on ? '#185FA5' : '#555' }}>{on ? '✓ ' : ''}{d.name}</span>) })}
          </div>}
        </>}
      </div>

      {moving && (
        <div style={{ ...card, borderColor: '#93C5FD', background: '#EFF6FF' }} data-help="move-in">
          <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 4 }}>Move {moving.a.email} into your business</div>
          <div style={{ ...small, marginBottom: 10 }}>They signed up on their own, so they have a separate, empty business. After the move they work in yours with the access you choose, and keep their password. Their empty business is retired (kept, not deleted). If it already has connectors, departments or documents, the move is refused so nothing is lost.</div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <select style={input} value={moving.role} onChange={e => setMoving({ ...moving, role: e.target.value })}>
              {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </select>
            <span style={small}>{LEVELS[moving.role].text}</span>
          </div>
          {departments.length > 0 && <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 8, alignItems: 'center' }}>
            <span style={small}>Departments:</span>
            {departments.map(d => { const on = moving.department_ids.includes(d.id); return (
              <span key={d.id} onClick={() => setMoving({ ...moving, department_ids: on ? moving.department_ids.filter(x => x !== d.id) : [...moving.department_ids, d.id] })}
                style={{ fontSize: 11, padding: '3px 9px', borderRadius: 12, cursor: 'pointer', border: `1px solid ${on ? '#185FA5' : '#d1d5db'}`,
                  background: on ? '#E6F1FB' : '#fff', color: on ? '#185FA5' : '#555' }}>{on ? '✓ ' : ''}{d.name}</span>) })}
          </div>}
          <div style={{ display: 'flex', gap: 8, marginTop: 12 }}>
            <button style={{ ...btn(), padding: '7px 12px', fontSize: 12 }} onClick={moveIn}>Move into my business</button>
            <button style={btn('#fff', '#333')} onClick={() => setMoving(null)}>Cancel</button>
          </div>
        </div>
      )}

      <div style={card} data-help="accounts-list">
        <div style={{ display: 'flex', gap: 8, marginBottom: 10, flexWrap: 'wrap', alignItems: 'center' }}>
          <input style={{ ...input, width: 240 }} placeholder="🔍 Search name, email or business" value={q} onChange={e => setQ(e.target.value)} />
          <select style={input} value={statusF} onChange={e => setStatusF(e.target.value)}>
            <option value="">All except removed</option>
            {Object.entries(STATUS).map(([k, [l]]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <select style={input} value={bizF} onChange={e => setBizF(e.target.value)}>
            <option value="">Every business</option><option value="yours">Only my business</option><option value="others">Other businesses</option>
            {(data?.businesses || []).map(b => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
          <select style={input} value={joinF} onChange={e => setJoinF(e.target.value)} data-help="joined-filter">
            <option value="">However they joined</option>
            {Object.entries(data?.joined_labels || {}).map(([k, l]) => <option key={k} value={k}>{l}</option>)}
          </select>
          <span style={small}>{shown.length} shown</span>
        </div>
        {!data && !error && <div style={small}>Loading…</div>}
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
          <thead><tr style={{ textAlign: 'left', color: '#6b7280', fontSize: 11 }}>
            {['Person', 'Business', 'How they joined', 'Access', 'Status', 'Signed up', 'Last sign-in', ''].map(h => <th key={h} style={{ padding: '6px 6px', fontWeight: 600 }}>{h}</th>)}
          </tr></thead>
          <tbody>
            {shown.map(a => {
              const mine = a.id === data?.me, locked = mine || a.is_install_owner
              return (
                <tr key={a.id} style={{ borderTop: '1px solid #f1f5f9', opacity: a.status === 'removed' ? 0.6 : 1 }}>
                  <td style={{ padding: '8px 6px' }}>
                    <div style={{ fontWeight: 600, color: '#111' }}>{a.full_name || a.email}{mine && <span style={{ ...small, fontWeight: 400 }}> · you</span>}</div>
                    <div style={small}>{a.email}</div>
                  </td>
                  <td style={{ padding: '8px 6px' }}>
                    <div>{a.business || <span style={{ color: '#aaa' }}>—</span>} {a.your_business && <span style={{ fontSize: 10, color: '#185FA5', fontWeight: 700 }}>· yours</span>}</div>
                    <div style={small}>{a.is_install_owner ? 'Owner of this AIBridge' : a.is_business_owner ? 'Business owner' : a.business ? 'Member' : ''}</div>
                  </td>
                  <td style={{ padding: '8px 6px' }}>
                    {(() => { const [c, b, i] = JOIN_STYLE[a.joined] || JOIN_STYLE.self; return (
                      <span style={{ fontSize: 10.5, fontWeight: 600, color: c, background: b, padding: '2px 8px', borderRadius: 10, whiteSpace: 'nowrap' }}>{i} {a.joined_label}</span>) })()}
                    {a.joined_by && <div style={{ ...small, marginTop: 2 }}>by {a.joined_by}</div>}
                  </td>
                  <td style={{ padding: '8px 6px' }}><Level role={a.role} /></td>
                  <td style={{ padding: '8px 6px' }}>{pill(STATUS[a.status])}{a.access_until && a.status === 'active' && <div style={{ ...small, marginTop: 2 }}>until {nice(a.access_until)}</div>}</td>
                  <td style={{ padding: '8px 6px', ...small }}>{a.signed_up ? nice(a.signed_up.slice(0, 10)) : '—'}</td>
                  <td style={{ padding: '8px 6px', ...small }}>{ago(a.last_login)}{a.logins > 0 && <div>{a.logins} sign-in{a.logins > 1 ? 's' : ''}</div>}</td>
                  <td style={{ padding: '8px 6px', textAlign: 'right' }}>
                    {locked ? <span style={small}>{mine ? 'Settings → Team for your password' : 'Always on'}</span> : (
                      <span style={{ display: 'inline-flex', gap: 4 }}>
                        {a.status === 'removed'
                          ? <button style={btn('#fff', '#166534')} onClick={() => act(a, 'restore')}>Restore</button>
                          : <>
                              {a.is_business_owner && !a.your_business && a.status === 'active' &&
                                <button style={btn('#185FA5')} title="They join your business; their empty business is retired"
                                  onClick={() => setMoving({ a, role: 'analyst', department_ids: [] })}>Move into my business</button>}
                              <button style={btn('#fff', '#333')} onClick={() => act(a, 'reset-password')}>Reset password</button>
                              {a.status === 'off'
                                ? <button style={btn('#fff', '#166534')} onClick={() => act(a, 'on')}>Turn on</button>
                                : <button style={btn('#fff', '#B45309')} onClick={() => act(a, 'off')}>Turn off</button>}
                              <button style={btn('#fff', '#B91C1C')} onClick={() => act(a, 'remove')}>Remove</button>
                            </>}
                      </span>)}
                  </td>
                </tr>)
            })}
            {data && !shown.length && <tr><td colSpan={8} style={{ padding: 12, ...small }}>No accounts match.</td></tr>}
          </tbody>
        </table>
        <div style={{ ...small, marginTop: 8 }}>Access levels and departments inside your business are changed on Settings → Team.</div>
      </div>

      {data?.invites?.length > 0 && (
        <div style={card} data-help="open-invites">
          <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 6 }}>✉️ Invited, not signed up yet ({data.invites.length})</div>
          {data.invites.map(i => (
            <div key={i.id} style={{ display: 'flex', gap: 10, alignItems: 'center', borderTop: '1px solid #f1f5f9', padding: '7px 4px', fontSize: 12 }}>
              <div style={{ flex: 1, fontWeight: 600 }}>{i.email}</div>
              <Level role={i.role} />
              <div style={{ ...small, width: 180 }}>{i.business}</div>
              <div style={{ ...small, width: 200 }}>invited by {i.invited_by || '—'}</div>
              <div style={{ ...small, width: 110 }}>{i.created_at ? nice(i.created_at.slice(0, 10)) : ''}</div>
            </div>))}
          <div style={{ ...small, marginTop: 6 }}>To cancel an invite to your business, use Settings → Team.</div>
        </div>
      )}

      {data?.businesses?.length > 0 && (
        <div style={card} data-help="businesses">
          <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 6 }}>Businesses on this AIBridge ({data.businesses.length})</div>
          {data.businesses.map(b => (
            <div key={b.id} onClick={() => setBizF(b.id)} style={{ display: 'flex', gap: 10, borderTop: '1px solid #f1f5f9', padding: '7px 4px', fontSize: 12, cursor: 'pointer' }}>
              <div style={{ flex: 1, fontWeight: 600 }}>{b.name} {b.yours && <span style={{ fontSize: 10, color: '#185FA5' }}>· yours</span>}</div>
              <div style={{ ...small, width: 220 }}>owner {b.owner_email || '—'}</div>
              <div style={{ ...small, width: 80 }}>{b.people} {b.people === 1 ? 'person' : 'people'}</div>
              <div style={{ ...small, width: 110 }}>since {b.created_at ? nice(b.created_at.slice(0, 10)) : '—'}</div>
            </div>))}
        </div>
      )}
    </PageBody>
  </>)
}
