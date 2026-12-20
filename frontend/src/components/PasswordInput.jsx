/**
 * PasswordInput.jsx — a password box with a 👁 Show / Hide toggle. Takes the same props as <input>.
 */
import { useState } from 'react'

export default function PasswordInput({ style, wrapStyle, ...props }) {
  const [shown, setShown] = useState(false)
  return (
    <div style={{ position: 'relative', display: style?.width === '100%' ? 'block' : 'inline-block', ...wrapStyle }}>
      <input {...props} type={shown ? 'text' : 'password'} style={{ ...style, paddingRight: 58, boxSizing: 'border-box' }} />
      <button type="button" tabIndex={-1} onClick={() => setShown(s => !s)}
        title={shown ? 'Hide password' : 'Show password'} aria-label={shown ? 'Hide password' : 'Show password'}
        style={{ position: 'absolute', right: 6, top: '50%', transform: 'translateY(-50%)', border: 'none', background: 'none',
          cursor: 'pointer', fontSize: 11, fontWeight: 600, color: '#5B6B76', padding: '4px 6px' }}>
        {shown ? '🙈 Hide' : '👁 Show'}
      </button>
    </div>
  )
}
