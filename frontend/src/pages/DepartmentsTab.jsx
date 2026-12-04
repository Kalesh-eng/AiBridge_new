import { useCallback, useEffect, useMemo, useState } from 'react'
import api from '../api/api'

// Departments tab (Data Governance): set up department assistants — the same flow for every business.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const input = { fontSize: 12, padding: '6px 9px', border: '1px solid #D1D5DB', borderRadius: 6, background: '#fff', boxSizing: 'border-box', fontFamily: 'inherit' }
const btn = (bg = '#185FA5', fg = '#fff', border = 'none') => ({
  fontSize: 12, padding: '6px 12px', background: bg, color: fg, border, borderRadius: 6, cursor: 'pointer', fontWeight: 600,
})
const ghost = btn('#fff', '#374151', '1px solid #D1D5DB')
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'

function Note({ msg }) {
  if (!msg) return null
  return <div style={{ fontSize: 12, marginTop: 8, color: msg.startsWith('⚠') ? '#B91C1C' : '#15803D' }}>{msg}</div>
}

function tree(depts) {
  const byParent = {}
  depts.forEach(d => { (byParent[d.parent_id || ''] ||= []).push(d) })
  const out = []
  const walk = (pid, depth) => (byParent[pid] || []).forEach(d => { out.push({ ...d, depth }); walk(d.id, depth + 1) })
  walk('', 0)
  const seen = new Set(out.map(d => d.id))
  depts.filter(d => !seen.has(d.id)).forEach(d => out.push({ ...d, depth: 0 }))
  return out
}

function Rows({ rows, setRows, fields }) {
  const update = (i, k, v) => setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r)))
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      {rows.map((r, i) => (
        <div key={i} style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {fields.map(f => f.options ? (
            <select key={f.key} style={{ ...input, width: f.width }} value={r[f.key] || ''} onChange={e => update(i, f.key, e.target.value)}>
              <option value="">{f.placeholder}</option>
              {f.options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
            </select>
          ) : (
            <input key={f.key} style={{ ...input, width: f.width, flex: f.flex }} placeholder={f.placeholder} value={r[f.key] || ''}
              onChange={e => update(i, f.key, e.target.value)} />
          ))}
          <button style={{ ...ghost, padding: '4px 8px' }} onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label="Remove">✕</button>
        </div>
      ))}
      <div><button style={{ ...ghost, padding: '4px 10px' }} onClick={() => setRows([...rows, {}])}>+ Add</button></div>
    </div>
  )
}

