// The admin data port. The admin endpoints do not exist yet (docs/design/frontend-api-needs.md),
// so the only implementation is the typed mock in `src/mocks/admin.ts`. That module is loaded
// only in development: in a production build `import.meta.env.DEV` is the constant `false`, the
// import below is dead code, and no mock module or synthetic record reaches `dist/` (F-70).

export interface AdminCityRef {
  readonly id: string
  readonly code: string
  readonly nameAr: string
}

export interface CitySuggestion {
  readonly city: AdminCityRef
  /** 0 to 1, as the extraction method estimates it. */
  readonly confidence: number
  readonly method: string
}

export interface PendingContract {
  readonly id: string
  readonly contractNumber: string
  readonly pageCount: number
  readonly receivedAt: string
  readonly suggestion: CitySuggestion | null
}

export interface AdminCity extends AdminCityRef {
  readonly name: string
  readonly isSystem: boolean
  readonly variants: readonly string[]
  readonly contractCount: number
}

export interface AdminUser {
  readonly id: string
  readonly displayName: string
  readonly username: string
  readonly isActive: boolean
  readonly cities: readonly AdminCityRef[]
  readonly roles: readonly string[]
}

export interface AdminPort {
  readonly loadPendingCityQueue: () => Promise<PendingContract[]>
  readonly loadAssignableCities: () => Promise<AdminCityRef[]>
  readonly loadAdminCities: () => Promise<AdminCity[]>
  readonly loadAdminUsers: () => Promise<AdminUser[]>
  readonly confirmCity: (
    contractId: string,
    cityId: string,
  ) => Promise<{ contractId: string; city: AdminCityRef }>
}

/** The admin port, or `null` when no implementation is available (production, for now). */
export async function loadAdminPort(): Promise<AdminPort | null> {
  if (!import.meta.env.DEV) {
    return null
  }
  const mock = await import('../mocks/admin')
  return mock.mockAdminPort
}
