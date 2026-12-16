import type { Highlight } from '../ports/search'

export interface Segment {
  readonly text: string
  readonly marked: boolean
}

/**
 * Splits `text` into plain and highlighted pieces at the server's offsets (UTF-16, `end`
 * exclusive). Offsets past the end are clamped to the text; negative, inverted, empty, and
 * overlapping ranges are dropped rather than guessed at. A range edge that would split a
 * surrogate pair (an emoji, for instance) is dropped too, so no half character is rendered.
 * The pieces are rendered as React text nodes: nothing here is ever interpreted as markup.
 */
export function splitHighlights(text: string, highlights: readonly Highlight[]): Segment[] {
  const ranges = highlights
    .filter((range) => Number.isInteger(range.start) && Number.isInteger(range.end))
    .map((range) => ({ start: range.start, end: Math.min(range.end, text.length) }))
    .filter(
      (range) =>
        range.start >= 0 &&
        range.start < range.end &&
        !splitsPair(text, range.start) &&
        !splitsPair(text, range.end),
    )
    .sort((a, b) => a.start - b.start)

  const segments: Segment[] = []
  let cursor = 0
  for (const range of ranges) {
    if (range.start < cursor) {
      continue
    }
    if (range.start > cursor) {
      segments.push({ text: text.slice(cursor, range.start), marked: false })
    }
    segments.push({ text: text.slice(range.start, range.end), marked: true })
    cursor = range.end
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), marked: false })
  }
  return segments
}

/** True when `index` falls between the two halves of a surrogate pair. */
function splitsPair(text: string, index: number): boolean {
  if (index <= 0 || index >= text.length) {
    return false
  }
  const before = text.charCodeAt(index - 1)
  const after = text.charCodeAt(index)
  return before >= 0xd800 && before <= 0xdbff && after >= 0xdc00 && after <= 0xdfff
}
