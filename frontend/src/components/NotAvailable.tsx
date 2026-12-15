/** Shown in a production build where the backend endpoint for a screen does not exist yet. */
export function NotAvailable({ what }: { readonly what: string }) {
  return (
    <p className="notice" role="status">
      {what}: غير متاح بعد.
    </p>
  )
}
