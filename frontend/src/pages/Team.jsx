/**
 * Team.jsx — people in your business: add, invite, access level, departments, turn off, remove, passwords.
 * Admins manage everyone; every person can change their own password here.
 */
import { useState, useEffect } from 'react'
import { useAuth } from '../components/AuthContext'
import { PageHeader, PageBody } from '../components/Layout'
import { getErrorMessage } from '../components/ErrorBoundary'
import api from '../api/api'
import PasswordInput from '../components/PasswordInput'

export const LEVELS = {
  admin:      { label: 'Admin',      color: '#7C3AED', bg: '#F3E8FF', text: 'Sets everything up, manages people, sees confidential values.' },
  developer:  { label: 'Developer',  color: '#BE185D', bg: '#FCE7F3', text: 'Builds data work: Connectors, ETL Agent, Exchange, Migration, Pipelines, Scheduler, Logs. Sensitive values masked; no people or governance settings.' },
  management: { label: 'Management', color: '#1D4ED8', bg: '#DBEAFE', text: 'Asks about the whole business (if allowed on the Departments tab).' },
  compliance: { label: 'Compliance', color: '#B45309', bg: '#FEF3C7', text: 'Audits: sees the reveal log, asks across the business (if allowed).' },
  analyst:    { label: 'Analyst',    color: '#0F766E', bg: '#CCFBF1', text: 'Asks questions only in the departments they are given.' },
}

const card = { background: '#fff', border: '1px solid #e5e7eb', borderRadius: 10, padding: 16, marginBottom: 16 }
const input = { padding: '7px 10px', border: '1px solid #d1d5db', borderRadius: 6, fontSize: 12, fontFamily: 'inherit' }
const btn = (bg = '#185FA5', color = '#fff') => ({ padding: '7px 12px', borderRadius: 6, border: bg === '#fff' ? '1px solid #d1d5db' : 'none',
  background: bg, color, fontSize: 12, fontWeight: 600, cursor: 'pointer', whiteSpace: 'nowrap' })
const small = { fontSize: 11, color: '#6b7280' }

export const plusDays = n => { const d = new Date(); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10) }
export const nice = iso => iso ? new Date(iso + 'T00:00:00').toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : ''
const ENDS = [['', 'Never'], ['7', '7 days (prospect trial)'], ['14', '14 days'], ['30', '30 days'], ['date', 'Pick a date…']]

export function EndsPicker({ value, onChange }) {
  const [kind, setKind] = useState(value ? 'date' : '')
  return (
    <span style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
      <select style={input} value={kind} onChange={e => {
        const k = e.target.value; setKind(k)
        onChange(k === '' ? '' : k === 'date' ? (value || plusDays(7)) : plusDays(Number(k)))
      }}>
        {ENDS.map(([k, l]) => <option key={k} value={k}>{k === '' ? 'Access never ends' : 'Access ends: ' + l}</option>)}
      </select>
      {kind === 'date' && <input type="date" style={input} min={plusDays(0)} value={value || ''} onChange={e => onChange(e.target.value)} />}
      {kind && kind !== 'date' && value && <span style={small}>last day {nice(value)}</span>}
    </span>
  )
}

function Ends({ p }) {
  if (p.access_ended) return <span style={{ fontSize: 10, fontWeight: 700, color: '#991B1B', background: '#FEE2E2', padding: '2px 8px', borderRadius: 10 }}>Access ended {nice(p.access_until)}</span>
  if (p.access_until) return <span style={{ fontSize: 10, fontWeight: 700, color: '#92400E', background: '#FEF3C7', padding: '2px 8px', borderRadius: 10 }}>Until {nice(p.access_until)}</span>
  return null
}

export function Level({ role }) {
  const l = LEVELS[role] || LEVELS.analyst
  return <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, color: l.color, background: l.bg }}>{l.label}</span>
}

