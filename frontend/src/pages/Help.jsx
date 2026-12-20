/**
 * Help.jsx — the Help centre: every page, tab, option and button, searchable. /help?page=<id> opens one entry.
 */
import { useState, useEffect, useMemo } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { PageHeader, PageBody } from '../components/Layout'
import { HELP, GROUPS, searchHelp } from '../help/helpContent'

const box = { background: '#fff', border: '1px solid #e5e7eb', borderRadius: 10, padding: 16, marginBottom: 14 }

function mark(text, words) {
  if (!words.length) return text
  const re = new RegExp(`(${words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'ig')
  return text.split(re).map((part, i) => i % 2 ? <mark key={i} style={{ background: '#FEF08A', padding: 0 }}>{part}</mark> : part)
}

export function HelpEntry({ h, onOpenPage, words = [] }) {
  return (
    <div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 6 }}>
        <span style={{ fontSize: 22 }}>{h.icon}</span>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: 17, fontWeight: 700, color: '#111' }}>{h.title}</div>
          <div style={{ fontSize: 12, color: '#555', marginTop: 2 }}>{h.summary}</div>
        </div>
        {h.path && h.path !== '/help' && h.path !== '/login' && onOpenPage &&
          <button onClick={() => onOpenPage(h.path)} style={{ padding: '6px 12px', borderRadius: 6, border: '1px solid #d1d5db',
            background: '#fff', fontSize: 12, fontWeight: 600, cursor: 'pointer', color: '#185FA5' }}>Open this page →</button>}
      </div>
      {h.sections.map(s => (
        <div key={s.name} style={{ marginTop: 14 }}>
          <div style={{ fontSize: 11, fontWeight: 700, color: '#6b7280', textTransform: 'uppercase', letterSpacing: '.05em', marginBottom: 6 }}>{s.name}</div>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
            <tbody>
              {s.items.map(([name, what]) => (
                <tr key={name} style={{ borderTop: '1px solid #f1f5f9', verticalAlign: 'top' }}>
                  <td style={{ padding: '7px 10px 7px 0', width: '34%', fontWeight: 600, color: '#111' }}>{mark(name, words)}</td>
                  <td style={{ padding: '7px 0', color: '#374151', lineHeight: 1.5 }}>{mark(what, words)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
      {h.tips?.map(t => <div key={t} style={{ marginTop: 12, fontSize: 12, background: '#EFF6FF', color: '#1E40AF', padding: '8px 10px', borderRadius: 6 }}>💡 {t}</div>)}
    </div>
  )
}

export default function Help() {
  const navigate = useNavigate()
  const location = useLocation()
  const wanted = new URLSearchParams(location.search).get('page')
  const [current, setCurrent] = useState(wanted && HELP.some(h => h.id === wanted) ? wanted : 'overview')
  const [query, setQuery] = useState('')
  useEffect(() => { if (wanted && HELP.some(h => h.id === wanted)) { setCurrent(wanted); setQuery('') } }, [wanted])

  const hits = useMemo(() => searchHelp(query), [query])
  const words = query.toLowerCase().split(/\s+/).filter(w => w.length > 1)
  const entry = HELP.find(h => h.id === current)
  const count = HELP.reduce((n, h) => n + h.sections.reduce((m, s) => m + s.items.length, 0), 0)

  return (<>
    <PageHeader title="❓ Help centre" subtitle={`Every page, tab, option and button: ${HELP.length} topics, ${count} explanations`} />
    <PageBody>
      <div style={{ display: 'grid', gridTemplateColumns: '220px 1fr', gap: 16, alignItems: 'start' }}>
        <div style={{ ...box, padding: 10, position: 'sticky', top: 0 }}>
          <input autoFocus value={query} onChange={e => setQuery(e.target.value)} placeholder="🔍 Search help, e.g. reveal, glossary"
            style={{ width: '100%', boxSizing: 'border-box', padding: '7px 10px', border: '1px solid #d1d5db', borderRadius: 6, fontSize: 12, marginBottom: 8 }} />
          {GROUPS.map(g => (
            <div key={g}>
              <div style={{ fontSize: 9, fontWeight: 600, color: '#aaa', textTransform: 'uppercase', letterSpacing: '.06em', padding: '8px 6px 2px' }}>{g}</div>
              {HELP.filter(h => h.group === g).map(h => (
                <div key={h.id} onClick={() => { setCurrent(h.id); setQuery(''); navigate(`/help?page=${h.id}`, { replace: true }) }}
                  style={{ fontSize: 12, padding: '5px 6px', borderRadius: 5, cursor: 'pointer',
                    background: !query && current === h.id ? '#E6F1FB' : 'transparent', color: !query && current === h.id ? '#185FA5' : '#444',
                    fontWeight: !query && current === h.id ? 600 : 400 }}>
                  {h.icon} {h.title}
                </div>
              ))}
            </div>
          ))}
        </div>

        <div>
          {query ? (
            <div style={box}>
              <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 8 }}>{hits.length ? `${hits.length} result${hits.length > 1 ? 's' : ''} for "${query}"` : `Nothing found for "${query}"`}</div>
              {!hits.length && <div style={{ fontSize: 12, color: '#6b7280' }}>Try a shorter word, or a button's name as it appears on screen.</div>}
              {hits.map((r, i) => (
                <div key={i} onClick={() => { setCurrent(r.help.id); setQuery('') }} style={{ borderTop: '1px solid #f1f5f9', padding: '9px 4px', cursor: 'pointer' }}>
                  <div style={{ fontSize: 11, color: '#6b7280' }}>{r.help.icon} {r.help.title} › {r.section}</div>
                  <div style={{ fontSize: 12, fontWeight: 600, color: '#111', marginTop: 2 }}>{mark(r.name, words)}</div>
                  <div style={{ fontSize: 12, color: '#374151', marginTop: 2 }}>{mark(r.what, words)}</div>
                </div>
              ))}
            </div>
          ) : entry && <div style={box}><HelpEntry h={entry} onOpenPage={p => navigate(p)} /></div>}
        </div>
      </div>
    </PageBody>
  </>)
}
