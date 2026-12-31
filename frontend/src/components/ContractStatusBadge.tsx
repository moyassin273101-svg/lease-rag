import { Link } from 'react-router'

import type { Contract, RenewedBy } from '../api/contracts'
import { formatDate } from '../utils/format'
import { statusBadge, statusLabel } from './contractStatus'

/** The status alone, beside a contract number (search results, chat sources, chat tables). */
export function StatusBadge({
  status,
  startsOn = null,
}: {
  readonly status: string
  readonly startsOn?: string | null
}) {
  return <span className={statusBadge(status)}>{statusLabel(status, startsOn)}</span>
}

function RenewingLink({ renewedBy }: { readonly renewedBy: RenewedBy }) {
  return (
    <Link to={`/contracts/${renewedBy.contractId}`}>
      <bdi dir="ltr">{renewedBy.contractNumber}</bdi>
    </Link>
  )
}

/**
 * The gap (bulk-import-design.md, 5.0): the contract has ended and its confirmed renewal starts
 * later. Without a date it says only that a renewal is confirmed.
 */
export function ConfirmedRenewal({ startsOn }: { readonly startsOn: string | null }) {
  return <>{startsOn === null ? 'يوجد تجديد مؤكد' : `يبدأ التجديد في ${formatDate(startsOn)}`}</>
}

/**
 * The derived status of a contract (OPEN-24). The renewing contract is named, with a link, only
 * when the API returns `renewed_by` (it is null when the caller cannot read that contract). An
 * expired contract with a confirmed renewal is in the gap; a current one with a renewal that has
 * not started reads as current.
 */
export function ContractStatus({
  contract,
}: {
  readonly contract: Pick<Contract, 'status' | 'renewalConfirmed' | 'renewedBy' | 'effectiveFrom'>
}) {
  const { status, renewedBy } = contract
  if (status === 'renewed' && renewedBy !== null) {
    return (
      <span className={statusBadge(status)}>
        منتهي — تم تجديده بعقد رقم <RenewingLink renewedBy={renewedBy} />
      </span>
    )
  }
  const badge = <StatusBadge status={status} startsOn={contract.effectiveFrom} />
  if (status === 'expired' && contract.renewalConfirmed) {
    return (
      <>
        {badge}{' '}
        <span className="status-note">
          <ConfirmedRenewal startsOn={renewedBy === null ? null : renewedBy.startsOn} />
          {renewedBy !== null && (
            <>
              : <RenewingLink renewedBy={renewedBy} />
            </>
          )}
        </span>
      </>
    )
  }
  return badge
}
