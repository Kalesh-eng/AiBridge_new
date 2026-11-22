import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import api from '../api/api'

// Data Dictionary tab (Data Governance page): what every table and column means, learned from the data.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const input = { fontSize: 12, padding: '6px 9px', border: '1px solid #D1D5DB', borderRadius: 6, background: '#fff' }
const btn = (bg = '#185FA5', fg = '#fff', border = 'none') => ({
  fontSize: 12, padding: '6px 12px', background: bg, color: fg, border, borderRadius: 6, cursor: 'pointer', fontWeight: 600,
})
const ghost = btn('#fff', '#374151', '1px solid #D1D5DB')
const td = { padding: '6px 8px', borderTop: '1px solid #F3F4F6', verticalAlign: 'top' }
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'

const ROLE_COLOR = {
  fact: ['#EEF2FF', '#4338CA'], dimension: ['#ECFDF5', '#047857'], bridge: ['#FDF4FF', '#A21CAF'],
  staging: ['#F3F4F6', '#4B5563'], log: ['#F3F4F6', '#4B5563'], other: ['#F3F4F6', '#4B5563'],
}
const METHOD = { case: 'Case', spacing: 'Spacing', fuzzy: 'Spelling', ai: 'AI: same meaning', manual: 'Manual' }

function Badge({ children, bg = '#F3F4F6', fg = '#374151', title }) {
  return <span title={title} style={{ fontSize: 10, fontWeight: 700, padding: '2px 7px', borderRadius: 10, background: bg, color: fg, whiteSpace: 'nowrap' }}>{children}</span>
}

function Note({ msg }) {
  if (!msg) return null
  return <div style={{ fontSize: 12, marginTop: 8, color: msg.startsWith('⚠') ? '#B91C1C' : '#15803D' }}>{msg}</div>
}

function pct(c) {
  const total = (c.non_null || 0) + (c.nulls || 0)
  return total ? Math.round(((c.nulls || 0) / total) * 100) : 0
}

async function download(path, filename) {
  const { data } = await api.get(path, { responseType: 'blob' })
  const url = URL.createObjectURL(data)
  const a = document.createElement('a')
  a.href = url; a.download = filename; a.click()
  URL.revokeObjectURL(url)
}

