import { useEffect, useState } from 'react'
import api from '../api/api'

// "Which department do you belong to?" — asked once after login when departments are set up.

export function DepartmentOptions({ options, onPicked, onError }) {
  const pick = async (choice) => {
    try {
      const { data } = await api.post('/departments/select', { choice })
      const name = data.whole_business ? 'Whole business' : data.department?.name
      window.dispatchEvent(new CustomEvent('aibridge-department-changed', { detail: name }))
      onPicked(name)
    } catch (e) { onError?.(e?.response?.data?.detail || 'Could not switch department') }
  }
  return (
    <div style={{ display: 'grid', gap: 6 }}>
      {(options?.departments || []).map(d => (
        <button key={d.id} onClick={() => pick(d.id)} style={{ textAlign: 'left', padding: '9px 12px', border: '1px solid #E5E7EB', borderRadius: 8, background: '#fff', cursor: 'pointer' }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: '#111' }}>{d.name}</div>
          {d.description && <div style={{ fontSize: 11, color: '#6B7280' }}>{d.description}</div>}
        </button>
      ))}
      {options?.whole_business && (
        <button onClick={() => pick('whole business')} style={{ textAlign: 'left', padding: '9px 12px', border: '1px solid #C7D2FE', borderRadius: 8, background: '#EEF2FF', cursor: 'pointer' }}>
          <div style={{ fontSize: 13, fontWeight: 600, color: '#3730A3' }}>Whole business</div>
          <div style={{ fontSize: 11, color: '#4F46E5' }}>Every department (your role allows this)</div>
        </button>
      )}
    </div>
  )
}

export default function DepartmentPicker() {
  const [me, setMe] = useState(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.get('/departments/me').then(r => setMe(r.data)).catch(() => {})
  }, [])

  const open = me && me.has_departments && !me.current?.department_id && !me.current?.whole_business
  if (!open) return null
  return (
    <div style={{ position: 'absolute', inset: 0, background: 'rgba(17,24,39,0.45)', display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 50 }}>
      <div style={{ background: '#fff', borderRadius: 12, padding: 20, width: 380, maxHeight: '80vh', overflowY: 'auto' }}>
        <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 4 }}>Which department do you belong to?</div>
        <div style={{ fontSize: 12, color: '#6B7280', marginBottom: 12 }}>The assistant answers in your department's terms, from its data. You can switch later.</div>
        <DepartmentOptions options={me.options} onPicked={name => setMe({ ...me, current: { ...me.current, name, department_id: name } })} onError={setError} />
        {error && <div style={{ fontSize: 12, color: '#B91C1C', marginTop: 8 }}>{error}</div>}
      </div>
    </div>
  )
}
