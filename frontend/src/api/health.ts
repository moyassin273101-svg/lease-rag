// The API is always called on the page's own origin under /api. No host name appears in the
// application code; the reverse proxy (or the Vite dev server) forwards the request.
export const API_BASE = '/api'

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}

/** True when the API answers its liveness check. Any failure counts as "not live". */
export async function fetchLiveness(signal: AbortSignal): Promise<boolean> {
  try {
    const response = await fetch(`${API_BASE}/health/live`, {
      signal,
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
    if (!response.ok) {
      return false
    }
    const body: unknown = await response.json()
    return isRecord(body) && body['status'] === 'ok'
  } catch {
    return false
  }
}
