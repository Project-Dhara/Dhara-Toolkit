'use client'

import { Link2 } from 'lucide-react'

/** Title-adjacent official source link. Opens in a new tab / system browser. */
export default function OfficialSourceLink({ source }) {
  if (!source?.href) return null
  const hover = `Open official ${source.label} source`
  return (
    <a
      href={source.href}
      target="_blank"
      rel="noopener noreferrer"
      title={hover}
      aria-label={hover}
      className="inline-flex h-8 w-8 flex-none items-center justify-center rounded-md border border-teal/35 bg-sage/50 text-teal transition-colors hover:border-teal/60 hover:bg-sage hover:text-teal-dark"
      onClick={(e) => e.stopPropagation()}
      onMouseDown={(e) => e.stopPropagation()}
    >
      <Link2 className="h-5 w-5" strokeWidth={2.25} aria-hidden />
    </a>
  )
}
