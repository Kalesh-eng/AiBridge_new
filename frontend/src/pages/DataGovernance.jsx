import { useCallback, useEffect, useState } from 'react'
import { PageHeader, PageBody } from '../components/Layout'
import api from '../api/api'
import DataDictionaryTab from './DataDictionaryTab'
import DepartmentsTab from './DepartmentsTab'
import DepartmentTestTab from './DepartmentTestTab'
import ConversationsTab from './ConversationsTab'

// Data Governance: sensitive-data masking, data dictionary, client business knowledge and specialist agents.

const card = { border: '1px solid #E5E7EB', borderRadius: 10, padding: '14px 16px', background: '#fff' }
const label = { fontSize: 10, fontWeight: 700, color: '#6B7280', textTransform: 'uppercase', letterSpacing: '0.06em', marginBottom: 8 }
const input = { fontSize: 12, padding: '7px 10px', border: '1px solid #D1D5DB', borderRadius: 6, background: '#fff' }
const btn = (bg = '#185FA5', fg = '#fff', border = 'none') => ({
  fontSize: 12, padding: '7px 14px', background: bg, color: fg, border, borderRadius: 6, cursor: 'pointer', fontWeight: 600,
})
const LEVEL = {
  restricted: { bg: '#FEF2F2', fg: '#B91C1C', text: 'Restricted' },
  confidential: { bg: '#FFFBEB', fg: '#B45309', text: 'Confidential' },
  internal: { bg: '#EFF6FF', fg: '#1D4ED8', text: 'Internal' },
  public: { bg: '#F3F4F6', fg: '#4B5563', text: 'Public' },
}
const STATUS = {
  pending: { fg: '#B45309', text: 'Waiting for approval' },
  active: { fg: '#15803D', text: 'Masking on' },
  rejected: { fg: '#6B7280', text: 'Not sensitive' },
  off: { fg: '#6B7280', text: 'Off' },
}
const err = (e) => e?.response?.data?.detail || e?.message || 'Something went wrong'
const METHOD_TEXT = {
  encrypt: 'encrypt — warehouse holds only ciphertext',
  partial: 'partial mask', redact: 'redact', tokenize: 'tokenize', generalize: 'generalize', none: 'none',
}
const OUTCOME = {
  revealed: { fg: '#15803D', text: 'Revealed' }, bad_password: { fg: '#B91C1C', text: 'Wrong password' },
  denied_role: { fg: '#B91C1C', text: 'Role not allowed' }, locked: { fg: '#B91C1C', text: 'Locked' },
  rate_limited: { fg: '#B45309', text: 'Hourly limit' }, failed: { fg: '#B45309', text: 'Could not decrypt' },
  keys_shredded: { fg: '#7C2D12', text: 'Keys shredded' },
}

function Badge({ children, bg, fg }) {
  return <span style={{ fontSize: 10, fontWeight: 700, padding: '2px 8px', borderRadius: 10, background: bg, color: fg }}>{children}</span>
}

function Note({ msg }) {
  if (!msg) return null
  const bad = msg.startsWith('⚠')
  return <div style={{ fontSize: 12, marginTop: 8, color: bad ? '#B91C1C' : '#15803D' }}>{msg}</div>
}

function MiniTable({ title, columns, rows, highlight = [] }) {
  return (
    <div style={{ flex: 1, minWidth: 260 }}>
      <div style={{ ...label, marginBottom: 4 }}>{title}</div>
      <div style={{ overflowX: 'auto', border: '1px solid #E5E7EB', borderRadius: 6 }}>
        <table style={{ borderCollapse: 'collapse', fontSize: 11, width: '100%' }}>
          <thead><tr>{columns.map(c => (
            <th key={c} style={{ textAlign: 'left', padding: '5px 8px', background: highlight.includes(c) ? '#FFFBEB' : '#F9FAFB', whiteSpace: 'nowrap' }}>{c}</th>
          ))}</tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={i}>{r.map((v, j) => (
              <td key={j} style={{ padding: '4px 8px', borderTop: '1px solid #F3F4F6', whiteSpace: 'nowrap' }}>{v === null ? '—' : String(v)}</td>
            ))}</tr>
          ))}</tbody>
        </table>
      </div>
    </div>
  )
}

