interface MockBadgeProps {
  /** What the mock stands in for, for example "قائمة المدن". */
  readonly label?: string
}

/**
 * Marks data that does not come from the API yet. Every screen built on a typed mock under
 * `src/mocks` shows this badge until the backend endpoint exists (docs/design/frontend-api-needs.md).
 */
export function MockBadge({ label }: MockBadgeProps) {
  return (
    <p
      className="mock-badge"
      role="note"
      aria-label="بيانات تجريبية: الواجهة البرمجية غير متاحة بعد"
    >
      <span className="mock-badge__tag" aria-hidden="true">
        mock
      </span>
      <span>{label === undefined ? 'بيانات تجريبية' : `${label}: بيانات تجريبية`}</span>
    </p>
  )
}
