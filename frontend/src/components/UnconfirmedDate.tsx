import type { Contract, UnconfirmedDate } from '../api/contracts'
import { formatDate } from '../utils/format'

export const UNCONFIRMED_LABEL = 'مستخرج آليًا — غير مؤكد'
/** The filter for the contracts with that mark, on both lists. */
export const ONLY_END_UNKNOWN = 'تاريخ النهاية غير معروف فقط'
export const END_UNKNOWN = 'تاريخ النهاية غير معروف'

/** A contract date, marked when it was extracted and no person has confirmed it (F-139). */
function Mark() {
  return (
    <>
      {' '}
      <span className="unconfirmed">({UNCONFIRMED_LABEL})</span>
    </>
  )
}

/**
 * The showroom name (P-22), marked while it is only what the file name suggests. The name is
 * text from a file name: it is isolated from the direction of the text around it, and it may
 * break anywhere (120 characters without a space are allowed).
 */
export function ShowroomName({ contract }: { readonly contract: Pick<Contract, 'showroomName' | 'unconfirmed'> }) {
  if (contract.showroomName === null) {
    return <>—</>
  }
  return (
    <>
      <bdi className="showroom-name">{contract.showroomName}</bdi>
      {contract.unconfirmed.includes('showroom_name') && <Mark />}
    </>
  )
}

export function ContractDate({
  contract,
  field,
}: {
  readonly contract: Pick<Contract, 'effectiveFrom' | 'effectiveTo' | 'unconfirmed'>
  readonly field: UnconfirmedDate
}) {
  const value = field === 'effective_from' ? contract.effectiveFrom : contract.effectiveTo
  if (field === 'effective_to' && value === null) {
    // Such a contract reads as current (bulk-import-design.md, 5.1): the mark says why to check it.
    return <span className="badge badge--warn">{END_UNKNOWN}</span>
  }
  return (
    <>
      {formatDate(value)}
      {contract.unconfirmed.includes(field) && <Mark />}
    </>
  )
}
