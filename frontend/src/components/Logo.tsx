import { useState } from 'react'

/**
 * The Deraah logo. The file is not in the repository (the repository is public): it is served at
 * runtime from /branding/logo.svg, a folder that is git-ignored and placed on each machine
 * (frontend/public/branding/logo.svg; see docs/design/frontend-api-needs.md §10). When the file is
 * missing, the same block shows the text «درعة · DERAAH» instead.
 */
export const LOGO_URL = '/branding/logo.svg'

export function Logo({ size = 'md' }: { readonly size?: 'sm' | 'md' | 'lg' }) {
  const [missing, setMissing] = useState(false)
  if (missing) {
    return (
      <span className={`logo logo--${size} logo--text`} role="img" aria-label="درعة · DERAAH">
        <span className="logo__ar" aria-hidden="true">
          درعة
        </span>
        <span className="logo__en" aria-hidden="true">
          DERAAH
        </span>
      </span>
    )
  }
  return (
    <img
      className={`logo logo--${size}`}
      src={LOGO_URL}
      alt="درعة · DERAAH"
      onError={() => {
        setMissing(true)
      }}
    />
  )
}