// ─────────────────────────────────────────────────────────── value fixes
function ValueFixes({ maps, admin, onChange, setMsg }) {
  const [edits, setEdits] = useState({})
  const groups = useMemo(() => {
    const g = {}
    maps.forEach(m => { (g[`${m.table_name}.${m.column_name}`] ||= []).push(m) })
    return g
  }, [maps])
  if (!maps.length) return null
  const decide = async (ids, status) => {
    try {
      const { data } = await api.post('/dictionary/value-maps/decide', { ids, status })
      setMsg(`✓ ${data.updated} value fix(es) ${status}${status === 'approved' ? ': applied on the next pipeline run' : ''}`)
      onChange()
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const saveTarget = async (m) => {
    try { await api.patch('/dictionary/value-maps/' + m.id, { canonical_value: edits[m.id] }); onChange() }
    catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const rows = maps.reduce((n, m) => n + (m.rows_affected || 0), 0)
  return (
    <div style={{ ...card, borderColor: '#FCD34D', background: '#FFFDF5' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
        <div style={{ ...label, marginBottom: 0 }}>Value fixes waiting for review ({maps.length} · {rows.toLocaleString()} rows)</div>
        {admin && <>
          <button style={{ ...btn('#15803D'), marginLeft: 'auto' }} onClick={() => decide(maps.map(m => m.id), 'approved')}>✓ Approve all</button>
          <button style={ghost} onClick={() => decide(maps.map(m => m.id), 'rejected')}>Reject all</button>
        </>}
      </div>
      <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 8 }}>
        Approved fixes are applied in staging before every warehouse load and logged to <code>dq_audit_log</code>.
        {!admin && ' Only an admin can approve them.'}
      </div>
      {Object.entries(groups).map(([col, items]) => (
        <div key={col} style={{ marginBottom: 10 }}>
          <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 4 }}>{col}</div>
          <table style={{ borderCollapse: 'collapse', fontSize: 12, width: '100%', tableLayout: 'fixed' }}>
            <colgroup><col style={{ width: 180 }} /><col style={{ width: 24 }} /><col style={{ width: 240 }} /><col style={{ width: 130 }} /><col style={{ width: 90 }} /><col /></colgroup>
            <tbody>{items.map(m => (
              <tr key={m.id}>
                <td style={{ ...td, width: 180 }}><code>{m.raw_value}</code></td>
                <td style={{ ...td, width: 24, color: '#9CA3AF' }}>→</td>
                <td style={{ ...td, width: 240 }}>
                  {admin ? (
                    <span style={{ display: 'flex', gap: 4 }}>
                      <input style={{ ...input, padding: '3px 6px', width: 130 }} value={edits[m.id] ?? m.canonical_value}
                        onChange={e => setEdits({ ...edits, [m.id]: e.target.value })} />
                      {edits[m.id] !== undefined && edits[m.id] !== m.canonical_value &&
                        <button style={{ ...ghost, padding: '3px 8px' }} onClick={() => saveTarget(m)}>Save</button>}
                    </span>
                  ) : <b>{m.canonical_value}</b>}
                </td>
                <td style={td}><Badge bg={m.method === 'ai' ? '#F5F3FF' : '#EFF6FF'} fg={m.method === 'ai' ? '#6D28D9' : '#1D4ED8'}>{METHOD[m.method] || m.method}</Badge></td>
                <td style={{ ...td, color: '#6B7280', whiteSpace: 'nowrap' }}>{(m.rows_affected || 0).toLocaleString()} {m.rows_affected === 1 ? 'row' : 'rows'}</td>
                <td style={{ ...td, textAlign: 'right', whiteSpace: 'nowrap' }}>
                  {admin && <>
                    <button style={{ ...btn('#fff', '#15803D', '1px solid #15803D'), padding: '3px 8px' }} onClick={() => decide([m.id], 'approved')}>Approve</button>
                    <button style={{ ...ghost, padding: '3px 8px', marginLeft: 4 }} onClick={() => decide([m.id], 'rejected')}>Keep as is</button>
                  </>}
                </td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      ))}
    </div>
  )
}

// ───────────────────────────────────────────────────────────── columns
function ColumnRow({ c, meta, onSave }) {
  const [edit, setEdit] = useState(false)
  const [form, setForm] = useState({})
  const start = () => { setForm({ business_name: c.business_name || '', description: c.description || '', semantic_type: c.semantic_type, column_role: c.column_role }); setEdit(true) }
  const save = async () => { await onSave(c.id, form); setEdit(false) }
  const listable = ['category', 'flag', 'geo', 'year', 'code', 'attribute'].includes(c.semantic_type) && (c.distinct_count || 0) <= 200
  const values = c.valid_values?.length ? c.valid_values : (listable ? (c.top_values || []).slice(0, 8).map(t => t.value) : [])
  const range = c.min_value != null && ['measure', 'money', 'count', 'percentage', 'year', 'date', 'datetime'].includes(c.semantic_type)
    && !c.privacy_category ? `${c.min_value} … ${c.max_value}` : null
  return (
    <tr>
      <td style={td}>
        <div style={{ fontWeight: 700, fontFamily: 'monospace', fontSize: 12 }}>{c.column_name}</div>
        <div style={{ fontSize: 10, color: '#9CA3AF' }}>{c.data_type}</div>
      </td>
      <td style={td}>
        {edit ? (
          <div style={{ display: 'grid', gap: 4 }}>
            <select style={input} value={form.semantic_type} onChange={e => setForm({ ...form, semantic_type: e.target.value })}>
              {(meta.semantic_types || []).map(s => <option key={s}>{s}</option>)}
            </select>
            <select style={input} value={form.column_role} onChange={e => setForm({ ...form, column_role: e.target.value })}>
              {(meta.column_roles || []).map(s => <option key={s}>{s}</option>)}
            </select>
          </div>
        ) : (
          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
            <Badge bg="#EFF6FF" fg="#1D4ED8">{c.semantic_type}</Badge>
            {c.column_role === 'key' && <Badge bg="#FEF3C7" fg="#92400E">key</Badge>}
            {c.privacy && <Badge bg={c.privacy.level === 'restricted' ? '#FEF2F2' : '#FFFBEB'} fg={c.privacy.level === 'restricted' ? '#B91C1C' : '#B45309'}
              title={`Data Governance: ${c.privacy.status}`}>🔒 {c.privacy.level}</Badge>}
          </div>
        )}
        {c.references_table && <div style={{ fontSize: 11, color: '#047857', marginTop: 4 }}>→ {c.references_table}.{c.references_column}</div>}
      </td>
      <td style={{ ...td, minWidth: 220 }}>
        {edit ? (
          <div style={{ display: 'grid', gap: 4 }}>
            <input style={input} placeholder="Business name" value={form.business_name} onChange={e => setForm({ ...form, business_name: e.target.value })} />
            <textarea style={{ ...input, minHeight: 54 }} placeholder="What it means" value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} />
          </div>
        ) : (
          <>
            {c.business_name && <div style={{ fontSize: 12, fontWeight: 600 }}>{c.business_name}</div>}
            <div style={{ fontSize: 12, color: c.description ? '#374151' : '#9CA3AF' }}>{c.description || 'No description yet'}</div>
            {(c.edited || []).includes('description') && <div style={{ fontSize: 10, color: '#9CA3AF' }}>edited by a person — kept on rebuild</div>}
          </>
        )}
      </td>
      <td style={{ ...td, fontSize: 11, color: '#4B5563', whiteSpace: 'nowrap' }}>
        <div>{(c.distinct_count ?? 0).toLocaleString()} distinct</div>
        <div style={{ color: pct(c) >= 20 ? '#B45309' : '#4B5563' }}>{pct(c)}% empty</div>
        {range && <div title={range} style={{ maxWidth: 160, overflow: 'hidden', textOverflow: 'ellipsis' }}>{range}</div>}
      </td>
      <td style={{ ...td, fontSize: 11, maxWidth: 260 }}>
        {!c.privacy_category && values.length > 0 && (
          <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
            {values.slice(0, 12).map(v => <span key={v} style={{ background: '#F3F4F6', borderRadius: 4, padding: '1px 5px' }}>{v}</span>)}
            {values.length > 12 && <span style={{ color: '#9CA3AF' }}>+{values.length - 12}</span>}
          </div>
        )}
        {c.values_status === 'approved' && <div style={{ fontSize: 10, color: '#15803D', marginTop: 3 }}>✓ standard values approved</div>}
        {c.values_status === 'proposed' && <div style={{ fontSize: 10, color: '#B45309', marginTop: 3 }}>fixes waiting for review</div>}
        {(c.notes || []).map(n => <div key={n} style={{ fontSize: 10, color: '#B45309', marginTop: 2 }}>⚠ {n}</div>)}
      </td>
      <td style={{ ...td, textAlign: 'right', whiteSpace: 'nowrap' }}>
        {edit ? <>
          <button style={{ ...btn(), padding: '3px 8px' }} onClick={save}>Save</button>
          <button style={{ ...ghost, padding: '3px 8px', marginLeft: 4 }} onClick={() => setEdit(false)}>Cancel</button>
        </> : <button style={{ ...ghost, padding: '3px 8px' }} onClick={start}>Edit</button>}
      </td>
    </tr>
  )
}

function TableDetail({ t, meta, onSaved, setMsg }) {
  const [edit, setEdit] = useState(false)
  const [form, setForm] = useState({})
  useEffect(() => { setEdit(false) }, [t.id])
  const saveTable = async () => {
    try { await api.patch('/dictionary/tables/' + t.id, form); setEdit(false); onSaved() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const saveColumn = async (id, body) => {
    try { await api.patch('/dictionary/columns/' + id, body); onSaved() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const [rbg, rfg] = ROLE_COLOR[t.table_role] || ROLE_COLOR.other
  return (
    <div style={card}>
      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 10, marginBottom: 10 }}>
        <div style={{ flex: 1 }}>
          {edit ? (
            <div style={{ display: 'grid', gap: 6, maxWidth: 640 }}>
              <input style={input} placeholder="Business name" value={form.business_name} onChange={e => setForm({ ...form, business_name: e.target.value })} />
              <textarea style={{ ...input, minHeight: 60 }} placeholder="What this table is for" value={form.description} onChange={e => setForm({ ...form, description: e.target.value })} />
              <div style={{ display: 'flex', gap: 6 }}>
                <input style={{ ...input, flex: 1 }} placeholder="Grain: one row per …" value={form.grain} onChange={e => setForm({ ...form, grain: e.target.value })} />
                <select style={input} value={form.table_role} onChange={e => setForm({ ...form, table_role: e.target.value })}>
                  {(meta.table_roles || []).map(s => <option key={s}>{s}</option>)}
                </select>
              </div>
              <div><button style={btn()} onClick={saveTable}>Save</button> <button style={ghost} onClick={() => setEdit(false)}>Cancel</button></div>
            </div>
          ) : (
            <>
              <div style={{ fontSize: 15, fontWeight: 700 }}>
                {t.business_name || t.table_name} <span style={{ fontFamily: 'monospace', fontSize: 12, color: '#6B7280', fontWeight: 500 }}>{t.schema_name}.{t.table_name}</span>
              </div>
              <div style={{ fontSize: 12, color: t.description ? '#374151' : '#9CA3AF', marginTop: 4 }}>{t.description || 'No description yet: build again with the AI connected, or add one.'}</div>
              <div style={{ display: 'flex', gap: 6, marginTop: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                <Badge bg={rbg} fg={rfg}>{t.table_role}</Badge>
                <span style={{ fontSize: 11, color: '#6B7280' }}>{(t.row_count || 0).toLocaleString()} rows</span>
                {t.grain && <span style={{ fontSize: 11, color: '#6B7280' }}>· {t.grain}</span>}
                {(t.primary_key || []).length > 0 && <span style={{ fontSize: 11, color: '#6B7280' }}>· key: {t.primary_key.join(', ')}</span>}
                {(t.notes || []).map(n => <span key={n} style={{ fontSize: 11, color: '#B45309' }}>· {n}</span>)}
              </div>
            </>
          )}
        </div>
        {!edit && <button style={ghost} onClick={() => { setForm({ business_name: t.business_name || '', description: t.description || '', grain: t.grain || '', table_role: t.table_role }); setEdit(true) }}>Edit table</button>}
      </div>
      <div style={{ overflowX: 'auto' }}>
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead><tr style={{ textAlign: 'left', fontSize: 11, color: '#6B7280' }}>
            {['Column', 'Meaning', 'Description', 'Profile', 'Values', ''].map(h => <th key={h} style={{ padding: '6px 8px', fontWeight: 600 }}>{h}</th>)}
          </tr></thead>
          <tbody>{t.columns.map(c => <ColumnRow key={c.id} c={c} meta={meta} onSave={saveColumn} />)}</tbody>
        </table>
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────── tab
export default function DataDictionaryTab({ connectors, connectorId, setConnectorId }) {
  const [schema, setSchema] = useState('')
  const [tables, setTables] = useState([])
  const [maps, setMaps] = useState([])
  const [sources, setSources] = useState([])
  const [meta, setMeta] = useState({})
  const [selected, setSelected] = useState('')
  const [filter, setFilter] = useState('')
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  const [role, setRole] = useState('analyst')
  const poll = useRef(null)
  const connector = connectors.find(c => c.id === connectorId)

  const load = useCallback(async () => {
    try {
      const s = await api.get('/dictionary/sources')
      setSources(s.data.sources || [])
      if (!connectorId) { setTables([]); setMaps([]); return }
      const q = `connector_id=${encodeURIComponent(connectorId)}${schema ? '&schema=' + encodeURIComponent(schema) : ''}`
      const [d, m] = await Promise.all([api.get('/dictionary?' + q), api.get('/dictionary/value-maps?status=proposed&' + q)])
      setTables(d.data.tables || [])
      setMaps(m.data.value_maps || [])
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }, [connectorId, schema])

  useEffect(() => {
    api.get('/dictionary/meta').then(r => setMeta(r.data)).catch(() => {})
    api.get('/privacy/me').then(r => setRole(r.data.role)).catch(() => {})
    return () => clearInterval(poll.current)
  }, [])
  useEffect(() => { load() }, [load])
  useEffect(() => { if (tables.length && !tables.find(t => t.id === selected)) setSelected(tables[0].id) }, [tables, selected])

  const build = async () => {
    setMsg(''); setBusy(true)
    try {
      const { data } = await api.post('/dictionary/build', { connector_id: connectorId, schema_name: schema || null })
      if (data.mode === 'agent') {
        setMsg('✓ Quinn is profiling the source and writing descriptions. Value fixes will appear here and in Mission Control → HIL Queue.')
        clearInterval(poll.current)
        let n = 0
        poll.current = setInterval(() => { n += 1; load(); if (n >= 40) clearInterval(poll.current) }, 5000)
      } else {
        setMsg(`✓ Profiled ${data.tables.length} table(s): ${data.relationships.length} link(s), ${data.value_maps.length} value fix(es) to review`)
        load()
      }
    } catch (e) { setMsg('⚠ ' + err(e)) }
    setBusy(false)
  }

  const shown = tables.filter(t => !filter || `${t.table_name} ${t.business_name || ''}`.toLowerCase().includes(filter.toLowerCase()))
  const current = tables.find(t => t.id === selected)
  const cols = tables.reduce((n, t) => n + t.columns.length, 0)
  const described = tables.reduce((n, t) => n + t.columns.filter(c => c.description).length, 0)
  const q = `connector_id=${encodeURIComponent(connectorId)}${schema ? '&schema=' + encodeURIComponent(schema) : ''}`
  const fileBase = `data_dictionary_${schema || connector?.source_schema || 'source'}`

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <select value={connectorId} onChange={e => { setConnectorId(e.target.value); setSchema('') }} style={{ ...input, minWidth: 260 }}>
            <option value="">Choose a data source…</option>
            {connectors.map(c => <option key={c.id} value={c.id}>{c.name} ({c.source_schema || c.database_name})</option>)}
          </select>
          <input style={{ ...input, width: 150 }} placeholder={`schema (${connector?.source_schema || 'default'})`} value={schema}
            onChange={e => setSchema(e.target.value.trim())} title="Leave empty for the connector's own schema; use the warehouse schema to document the warehouse" />
          <button style={btn()} disabled={!connectorId || busy} onClick={build}>📖 {tables.length ? 'Rebuild' : 'Build'} dictionary</button>
          {tables.length > 0 && <>
            <button style={ghost} onClick={() => download('/dictionary/export?format=csv&' + q, fileBase + '.csv').catch(e => setMsg('⚠ ' + err(e)))}>⬇ CSV</button>
            <button style={ghost} onClick={() => download('/dictionary/export?format=md&' + q, fileBase + '.md').catch(e => setMsg('⚠ ' + err(e)))}>⬇ Markdown</button>
            <button style={ghost} onClick={load}>↻ Refresh</button>
          </>}
        </div>
        <Note msg={msg} />
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>
          Quinn reads every column (counts, empty values, distinct values, ranges), works out what it means and how tables link,
          and proposes fixes for values that mean the same thing (case, spelling, synonyms). The AI writes plain-language
          descriptions from your Business Knowledge; sensitive examples are never sent. Sarah uses the dictionary when writing SQL.
          Your edits are kept when you rebuild.
        </div>
        {sources.length > 0 && (
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 10 }}>
            {sources.map(s => {
              const name = connectors.find(c => c.id === s.connector_id)?.name || s.connector_id
              const on = s.connector_id === connectorId && (!schema || schema === s.schema_name)
              return (
                <button key={s.connector_id + s.schema_name} onClick={() => { setConnectorId(s.connector_id); setSchema(s.schema_name) }}
                  style={{ ...ghost, fontWeight: 500, background: on ? '#EFF6FF' : '#fff', borderColor: on ? '#93C5FD' : '#D1D5DB' }}>
                  {name} / {s.schema_name} · {s.tables} tables{s.pending_fixes > 0 ? ` · ${s.pending_fixes} to review` : ''}
                </button>
              )
            })}
          </div>
        )}
      </div>

      <ValueFixes maps={maps} admin={role === 'admin'} onChange={load} setMsg={setMsg} />

      {connectorId && tables.length === 0 && (
        <div style={{ ...card, fontSize: 12, color: '#9CA3AF' }}>No dictionary for this source yet. Click <b>Build dictionary</b>.</div>
      )}

      {tables.length > 0 && (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(200px, 260px) 1fr', gap: 14, alignItems: 'start' }}>
          <div style={{ ...card, padding: 10 }}>
            <div style={{ ...label, padding: '0 4px' }}>{tables.length} tables · {described}/{cols} columns described</div>
            <input style={{ ...input, width: '100%', boxSizing: 'border-box', marginBottom: 6 }} placeholder="Filter tables…" value={filter} onChange={e => setFilter(e.target.value)} />
            <div style={{ maxHeight: 560, overflowY: 'auto' }}>
              {shown.map(t => {
                const [bg, fg] = ROLE_COLOR[t.table_role] || ROLE_COLOR.other
                const pending = maps.filter(m => m.table_name === t.table_name).length
                return (
                  <div key={t.id} onClick={() => setSelected(t.id)} style={{ padding: '7px 8px', borderRadius: 6, cursor: 'pointer',
                    background: t.id === selected ? '#EFF6FF' : 'transparent', marginBottom: 2 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span style={{ fontSize: 12, fontWeight: 600, fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis' }}>{t.table_name}</span>
                      {pending > 0 && <Badge bg="#FEF3C7" fg="#92400E">{pending}</Badge>}
                    </div>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginTop: 2 }}>
                      <Badge bg={bg} fg={fg}>{t.table_role}</Badge>
                      <span style={{ fontSize: 10, color: '#9CA3AF' }}>{(t.row_count || 0).toLocaleString()} rows · {t.columns.length} cols</span>
                    </div>
                  </div>
                )
              })}
            </div>
          </div>
          {current && <TableDetail t={current} meta={meta} onSaved={load} setMsg={setMsg} />}
        </div>
      )}
    </div>
  )
}
