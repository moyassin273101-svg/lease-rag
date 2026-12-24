import type { Contract, UnconfirmedDate } from '../api/contracts'
import { formatDate } from '../utils/format'

export const UNCONFIRMED_LABEL = 'مستخرج آليًا — غير مؤكد'

/** A contract date, marked when it was extracted and no person has confirmed it (F-139). */
export function ContractDate({ contract, field }: { readonly contract: Contract; readonly field: UnconfirmedDate }) {
  const value = field === 'effective_from' ? contract.effectiveFrom : contract.effectiveTo
  return (
    <>
      {formatDate(value)}
      {contract.unconfirmed.includes(field) && (
        <>
          {' '}
          <span className="unconfirmed">({UNCONFIRMED_LABEL})</span>
        </>
      )}
    </>
  )
}
