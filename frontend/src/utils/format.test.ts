import { describe, expect, it } from 'vitest'

import { formatDate, formatNumber, toArabicDigits } from './format'

describe('Arabic display formatting', () => {
  it('converts Latin digits to Arabic-Indic digits', () => {
    expect(toArabicDigits('SYN-1001')).toBe('SYN-١٠٠١')
    expect(toArabicDigits(2026)).toBe('٢٠٢٦')
    expect(toArabicDigits(0)).toBe('٠')
  })

  it('formats whole numbers without grouping', () => {
    expect(formatNumber(12)).toBe('١٢')
    expect(formatNumber(1001)).toBe('١٠٠١')
  })

  it('formats an ISO date with an Arabic month and Arabic-Indic digits', () => {
    expect(formatDate('2024-01-31')).toBe('٣١ يناير ٢٠٢٤')
    expect(formatDate('2026-12-10')).toBe('١٠ ديسمبر ٢٠٢٦')
  })

  it('keeps a missing or unexpected date visible instead of guessing', () => {
    expect(formatDate(null)).toBe('—')
    expect(formatDate('2024-13-01')).toBe('2024-13-01')
    expect(formatDate('not-a-date')).toBe('not-a-date')
  })
})