// ─────────────────────────────────────────────────────────────── Privacy tab
function PrivacyTab({ connectors, connectorId, setConnectorId }) {
  const [me, setMe] = useState({ role: 'analyst', methods: [] })
  const [policies, setPolicies] = useState([])
  const [msg, setMsg] = useState('')
  const [previewTable, setPreviewTable] = useState('')
  const [preview, setPreview] = useState(null)
  const admin = me.role === 'admin'

  const load = useCallback(async () => {
    if (!connectorId) { setPolicies([]); return }
    try {
      const { data } = await api.get('/privacy/policies?connector_id=' + connectorId)
      setPolicies(data.policies || [])
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }, [connectorId])

  useEffect(() => { api.get('/privacy/me').then(r => setMe(r.data)).catch(() => {}) }, [])
  useEffect(() => { load(); setPreview(null); setPreviewTable('') }, [load])

  const scan = async () => {
    setMsg('')
    try {
      const { data } = await api.post('/privacy/scan', { connector_id: connectorId })
      if (data.mode === 'agent') setMsg('✓ Quinn is scanning. Approve the result in Mission Control → HIL Queue, then refresh here.')
      else { setMsg(`✓ Scanned ${data.columns} columns: ${data.found.length} sensitive. Review and approve below.`); load() }
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const patch = async (id, body) => {
    try { await api.patch('/privacy/policies/' + id, body); load() } catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const approveAll = async () => {
    const ids = policies.filter(p => p.status === 'pending').map(p => p.id)
    try { const { data } = await api.post('/privacy/policies/activate', { ids }); setMsg(`✓ Masking on for ${data.activated} column(s)`); load() }
    catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const runPreview = async (table) => {
    setPreviewTable(table); setPreview(null)
    if (!table) return
    try { const { data } = await api.post('/privacy/preview', { connector_id: connectorId, table }); setPreview(data) }
    catch (e) { setMsg('⚠ ' + err(e)) }
  }
  const tables = [...new Set(policies.map(p => p.table_name))]
  const pendingCount = policies.filter(p => p.status === 'pending').length

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <div style={card}>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <select value={connectorId} onChange={e => setConnectorId(e.target.value)} style={{ ...input, minWidth: 260 }}>
            <option value="">Choose a data source…</option>
            {connectors.map(c => <option key={c.id} value={c.id}>{c.name} ({c.source_schema || c.database_name})</option>)}
          </select>
          <button style={btn()} disabled={!connectorId} onClick={scan}>🔍 Scan for sensitive data</button>
          <span style={{ marginLeft: 'auto', fontSize: 11, color: '#6B7280' }}>
            You are <b>{{ admin: 'Admin', compliance: 'Compliance', management: 'Management' }[me.role] || 'Analyst'}</b> — {admin
              ? 'you see confidential values; restricted values are always masked.'
              : 'confidential and restricted values are masked for you.'}{me.can_reveal ? ' You can reveal encrypted values (logged).' : ''}
          </span>
        </div>
        <Note msg={msg} />
        <div style={{ fontSize: 11, color: '#6B7280', marginTop: 8 }}>
          The AI provider never receives raw sensitive values. Restricted columns (PAN, Aadhaar, cards, bank accounts) are
          encrypted in memory while the data is extracted, so staging and the warehouse only ever hold encrypted values.
        </div>
      </div>

      {connectorId && (
        <div style={card}>
          <div style={{ display: 'flex', alignItems: 'center', marginBottom: 10 }}>
            <div style={label}>Sensitive columns ({policies.length})</div>
            {admin && pendingCount > 0 && (
              <button style={{ ...btn('#15803D'), marginLeft: 'auto' }} onClick={approveAll}>✓ Approve all {pendingCount} suggestions</button>
            )}
          </div>
          {policies.length === 0 ? (
            <div style={{ fontSize: 12, color: '#9CA3AF' }}>Nothing tagged yet. Run a scan.</div>
          ) : (
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
              <thead><tr style={{ textAlign: 'left', color: '#6B7280' }}>
                {['Column', 'Type', 'Level', 'Masking', 'In warehouse', 'Status', ''].map(h => <th key={h} style={{ padding: '6px 8px', fontWeight: 600 }}>{h}</th>)}
              </tr></thead>
              <tbody>{policies.map(p => {
                const lv = LEVEL[p.level] || LEVEL.internal
                const st = STATUS[p.status] || STATUS.off
                return (
                  <tr key={p.id} style={{ borderTop: '1px solid #F3F4F6' }}>
                    <td style={{ padding: '6px 8px' }}><b>{p.table_name}</b>.{p.column_name}</td>
                    <td style={{ padding: '6px 8px' }}>{p.label}{p.detected_by ? <span style={{ color: '#9CA3AF' }}> · by {p.detected_by}</span> : null}</td>
                    <td style={{ padding: '6px 8px' }}><Badge bg={lv.bg} fg={lv.fg}>{lv.text}</Badge></td>
                    <td style={{ padding: '6px 8px' }}>
                      {admin ? (
                        <select value={p.method} onChange={e => patch(p.id, { method: e.target.value })} style={{ ...input, padding: '3px 6px' }}>
                          {(me.methods || []).filter(m => m !== 'encrypt' || me.encryption_available !== false)
                            .map(m => <option key={m} value={m}>{METHOD_TEXT[m] || m}</option>)}
                        </select>
                      ) : (METHOD_TEXT[p.method] || p.method)}
                    </td>
                    <td style={{ padding: '6px 8px' }}>
                      <label style={{ fontSize: 11, cursor: admin ? 'pointer' : 'default' }}>
                        <input type="checkbox" checked={!!p.mask_at_load} disabled={!admin || p.method === 'encrypt'}
                          title={p.method === 'encrypt' ? 'Encrypted columns are always protected at load' : ''}
                          onChange={e => patch(p.id, { mask_at_load: e.target.checked })} /> {p.method === 'encrypt' ? '🔐 encrypted at load' : 'mask at load'}
                      </label>
                    </td>
                    <td style={{ padding: '6px 8px', color: st.fg, fontWeight: 600 }}>{st.text}</td>
                    <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>
                      {admin && p.status !== 'active' && <button style={btn('#fff', '#15803D', '1px solid #15803D')} onClick={() => patch(p.id, { status: 'active' })}>Mask</button>}
                      {admin && p.status === 'active' && <button style={btn('#fff', '#6B7280', '1px solid #D1D5DB')} onClick={() => patch(p.id, { status: 'off' })}>Turn off</button>}
                      {admin && p.status === 'pending' && <button style={{ ...btn('#fff', '#6B7280', '1px solid #D1D5DB'), marginLeft: 4 }} onClick={() => patch(p.id, { status: 'rejected' })}>Not sensitive</button>}
                    </td>
                  </tr>
                )
              })}</tbody>
            </table>
          )}
        </div>
      )}

      {tables.length > 0 && (
        <div style={card}>
          <div style={label}>Preview: who sees what</div>
          <select value={previewTable} onChange={e => runPreview(e.target.value)} style={input}>
            <option value="">Choose a table…</option>
            {tables.map(t => <option key={t} value={t}>{t}</option>)}
          </select>
          {preview && (
            <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', marginTop: 12 }}>
              <MiniTable title={`You (${preview.role})`} columns={preview.columns} rows={preview.you} highlight={preview.masked_for_analyst} />
              <MiniTable title="An analyst" columns={preview.columns} rows={preview.analyst} highlight={preview.masked_for_analyst} />
              <MiniTable title="The AI provider" columns={preview.columns} rows={preview.ai} highlight={preview.masked_for_analyst} />
            </div>
          )}
        </div>
      )}

      {me.can_reveal && <EncryptionPanel admin={admin} />}
    </div>
  )
}

// ──────────────────────────────────────────── Encryption: reveal, audit log, keys
function EncryptionPanel({ admin }) {
  const [info, setInfo] = useState(null)
  const [log, setLog] = useState({ entries: [], chain: null })
  const [form, setForm] = useState({ value: '', reason: '', password: '' })
  const [shown, setShown] = useState(null)
  const [left, setLeft] = useState(0)
  const [msg, setMsg] = useState('')
  const [shred, setShred] = useState({ workspace: '', confirm: '', password: '' })
  const [keyPw, setKeyPw] = useState('')
  const [keyBusy, setKeyBusy] = useState('')

  const load = useCallback(async () => {
    try {
      const [a, b] = await Promise.all([api.get('/privacy/encryption'), api.get('/privacy/reveal-log?limit=50')])
      setInfo(a.data); setLog(b.data)
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }, [])
  useEffect(() => { load() }, [load])

  // a revealed value stays on screen for 30 seconds, then is wiped from memory
  useEffect(() => {
    if (!shown) return
    if (left <= 0) { setShown(null); return }
    const t = setTimeout(() => setLeft(left - 1), 1000)
    return () => clearTimeout(t)
  }, [shown, left])
  useEffect(() => () => setShown(null), [])

  const reveal = async () => {
    setMsg(''); setShown(null)
    try {
      const { data } = await api.post('/privacy/reveal', form)
      setShown(data); setLeft(data.show_seconds || 30)
      setForm(f => ({ ...f, password: '' }))
    } catch (e) { setMsg('⚠ ' + err(e)); setForm(f => ({ ...f, password: '' })) }
    load()
  }
  const doShred = async () => {
    setMsg('')
    try {
      const { data } = await api.post('/privacy/keys/shred', shred)
      setMsg(`✓ ${data.shredded_keys} key(s) destroyed. Values encrypted for ${shred.workspace} can never be revealed again.`)
      setShred({ workspace: '', confirm: '', password: '' })
    } catch (e) { setMsg('⚠ ' + err(e)); setShred(s => ({ ...s, password: '' })) }
    load()
  }
  const keyAction = async (what) => {
    setMsg(''); setKeyBusy(what)
    try {
      const { data } = await api.post(`/privacy/keys/${what}`, { password: keyPw })
      const failed = (data.failed || []).length ? ` ⚠ ${data.failed.length} key(s) couldn't be read and were left as they were: ${data.failed.join('; ')}` : ''
      setMsg(what === 'migrate'
        ? `✓ ${data.moved} key(s) moved to ${kp?.provider === 'vault' ? 'Vault' : kp?.provider}.${failed}`
        : `✓ ${data.rewrapped} of ${data.keys} key(s) re-wrapped with the newest Vault key.${failed}`)
    } catch (e) { setMsg('⚠ ' + err(e)) }
    setKeyPw(''); setKeyBusy(''); load()
  }
  const kp = info?.key_provider
  const workspaces = Object.entries(info?.workspaces || {}).filter(([, w]) => (w.keys || []).length)

  return (
    <>
      <div style={card}>
        <div style={label}>🔓 Reveal an encrypted value</div>
        <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 10 }}>
          Every reveal is recorded with your name and reason, and needs your password. Allowed roles: {(info?.reveal_roles || []).join(', ')}.
        </div>
        <div style={{ display: 'grid', gap: 8, maxWidth: 640 }}>
          <input style={input} placeholder="Encrypted value (starts with enc:)" value={form.value}
            onChange={e => setForm({ ...form, value: e.target.value })} />
          <input style={input} placeholder="Reason, e.g. fraud case FR-2291 (required)" value={form.reason}
            onChange={e => setForm({ ...form, reason: e.target.value })} />
          <div style={{ display: 'flex', gap: 8 }}>
            <input style={{ ...input, flex: 1 }} type="password" autoComplete="current-password" placeholder="Your password"
              value={form.password} onChange={e => setForm({ ...form, password: e.target.value })} />
            <button style={btn('#7C2D12')} disabled={!form.value || form.reason.trim().length < 10 || !form.password} onClick={reveal}>Reveal</button>
          </div>
        </div>
        {shown && (
          <div style={{ marginTop: 12, padding: '10px 12px', border: '1px solid #FCA5A5', background: '#FEF2F2', borderRadius: 8, maxWidth: 640 }}>
            <div style={{ fontSize: 11, color: '#B91C1C', marginBottom: 4 }}>{shown.category} · hidden again in {left}s · logged as #{shown.log_id}</div>
            <div style={{ fontFamily: 'monospace', fontSize: 15, fontWeight: 700, userSelect: 'all' }}>{shown.value}</div>
            <button style={{ ...btn('#fff', '#6B7280', '1px solid #D1D5DB'), marginTop: 8 }} onClick={() => setShown(null)}>Hide now</button>
          </div>
        )}
        <Note msg={msg} />
      </div>

      <div style={card}>
        <div style={{ display: 'flex', alignItems: 'center', marginBottom: 8 }}>
          <div style={label}>Reveal audit log</div>
          {log.chain && (
            <span style={{ marginLeft: 'auto' }}>
              {log.chain.ok
                ? <Badge bg="#F0FDF4" fg="#15803D">✓ Untampered ({log.chain.entries} entries)</Badge>
                : <Badge bg="#FEF2F2" fg="#B91C1C">⚠ Log was altered at entry #{log.chain.broken_at}</Badge>}
            </span>
          )}
        </div>
        {log.entries.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No reveals yet.</div> : (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
            <thead><tr style={{ textAlign: 'left', color: '#6B7280' }}>
              {['When', 'Who', 'Type', 'Value ref', 'Reason', 'Result'].map(h => <th key={h} style={{ padding: '6px 8px', fontWeight: 600 }}>{h}</th>)}
            </tr></thead>
            <tbody>{log.entries.map(e => {
              const o = OUTCOME[e.outcome] || { fg: '#6B7280', text: e.outcome }
              return (
                <tr key={e.id} style={{ borderTop: '1px solid #F3F4F6' }}>
                  <td style={{ padding: '6px 8px', whiteSpace: 'nowrap' }}>{new Date(e.at).toLocaleString()}</td>
                  <td style={{ padding: '6px 8px' }}>{e.email} <span style={{ color: '#9CA3AF' }}>({e.role})</span></td>
                  <td style={{ padding: '6px 8px' }}>{e.category || '—'}</td>
                  <td style={{ padding: '6px 8px', fontFamily: 'monospace', fontSize: 11 }}>{e.value_ref || '—'}</td>
                  <td style={{ padding: '6px 8px' }}>{e.reason}</td>
                  <td style={{ padding: '6px 8px', color: o.fg, fontWeight: 600 }}>{o.text}</td>
                </tr>
              )
            })}</tbody>
          </table>
        )}
      </div>

      <div style={card}>
        <div style={label}>🔑 Encryption keys</div>
        {kp && (
          <div style={{ fontSize: 12, padding: '8px 10px', borderRadius: 8, marginBottom: 10,
            background: kp.provider === 'vault' ? (kp.vault?.ok ? '#F0FDF4' : '#FEF2F2') : '#F9FAFB' }}>
            {kp.provider === 'vault' ? (
              kp.vault?.ok
                ? <>🔐 <b>HashiCorp Vault</b> holds the master key: {kp.vault.address} · {kp.vault.mount}/{kp.vault.key?.name} · key
                  version {kp.vault.key?.latest_version} · signed in with {kp.vault.auth}{kp.vault.namespace ? ` · namespace ${kp.vault.namespace}` : ''} · <b style={{ color: '#15803D' }}>✓ connected</b></>
                : <>🔐 <b>HashiCorp Vault</b>{kp.vault?.address ? ` (${kp.vault.address})` : ''}: <b style={{ color: '#B91C1C' }}>⚠ {kp.vault?.error}</b>.
                  New values can't be encrypted and pipelines with encrypted columns stop until this is fixed.</>
            ) : (
              <>🗝️ <b>Local key file</b>{kp.local_key_file ? <> at <code>{kp.local_key_file}</code></> : ' (from AIBRIDGE_MASTER_KEY)'}. Back it up:
                without it nothing encrypted can be revealed. For production, move the master key into HashiCorp Vault
                (<code>AIBRIDGE_KEY_PROVIDER=vault</code>, see DATA_GOVERNANCE.md).</>
            )}
          </div>
        )}
        <div style={{ fontSize: 11, color: '#6B7280', marginBottom: 10 }}>
          Each workspace has its own data key, stored only wrapped (locked) by the master key.
        </div>
        {admin && kp && (kp.to_migrate > 0 || kp.provider === 'vault') && (
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 10, padding: '8px 10px', border: '1px dashed #D1D5DB', borderRadius: 8 }}>
            <input style={{ ...input, width: 180 }} type="password" autoComplete="current-password" placeholder="Your password"
              value={keyPw} onChange={e => setKeyPw(e.target.value)} />
            {kp.to_migrate > 0 && (
              <button style={btn('#185FA5')} disabled={!keyPw || !!keyBusy} onClick={() => keyAction('migrate')}>
                {keyBusy === 'migrate' ? '⏳' : '↪'} Move {kp.to_migrate} key(s) to {kp.provider === 'vault' ? 'Vault' : kp.provider}
              </button>
            )}
            {kp.provider === 'vault' && kp.vault?.ok && (
              <button style={btn('#fff', '#185FA5', '1px solid #185FA5')} disabled={!keyPw || !!keyBusy} onClick={() => keyAction('rewrap')}
                title="After rotating the key in Vault (vault write -f transit/keys/aibridge/rotate)">
                {keyBusy === 'rewrap' ? '⏳' : '🔄'} Re-wrap with the newest Vault key
              </button>
            )}
            <span style={{ fontSize: 11, color: '#6B7280' }}>Only the lock around each data key changes; encrypted values stay as they are.</span>
          </div>
        )}
        {workspaces.length === 0 ? <div style={{ fontSize: 12, color: '#9CA3AF' }}>No keys yet: one is created the first time a pipeline encrypts a column.</div> : (
          <table style={{ borderCollapse: 'collapse', fontSize: 12 }}>
            <thead><tr style={{ textAlign: 'left', color: '#6B7280' }}>
              {['Workspace', 'Key version', 'Created', 'State'].map(h => <th key={h} style={{ padding: '6px 8px', fontWeight: 600 }}>{h}</th>)}
            </tr></thead>
            <tbody>{workspaces.flatMap(([ws, w]) => w.keys.map(k => (
              <tr key={ws + k.version} style={{ borderTop: '1px solid #F3F4F6' }}>
                <td style={{ padding: '6px 8px', fontFamily: 'monospace' }}>{ws}</td>
                <td style={{ padding: '6px 8px' }}>v{k.version}</td>
                <td style={{ padding: '6px 8px' }}>{k.created_at ? new Date(k.created_at).toLocaleDateString() : '—'}</td>
                <td style={{ padding: '6px 8px', fontWeight: 600, color: k.shredded ? '#B91C1C' : '#15803D' }}>{k.shredded ? 'Shredded' : 'Active'}</td>
              </tr>
            )))}</tbody>
          </table>
        )}
        {admin && workspaces.length > 0 && (
          <details style={{ marginTop: 12 }}>
            <summary style={{ fontSize: 12, color: '#B91C1C', cursor: 'pointer', fontWeight: 600 }}>Crypto-shred a workspace (irreversible)</summary>
            <div style={{ fontSize: 11, color: '#6B7280', margin: '8px 0' }}>
              Destroys the workspace's keys. Every value encrypted for it, in every table and backup, becomes permanently unreadable.
              Use when a client leaves or asks for erasure.
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <select style={input} value={shred.workspace} onChange={e => setShred({ ...shred, workspace: e.target.value, confirm: '' })}>
                <option value="">Workspace…</option>
                {workspaces.map(([ws]) => <option key={ws} value={ws}>{ws}</option>)}
              </select>
              <input style={input} placeholder={shred.workspace ? `Type: SHRED ${shred.workspace}` : 'Confirmation'} value={shred.confirm}
                onChange={e => setShred({ ...shred, confirm: e.target.value })} />
              <input style={input} type="password" autoComplete="current-password" placeholder="Your password" value={shred.password}
                onChange={e => setShred({ ...shred, password: e.target.value })} />
              <button style={btn('#B91C1C')} disabled={!shred.workspace || shred.confirm !== `SHRED ${shred.workspace}` || !shred.password}
                onClick={doShred}>Destroy keys</button>
            </div>
          </details>
        )}
      </div>
    </>
  )
}

// ─────────────────────────────────────────────────────── Knowledge tab
function KnowledgeTab({ connectors, connectorId, setConnectorId }) {
  const [sources, setSources] = useState([])
  const [kpis, setKpis] = useState([])
  const [agents, setAgents] = useState([])
  const [url, setUrl] = useState('')
  const [kpi, setKpi] = useState({ name: '', formula: '', unit: '', target: '', alert_threshold: '', description: '' })
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    try {
      const [s, k, a] = await Promise.all([api.get('/knowledge/sources'), api.get('/knowledge/kpis'), api.get('/knowledge/agents')])
      setSources(s.data.sources || []); setKpis(k.data.kpis || []); setAgents(a.data.agents || [])
    } catch (e) { setMsg('⚠ ' + err(e)) }
  }, [])
  useEffect(() => { load() }, [load])

  const run = async (fn, ok) => {
    setBusy(true); setMsg('')
    try { const r = await fn(); setMsg('✓ ' + (typeof ok === 'function' ? ok(r.data) : ok)); load() }
    catch (e) { setMsg('⚠ ' + err(e)) }
    setBusy(false)
  }
  const upload = (file) => {
    if (!file) return
    const form = new FormData(); form.append('file', file)
    run(() => api.post('/knowledge/upload', form), d => `Added ${d.title} (${d.chunks} passages)`)
  }
  const addKpi = () => run(() => api.post('/knowledge/kpis', kpi), d => `KPI saved: ${d.name}`)
    .then(() => setKpi({ name: '', formula: '', unit: '', target: '', alert_threshold: '', description: '' }))
  const active = agents.filter(a => a.status === 'active')
  const proposed = agents.filter(a => a.status === 'proposed')

  return (
    <div style={{ display: 'grid', gap: 14 }}>
      <Note msg={msg} />
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(340px, 1fr))', gap: 14 }}>
        <div style={card}>
          <div style={label}>1 · Business material</div>
          <div style={{ display: 'grid', gap: 8 }}>
            <label style={{ fontSize: 12 }}>📄 Upload a document (PDF, Word, text, CSV)
              <input type="file" accept=".pdf,.docx,.txt,.md,.csv,.json,.html" disabled={busy}
                onChange={e => { upload(e.target.files[0]); e.target.value = '' }} style={{ display: 'block', marginTop: 4, fontSize: 11 }} />
            </label>
            <div style={{ display: 'flex', gap: 6 }}>
              <input style={{ ...input, flex: 1 }} placeholder="🌐 Company website, e.g. https://client.com" value={url} onChange={e => setUrl(e.target.value)} />
              <button style={btn()} disabled={busy || !url.trim()} onClick={() => run(() => api.post('/knowledge/website', { url }), d => `Read ${d.pages} page(s)`)}>Read</button>
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              <select value={connectorId} onChange={e => setConnectorId(e.target.value)} style={{ ...input, flex: 1 }}>
                <option value="">🗄️ Their data: choose a source…</option>
                {connectors.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
              <button style={btn()} disabled={busy || !connectorId} onClick={() => run(() => api.post('/knowledge/schema', { connector_id: connectorId }), 'Schema added (sensitive examples masked)')}>Add schema</button>
            </div>
          </div>
          <div style={{ marginTop: 10, display: 'grid', gap: 4 }}>
            {sources.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF' }}>Nothing added yet.</div>}
            {sources.map(s => (
              <div key={s.id} style={{ display: 'flex', alignItems: 'center', fontSize: 12, padding: '4px 0', borderTop: '1px solid #F3F4F6' }}>
                <span style={{ width: 22 }}>{{ document: '📄', website: '🌐', schema: '🗄️' }[s.kind] || '•'}</span>
                <span style={{ flex: 1 }}>{s.title} <span style={{ color: '#9CA3AF' }}>· {s.chunks} passages</span></span>
                <button style={{ ...btn('#fff', '#9CA3AF', '1px solid #E5E7EB'), padding: '2px 8px' }} onClick={() => run(() => api.delete('/knowledge/sources/' + s.id), 'Removed')}>✕</button>
              </div>
            ))}
          </div>
        </div>

        <div style={card}>
          <div style={label}>2 · KPI definitions</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
            <input style={input} placeholder="Name, e.g. Loss ratio" value={kpi.name} onChange={e => setKpi({ ...kpi, name: e.target.value })} />
            <input style={input} placeholder="Unit, e.g. %" value={kpi.unit} onChange={e => setKpi({ ...kpi, unit: e.target.value })} />
            <input style={{ ...input, gridColumn: '1 / 3' }} placeholder="Formula in your words, e.g. claims paid / premiums earned" value={kpi.formula} onChange={e => setKpi({ ...kpi, formula: e.target.value })} />
            <input style={input} placeholder="Target, e.g. below 65%" value={kpi.target} onChange={e => setKpi({ ...kpi, target: e.target.value })} />
            <input style={input} placeholder="Alert at, e.g. 70%" value={kpi.alert_threshold} onChange={e => setKpi({ ...kpi, alert_threshold: e.target.value })} />
          </div>
          <button style={{ ...btn(), marginTop: 8 }} disabled={busy || !kpi.name.trim()} onClick={addKpi}>Save KPI</button>
          <div style={{ marginTop: 10 }}>
            {kpis.map(k => (
              <div key={k.id} style={{ display: 'flex', fontSize: 12, padding: '4px 0', borderTop: '1px solid #F3F4F6' }}>
                <span style={{ flex: 1 }}><b>{k.name}</b>{k.formula ? ` = ${k.formula}` : ''}{k.target ? <span style={{ color: '#6B7280' }}> · target {k.target}</span> : null}</span>
                <button style={{ ...btn('#fff', '#9CA3AF', '1px solid #E5E7EB'), padding: '2px 8px' }} onClick={() => run(() => api.delete('/knowledge/kpis/' + k.id), 'KPI removed')}>✕</button>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div style={card}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <div style={label}>3 · Specialist agents for this client</div>
          <button style={{ ...btn(), marginLeft: 'auto' }} disabled={busy || (sources.length === 0 && kpis.length === 0)}
            onClick={() => run(() => api.post('/knowledge/propose-agents', { connector_id: connectorId || null }),
              'Marcus is designing specialists. Approve his proposal in Mission Control → HIL Queue.')}>
            ✨ Propose specialist agents
          </button>
        </div>
        <div style={{ fontSize: 11, color: '#6B7280', margin: '4px 0 10px' }}>
          Marcus reads the material above and proposes 2–4 specialists. Once you approve, they appear in Mission Control:
          ask them under Communications → ▶ Assign task.
        </div>
        {proposed.length > 0 && <div style={{ fontSize: 12, color: '#B45309', marginBottom: 8 }}>⏸ {proposed.length} proposed — waiting for your approval in Mission Control.</div>}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 10 }}>
          {[...active, ...proposed].map(a => (
            <div key={a.id} style={{ ...card, background: a.status === 'active' ? '#fff' : '#FFFBEB' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontSize: 22 }}>{a.emoji}</span>
                <div><div style={{ fontWeight: 700, fontSize: 13 }}>{a.name}</div><div style={{ fontSize: 11, color: '#6B7280' }}>{a.role}</div></div>
                {a.status === 'active' && (
                  <button style={{ ...btn('#fff', '#9CA3AF', '1px solid #E5E7EB'), marginLeft: 'auto', padding: '2px 8px', fontSize: 10 }}
                    onClick={() => run(() => api.post(`/knowledge/agents/${a.id}/retire`), `${a.name} retired`)}>Retire</button>
                )}
              </div>
              <div style={{ fontSize: 11, color: '#374151', marginTop: 6 }}>{a.persona}</div>
              {(a.kpis || []).length > 0 && <div style={{ fontSize: 11, marginTop: 6 }}>📈 {(a.kpis || []).join(', ')}</div>}
              {(a.sample_questions || []).slice(0, 2).map((q, i) => <div key={i} style={{ fontSize: 11, color: '#6B7280', marginTop: 4 }}>“{q}”</div>)}
            </div>
          ))}
          {active.length + proposed.length === 0 && <div style={{ fontSize: 12, color: '#9CA3AF' }}>No specialists yet.</div>}
        </div>
      </div>
    </div>
  )
}

export default function DataGovernance() {
  const [tab, setTab] = useState(() => new URLSearchParams(window.location.search).get('tab') || 'privacy')
  const [connectors, setConnectors] = useState([])
  const [connectorId, setConnectorId] = useState('')
  useEffect(() => { api.get('/connector/list').then(r => setConnectors(r.data.connectors || [])).catch(() => {}) }, [])
  const tabBtn = (id, text) => (
    <button onClick={() => setTab(id)} style={{ fontSize: 13, padding: '8px 14px', border: 'none', background: 'none', cursor: 'pointer',
      borderBottom: tab === id ? '2px solid #185FA5' : '2px solid transparent', color: tab === id ? '#185FA5' : '#6B7280', fontWeight: tab === id ? 700 : 500 }}>{text}</button>
  )
  return (
    <>
      <PageHeader title="🛡️ Data Governance" subtitle="Sensitive-data masking, data dictionary, client business knowledge and specialist agents" />
      <PageBody>
        <div style={{ borderBottom: '1px solid #E5E7EB', marginBottom: 14 }}>
          {tabBtn('privacy', '🔒 Data Privacy')}
          {tabBtn('dictionary', '📖 Data Dictionary')}
          {tabBtn('departments', '🏢 Departments')}
          {tabBtn('depttest', '🧪 Department Test')}
          {tabBtn('conversations', '💬 Conversations')}
          {tabBtn('knowledge', '🧠 Business Knowledge & Specialists')}
        </div>
        {tab === 'privacy' && <PrivacyTab connectors={connectors} connectorId={connectorId} setConnectorId={setConnectorId} />}
        {tab === 'departments' && <DepartmentsTab connectors={connectors} />}
        {tab === 'depttest' && <DepartmentTestTab />}
        {tab === 'conversations' && <ConversationsTab />}
        {tab === 'dictionary' && <DataDictionaryTab connectors={connectors} connectorId={connectorId} setConnectorId={setConnectorId} />}
        {tab === 'knowledge' && <KnowledgeTab connectors={connectors} connectorId={connectorId} setConnectorId={setConnectorId} />}
      </PageBody>
    </>
  )
}
