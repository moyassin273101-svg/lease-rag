/**
 * A newer version of the contract is registered but not processed yet (F-113): what is shown comes
 * from the current version. Plain text with role="note"; no data in it.
 */
export function NewerVersionNotice() {
  return (
    <p className="notice" role="note">
      توجد نسخة أحدث لم تُعالج بعد
    </p>
  )
}
