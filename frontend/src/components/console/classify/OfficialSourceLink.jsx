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

/**
 * One line naming who publishes a code list and which version Dhara uses (#115):
 * "Source: <publisher> · <version>". Nothing for uploaded lists.
 */
export function OfficialSourceNote({ source, className = '' }) {
  if (!source?.href) return null
  return (
    <span className={className}>
      Source:{' '}
      <a
        className="text-teal underline-offset-2 hover:underline"
        href={source.href}
        target="_blank"
        rel="noopener noreferrer"
        onClick={(e) => e.stopPropagation()}
      >
        {source.publisher || source.label}
      </a>
      {source.version ? ` · ${source.version}` : ''}
    </span>
  )
}