function Editor({ dept, all, connectors, sources, members, onSaved, setMsg }) {
  const [form, setForm] = useState({})
  const [terms, setTerms] = useState([])
  const [scope, setScope] = useState([])
  const [docs, setDocs] = useState([])
  const [eff, setEff] = useState(null)
  const [email, setEmail] = useState('')

  const load = useCallback(async () => {
    const { data } = await api.get('/departments/' + dept.id)
    setForm({ name: data.name, description: data.description || '', parent_id: data.parent_id || '', status: data.status })
    setTerms(data.terms.map(t => ({ term: t.term, meaning: t.meaning })))
    setScope(data.scope.map(s => ({ connector_id: s.connector_id, schema_name: s.schema_name, table_name: s.table_name, row_filter: s.row_filter || '' })))
    setDocs(data.documents)
    setEff(data.effective)
  }, [dept.id])
  useEffect(() => { load().catch(e => setMsg('⚠ ' + err(e))) }, [load])

  const run = async (fn, ok) => {
    try { await fn(); setMsg('✓ ' + ok); await load(); onSaved() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const parents = all.filter(d => d.id !== dept.id)
  const people = members.filter(m => m.department_id === dept.id)

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={label}>Department</div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          <input style={input} placeholder="Name" value={form.name || ''} onChange={e => setForm({ ...form, name: e.target.value })} />
          <select style={input} value={form.parent_id || ''} onChange={e => setForm({ ...form, parent_id: e.target.value })}>
            <option value="">No parent (top level)</option>
            {parents.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <textarea style={{ ...input, gridColumn: '1 / -1', minHeight: 48 }} placeholder="What this department owns"
            value={form.description || ''} onChange={e => setForm({ ...form, description: e.target.value })} />
        </div>
        <div style={{ display: 'flex', gap: 8, marginTop: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <button style={btn()} onClick={() => run(() => api.patch('/departments/' + dept.id, form), 'Saved')}>Save</button>
          {form.status === 'draft'
            ? <button style={btn('#15803D')} onClick={() => run(() => api.patch('/departments/' + dept.id, { status: 'active' }), 'Department is live')}>Make live</button>
            : <button style={ghost} onClick={() => run(() => api.patch('/departments/' + dept.id, { status: 'draft' }), 'Department paused')}>Pause</button>}
          <button style={{ ...ghost, color: '#B91C1C', marginLeft: 'auto' }}
            onClick={() => window.confirm(`Delete ${dept.name}? Its sub-departments move up a level.`) &&
              run(() => api.delete('/departments/' + dept.id), 'Deleted')}>Delete</button>
        </div>
      </div>

      <div style={card}>
        <div style={label}>Glossary: what words mean in this department</div>
        <Rows rows={terms} setRows={setTerms} fields={[
          { key: 'term', placeholder: 'Term, e.g. ROI', width: 160 },
          { key: 'meaning', placeholder: 'Meaning here, e.g. interest rate charged on loans', flex: 1 }]} />
        <div style={{ marginTop: 8 }}><button style={btn()} onClick={() => run(() => api.put(`/departments/${dept.id}/terms`, { items: terms }), 'Glossary saved')}>Save glossary</button></div>
        {eff && eff.terms.some(t => t.from !== dept.name) && (
          <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>
            Also inherited: {eff.terms.filter(t => t.from !== dept.name).map(t => `${t.term} (${t.from})`).join(', ')}
          </div>
        )}
      </div>

      <div style={card}>
        <div style={label}>Data: the only tables this assistant can read</div>
        <Rows rows={scope} setRows={setScope} fields={[
          { key: 'connector_id', placeholder: 'Connector', width: 170, options: connectors.map(c => ({ value: c.id, label: c.name })) },
          { key: 'schema_name', placeholder: 'schema', width: 110 },
          { key: 'table_name', placeholder: 'table', width: 150 },
          { key: 'row_filter', placeholder: "Row filter (optional), e.g. product_type = 'LOAN'", flex: 1 }]} />
        <div style={{ marginTop: 8 }}><button style={btn()} onClick={() => run(() => api.put(`/departments/${dept.id}/scope`, { items: scope }), 'Data scope saved')}>Save data scope</button></div>
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>
          Enforced in the SQL itself: other tables are blocked and the row filter is always applied.
          {eff && !scope.length && eff.scope.length > 0 && ' Using the parent department\'s data until you set this.'}
        </div>
      </div>

      <div style={card}>
        <div style={label}>Documents this assistant may use</div>
        {sources.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF' }}>Add documents in Business Knowledge first.</div>}
        <div style={{ display: 'grid', gap: 4 }}>
          {sources.map(s => (
            <label key={s.id} style={{ fontSize: 12, display: 'flex', gap: 6, alignItems: 'center' }}>
              <input type="checkbox" checked={docs.includes(s.id)} onChange={e => setDocs(e.target.checked ? [...docs, s.id] : docs.filter(x => x !== s.id))} />
              {s.title} <span style={{ color: '#9CA3AF' }}>({s.kind})</span>
            </label>
          ))}
        </div>
        {sources.length > 0 && <div style={{ marginTop: 8 }}><button style={btn()} onClick={() => run(() => api.put(`/departments/${dept.id}/documents`, { source_ids: docs }), 'Documents saved')}>Save documents</button></div>}
      </div>

      <div style={card}>
        <div style={label}>People in this department</div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
          {people.length === 0 && <span style={{ fontSize: 12, color: '#9CA3AF' }}>No one assigned: everyone can pick this department.</span>}
          {people.map(m => (
            <span key={m.user_key} style={{ fontSize: 12, background: '#F3F4F6', borderRadius: 12, padding: '2px 8px' }}>
              {m.user_key} <span style={{ cursor: 'pointer', color: '#9CA3AF' }}
                onClick={() => run(() => api.post('/departments/members', { email: m.user_key, department_id: dept.id, member: false }), 'Removed')}>✕</span>
            </span>
          ))}
        </div>
        <div style={{ display: 'flex', gap: 6 }}>
          <input style={{ ...input, flex: 1 }} placeholder="Email, or telegram:<chat id>" value={email} onChange={e => setEmail(e.target.value)} />
          <button style={btn()} disabled={!email.trim()} onClick={() => run(async () => { await api.post('/departments/members', { email, department_id: dept.id }); setEmail('') }, 'Added')}>Add</button>
        </div>
      </div>
    </div>
  )
}

export default function DepartmentsTab({ connectors }) {
  const [data, setData] = useState({ departments: [], members: [], whole_business_roles: [], role: 'analyst' })
  const [sources, setSources] = useState([])
  const [selected, setSelected] = useState('')
  const [msg, setMsg] = useState('')
  const [newName, setNewName] = useState('')
  const [newParent, setNewParent] = useState('')
  const [proposeFrom, setProposeFrom] = useState('')
  const [roles, setRoles] = useState('')

  const load = useCallback(async () => {
    try {
      const { data } = await api.get('/departments')
      setData(data)
      setRoles((data.whole_business_roles || []).join(', '))
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }, [])
  useEffect(() => {
    load()
    api.get('/knowledge/sources').then(r => setSources(r.data.sources || [])).catch(() => {})
  }, [load])

  const ordered = useMemo(() => tree(data.departments), [data.departments])
  const admin = data.role === 'admin'
  const current = data.departments.find(d => d.id === selected)

  const add = async () => {
    try {
      const { data: d } = await api.post('/departments', { name: newName, parent_id: newParent || null })
      setNewName(''); setSelected(d.id); setMsg('✓ Added ' + d.name); load()
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const propose = async () => {
    try {
      const { data: r } = await api.post('/departments/propose', { connector_id: proposeFrom })
      setMsg('✓ ' + r.message)
      let n = 0
      const t = setInterval(() => { n += 1; load(); if (n > 24) clearInterval(t) }, 5000)
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const saveRoles = async () => {
    try {
      await api.put('/departments/settings', { whole_business_roles: roles.split(',').map(s => s.trim()).filter(Boolean) })
      setMsg('✓ Whole-business access saved'); load()
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }

  if (!admin) {
    return <div style={{ ...card, fontSize: 13, color: '#6B7280' }}>Only an admin can set up departments. Use <b>💬 Ask AIBridge</b> to talk to your department's assistant.</div>
  }

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
          <input style={{ ...input, width: 200 }} placeholder="New department name" value={newName} onChange={e => setNewName(e.target.value)} />
          <select style={{ ...input, width: 180 }} value={newParent} onChange={e => setNewParent(e.target.value)}>
            <option value="">Top level</option>
            {ordered.map(d => <option key={d.id} value={d.id}>{'— '.repeat(d.depth)}{d.name}</option>)}
          </select>
          <button style={btn()} disabled={!newName.trim()} onClick={add}>+ Add department</button>
          <span style={{ width: 1, height: 24, background: '#E5E7EB', margin: '0 4px' }} />
          <select style={{ ...input, width: 200 }} value={proposeFrom} onChange={e => setProposeFrom(e.target.value)}>
            <option value="">Data source for AI draft…</option>
            {connectors.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button style={btn('#7C3AED')} disabled={!proposeFrom} onClick={propose}>✨ Draft with AI</button>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginTop: 10, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 12, color: '#374151' }}>Roles that can use the <b>whole-business</b> assistant:</span>
          <input style={{ ...input, width: 220 }} value={roles} onChange={e => setRoles(e.target.value)} />
          <button style={ghost} onClick={saveRoles}>Save</button>
        </div>
        <Note msg={msg} />
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>
          Each department's assistant reads questions with the department's own meanings, answers only from its
          data and documents, and says "Sorry, I'm not trained on that" (naming the right department) for anything else.
          Sub-departments inherit their parent's glossary and documents.
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(210px, 260px) 1fr', gap: 14, alignItems: 'start' }}>
        <div style={{ ...card, padding: 10 }}>
          <div style={{ ...label, padding: '0 4px' }}>{data.departments.length} departments</div>
          {ordered.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF', padding: 4 }}>None yet. Add one, or draft them with AI.</div>}
          {ordered.map(d => (
            <div key={d.id} onClick={() => setSelected(d.id)} style={{ padding: '6px 8px', paddingLeft: 8 + d.depth * 14, borderRadius: 6, cursor: 'pointer', background: d.id === selected ? '#EFF6FF' : 'transparent' }}>
              <div style={{ fontSize: 12, fontWeight: 600, display: 'flex', gap: 6, alignItems: 'center' }}>
                {d.name}
                {d.status === 'draft' && <span style={{ fontSize: 9, fontWeight: 700, background: '#FEF3C7', color: '#92400E', borderRadius: 8, padding: '1px 6px' }}>draft</span>}
              </div>
              <div style={{ fontSize: 10, color: '#9CA3AF' }}>{d.terms} terms · {d.tables} tables · {d.documents} docs · {d.members} people</div>
            </div>
          ))}
        </div>
        {current
          ? <Editor key={current.id} dept={current} all={data.departments} connectors={connectors} sources={sources}
              members={data.members} onSaved={load} setMsg={setMsg} />
          : <div style={{ ...card, fontSize: 12, color: '#9CA3AF' }}>Pick a department to edit its glossary, data, documents and people.</div>}
      </div>
    </div>
  )
}