function DeptPicker({ departments, value, onChange }) {
  if (!departments.length) return <span style={small}>No departments yet (Data Governance → Departments)</span>
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
      {departments.map(d => {
        const on = value.includes(d.id)
        return (
          <span key={d.id} onClick={() => onChange(on ? value.filter(x => x !== d.id) : [...value, d.id])}
            style={{ fontSize: 11, padding: '3px 9px', borderRadius: 12, cursor: 'pointer', userSelect: 'none',
              border: `1px solid ${on ? '#185FA5' : '#d1d5db'}`, background: on ? '#E6F1FB' : '#fff', color: on ? '#185FA5' : '#555' }}>
            {on ? '✓ ' : ''}{d.name}
          </span>
        )
      })}
    </div>
  )
}

export function SecretBox({ title, lines, onClose }) {
  const text = lines.join('\n')
  return (
    <div style={{ ...card, background: '#FFFBEB', borderColor: '#FCD34D' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <div style={{ fontSize: 13, fontWeight: 700, color: '#92400E' }}>🔑 {title}</div>
        <span onClick={onClose} style={{ cursor: 'pointer', color: '#92400E', fontSize: 12 }}>Done ✕</span>
      </div>
      <pre style={{ fontSize: 12, background: '#fff', border: '1px solid #FDE68A', borderRadius: 6, padding: 10, margin: '10px 0', whiteSpace: 'pre-wrap' }}>{text}</pre>
      <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
        <button style={btn('#92400E')} onClick={() => navigator.clipboard?.writeText(text)}>Copy</button>
        <span style={{ fontSize: 11, color: '#92400E' }}>Shown only once. AIBridge keeps only a scrambled copy, so it can't show it again. Share it privately.</span>
      </div>
    </div>
  )
}

function Person({ p, me, departments, onSave, onAction }) {
  const [edit, setEdit] = useState(false)
  const [role, setRole] = useState(p.role)
  const [depts, setDepts] = useState(p.departments.map(d => d.id))
  const [until, setUntil] = useState(p.access_until || '')
  const off = p.status !== 'active'
  return (
    <div style={{ borderTop: '1px solid #f1f5f9', padding: '12px 4px', opacity: off ? 0.6 : 1 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
        <div style={{ width: 32, height: 32, borderRadius: '50%', background: LEVELS[p.role]?.bg || '#eee', color: LEVELS[p.role]?.color,
          display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: 13 }}>
          {(p.full_name || p.email)[0].toUpperCase()}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: '#111' }}>
            {p.full_name || p.email} {p.is_owner && <span style={{ ...small, fontWeight: 400 }}>· owner</span>}
            {p.id === me && <span style={{ ...small, fontWeight: 400 }}> · you</span>}
          </div>
          <div style={small}>{p.email}</div>
        </div>
        <Level role={p.role} />
        <Ends p={p} />
        <div style={{ minWidth: 150, fontSize: 11, color: '#555' }}>
          {p.departments.length ? p.departments.map(d => d.name).join(', ') : <span style={{ color: '#aaa' }}>No departments</span>}
        </div>
        {off ? <span style={{ fontSize: 10, fontWeight: 700, color: '#991B1B', background: '#FEE2E2', padding: '2px 8px', borderRadius: 10 }}>Turned off</span>
             : <span style={{ fontSize: 10, fontWeight: 700, color: '#166534', background: '#DCFCE7', padding: '2px 8px', borderRadius: 10 }}>Active</span>}
        <button style={btn('#fff', '#333')} onClick={() => setEdit(!edit)}>{edit ? 'Close' : 'Edit'}</button>
      </div>
      {edit && (
        <div style={{ marginTop: 10, marginLeft: 42, padding: 12, background: '#f9fafb', borderRadius: 8 }}>
          <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', alignItems: 'flex-start' }}>
            <div>
              <div style={{ ...small, marginBottom: 4 }}>Access level</div>
              <select style={input} value={role} disabled={p.is_owner} onChange={e => setRole(e.target.value)}>
                {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
              </select>
              <div style={{ ...small, maxWidth: 220, marginTop: 4 }}>{LEVELS[role]?.text}</div>
            </div>
            <div style={{ flex: 1, minWidth: 220 }}>
              <div style={{ ...small, marginBottom: 4 }}>Departments they can ask in</div>
              <DeptPicker departments={departments} value={depts} onChange={setDepts} />
            </div>
          </div>
          {!p.is_owner && (
            <div style={{ marginTop: 10 }}>
              <div style={{ ...small, marginBottom: 4 }}>How long they keep access (for prospects and trials)</div>
              <EndsPicker value={until} onChange={setUntil} />
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
            <button style={btn()} onClick={() => onSave(p, { role, department_ids: depts, ...(p.is_owner ? {} : { access_until: until }) }).then(ok => ok && setEdit(false))}>Save changes</button>
            {!p.is_owner && <>
              <button style={btn('#fff', '#333')} onClick={() => onAction('reset', p)}>Reset password</button>
              {p.id !== me && (off
                ? <button style={btn('#fff', '#166534')} onClick={() => onAction('on', p)}>Turn access back on</button>
                : <button style={btn('#fff', '#B45309')} onClick={() => onAction('off', p)}>Turn off access</button>)}
              {p.id !== me && <button style={btn('#fff', '#B91C1C')} onClick={() => onAction('remove', p)}>Remove from business</button>}
            </>}
            {p.is_owner && <span style={small}>The owner always stays an active admin.</span>}
          </div>
        </div>
      )}
    </div>
  )
}

function MyPassword() {
  const [cur, setCur] = useState(''), [pw, setPw] = useState(''), [pw2, setPw2] = useState('')
  const [msg, setMsg] = useState(null)
  const save = async () => {
    if (pw !== pw2) return setMsg({ bad: true, text: "The two new passwords don't match." })
    try {
      await api.post('/team/password', { current_password: cur, new_password: pw })
      setCur(''); setPw(''); setPw2(''); setMsg({ text: 'Password changed. Use it next time you sign in.' })
    } catch (e) { setMsg({ bad: true, text: getErrorMessage(e) }) }
  }
  return (
    <div style={card} data-help="my-password">
      <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 8 }}>Change my password</div>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <PasswordInput style={input} placeholder="Current password" name="team-current-password" autoComplete="new-password" value={cur} onChange={e => setCur(e.target.value)} />
        <PasswordInput style={{ ...input, width: 210 }} placeholder="New password (8+ characters)" autoComplete="new-password" value={pw} onChange={e => setPw(e.target.value)} />
        <PasswordInput style={input} placeholder="New password again" autoComplete="new-password" value={pw2} onChange={e => setPw2(e.target.value)} />
        <button style={btn()} disabled={!cur || !pw} onClick={save}>Change password</button>
      </div>
      {msg && <div style={{ fontSize: 12, marginTop: 8, color: msg.bad ? '#B91C1C' : '#166534' }}>{msg.text}</div>}
      <div style={{ ...small, marginTop: 6 }}>Got a temporary password from your admin? Change it here after your first sign-in.</div>
    </div>
  )
}

export default function Team() {
  const { user } = useAuth()
  const isAdmin = (user?.role || 'admin') === 'admin'
  const [data, setData] = useState(null)
  const [departments, setDepartments] = useState([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [secret, setSecret] = useState(null)
  const [mode, setMode] = useState('add')
  const [form, setForm] = useState({ email: '', full_name: '', role: 'analyst', department_ids: [], access_until: '' })
  const [formKey, setFormKey] = useState(0)
  const [busy, setBusy] = useState(false)

  const load = async () => {
    try {
      const [m, d] = await Promise.all([api.get('/team/members'), api.get('/departments').catch(() => ({ data: { departments: [] } }))])
      setData(m.data); setDepartments(d.data.departments || []); setError('')
    } catch (e) { setError(getErrorMessage(e)) }
  }
  useEffect(() => { if (isAdmin) load() }, [isAdmin])

  const flash = t => { setNotice(t); setTimeout(() => setNotice(''), 4000) }

  const submit = async () => {
    if (!form.email.trim()) return setError('Enter an email address.')
    setBusy(true); setError('')
    try {
      if (mode === 'add') {
        const r = await api.post('/team/users', form)
        if (r.data.temp_password) setSecret({ title: `${r.data.email} can sign in now`,
          lines: [`Sign-in email: ${r.data.email}`, `Temporary password: ${r.data.temp_password}`,
            ...(r.data.access_until ? [`Access ends after ${nice(r.data.access_until)}.`] : []), 'Change it on the Team page after signing in.'] })
        else flash(`${r.data.email} added.`)
      } else {
        await api.post('/team/invite', form)
        flash(`Invite saved. When ${form.email} signs up, they join this business automatically.`)
      }
      setForm({ email: '', full_name: '', role: 'analyst', department_ids: [], access_until: '' }); setFormKey(k => k + 1)
      load()
    } catch (e) { setError(getErrorMessage(e)) }
    setBusy(false)
  }

  const save = async (p, body) => {
    try { await api.patch(`/team/members/${p.id}`, body); flash('Saved.'); load(); return true }
    catch (e) { setError(getErrorMessage(e)); return false }
  }

  const action = async (what, p) => {
    setError('')
    try {
      if (what === 'reset') {
        if (!window.confirm(`Give ${p.email} a new temporary password? Their old password stops working.`)) return
        const r = await api.post(`/team/members/${p.id}/reset-password`)
        setSecret({ title: `New password for ${p.email}`, lines: [`Sign-in email: ${p.email}`, `Temporary password: ${r.data.temp_password}`] })
      } else if (what === 'off' || what === 'on') {
        await api.patch(`/team/members/${p.id}`, { status: what === 'off' ? 'disabled' : 'active' })
        flash(what === 'off' ? `${p.email} can't sign in any more.` : `${p.email} can sign in again.`)
      } else if (what === 'remove') {
        if (!window.confirm(`Remove ${p.email} from this business? They lose all access. Their past chats stay in the history.`)) return
        await api.delete(`/team/members/${p.id}`)
        flash(`${p.email} removed.`)
      }
      load()
    } catch (e) { setError(getErrorMessage(e)) }
  }

  const demo = async () => {
    if (!window.confirm('Create 6 demo people for the sample bank (loans, deposits, cards analysts, an ETL developer, a manager, compliance)? They all share one password, shown once. Running it again gives them a new password.')) return
    setBusy(true); setError('')
    try {
      const r = await api.post('/team/demo-users')
      setSecret({ title: 'Demo people are ready', lines: [
        `Password for all of them: ${r.data.password}`, '',
        ...r.data.users.map(u => `${u.email}  ·  ${LEVELS[u.role].label}${u.departments.length ? '  ·  ' + u.departments.join(', ') : ''}`),
        ...(r.data.notes.length ? ['', 'Notes:', ...r.data.notes] : [])] })
      load()
    } catch (e) { setError(getErrorMessage(e)) }
    setBusy(false)
  }

  if (!isAdmin) {
    return (<>
      <PageHeader title="My account" subtitle={`${user?.email} · ${LEVELS[user?.role]?.label || 'Analyst'} in ${user?.workspace?.name || 'your business'}`} />
      <PageBody>
        <div style={card}>
          <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 6 }}>Your access</div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}><Level role={user?.role} /><span style={{ fontSize: 12, color: '#555' }}>{LEVELS[user?.role]?.text}</span></div>
          <div style={{ ...small, marginTop: 8 }}>Only an admin can change your access or departments.</div>
        </div>
        <MyPassword />
      </PageBody>
    </>)
  }

  const members = data?.members || []
  const active = members.filter(m => m.status === 'active').length
  return (<>
    <PageHeader title="Team" subtitle="People in your business, what they can see, and which departments they can ask in"
      action={<button data-help="demo-users" style={btn('#fff', '#7C3AED')} disabled={busy} onClick={demo}>✨ Create demo users</button>} />
    <PageBody>
      {secret && <SecretBox {...secret} onClose={() => setSecret(null)} />}
      {notice && <div style={{ ...card, background: '#F0FDF4', borderColor: '#BBF7D0', color: '#166534', fontSize: 12, padding: 10 }}>{notice}</div>}
      {error && <div style={{ ...card, background: '#FEF2F2', borderColor: '#FECACA', color: '#B91C1C', fontSize: 12, padding: 10 }}>{error}</div>}

      <div style={card} data-help="add-person">
        <div style={{ display: 'flex', gap: 6, marginBottom: 12 }}>
          {[['add', '➕ Add person now'], ['invite', '✉️ Invite (they sign up)']].map(([k, l]) => (
            <span key={k} onClick={() => setMode(k)} style={{ fontSize: 12, fontWeight: 600, padding: '6px 12px', borderRadius: 6, cursor: 'pointer',
              background: mode === k ? '#185FA5' : '#f3f4f6', color: mode === k ? '#fff' : '#555' }}>{l}</span>))}
        </div>
        <div style={{ ...small, marginBottom: 10 }}>
          {mode === 'add' ? 'Creates their sign-in straight away and shows you a one-time temporary password to give them.'
                          : 'Saves the invite. When this email signs up on the sign-in page, they join your business with this access (no email is sent).'}
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input style={{ ...input, width: 220 }} placeholder="Email" name="new-member-email" autoComplete="off" value={form.email} onChange={e => setForm({ ...form, email: e.target.value })} />
          {mode === 'add' && <input style={{ ...input, width: 170 }} placeholder="Name" name="new-member-name" autoComplete="off" value={form.full_name} onChange={e => setForm({ ...form, full_name: e.target.value })} />}
          <select style={input} value={form.role} onChange={e => setForm({ ...form, role: e.target.value })}>
            {Object.entries(LEVELS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
          <button style={btn()} disabled={busy} onClick={submit}>{mode === 'add' ? 'Add person' : 'Save invite'}</button>
        </div>
        <div style={{ marginTop: 8 }} data-help="access-ends">
          <EndsPicker key={formKey} value={form.access_until} onChange={v => setForm({ ...form, access_until: v })} />
          <span style={{ ...small, marginLeft: 8 }}>Showing AIBridge to a prospect? Make them an Analyst with an end date: they see answers, not how it's built.</span>
        </div>
        <div style={{ ...small, margin: '6px 0' }}>{LEVELS[form.role].text}</div>
        <div style={{ ...small, marginBottom: 4, marginTop: 8 }}>Departments they can ask in</div>
        <DeptPicker departments={departments} value={form.department_ids} onChange={ids => setForm({ ...form, department_ids: ids })} />
      </div>

      <div style={card} data-help="people-list">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
          <div style={{ fontSize: 13, fontWeight: 700 }}>People ({members.length})</div>
          <div style={small}>{active} active · {Object.keys(LEVELS).map(k => `${members.filter(m => m.role === k).length} ${LEVELS[k].label.toLowerCase()}`).join(' · ')}</div>
        </div>
        {!data && !error && <div style={small}>Loading…</div>}
        {members.map(p => <Person key={p.id + p.role + p.status + p.departments.map(d => d.id).join()} p={p} me={data?.me}
          departments={departments} onSave={save} onAction={action} />)}
      </div>

      {data?.invites?.length > 0 && (
        <div style={card} data-help="invites">
          <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 6 }}>Waiting to sign up ({data.invites.length})</div>
          {data.invites.map(i => (
            <div key={i.id} style={{ display: 'flex', alignItems: 'center', gap: 10, borderTop: '1px solid #f1f5f9', padding: '8px 4px' }}>
              <div style={{ flex: 1, fontSize: 12 }}>{i.email}</div>
              <Level role={i.role} />
              {i.access_until && <span style={{ fontSize: 10, fontWeight: 700, color: '#92400E', background: '#FEF3C7', padding: '2px 8px', borderRadius: 10 }}>Until {nice(i.access_until)}</span>}
              <span style={small}>{(i.department_ids || []).map(id => departments.find(d => d.id === id)?.name).filter(Boolean).join(', ') || 'No departments'}</span>
              <button style={btn('#fff', '#B91C1C')} onClick={async () => { await api.delete(`/team/invites/${i.id}`); load() }}>Cancel invite</button>
            </div>))}
        </div>
      )}

      <MyPassword />
    </PageBody>
  </>)
}
