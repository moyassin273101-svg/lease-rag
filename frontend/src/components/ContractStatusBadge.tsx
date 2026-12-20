import { Link } from 'react-router'

import type { Contract } from '../api/contracts'
import { STATUS_LABELS } from './contractStatus'

const BADGE: Readonly<Record<string, string>> = {
  active: 'badge badge--ok',
  expired: 'badge badge--down',
  renewed: 'badge badge--down',
}

/**
 * The derived status (OPEN-24). A renewed contract names the renewing one, with a link, only
 * when the API returns `renewed_by` (it is null when the caller cannot read that contract).
 */
export function ContractStatus({ contract }: { readonly contract: Contract }) {
  const label = STATUS_LABELS[contract.status] ?? contract.status
  const badge = <span className={BADGE[contract.status] ?? 'badge'}>{label}</span>
  if (contract.status !== 'renewed' || contract.renewedBy === null) {
    return badge
  }
  return (
    <span className={BADGE['renewed']}>
      منتهي — تم تجديده بعقد رقم{' '}
      <Link to={`/contracts/${contract.renewedBy.contractId}`}>
        <bdi dir="ltr">{contract.renewedBy.contractNumber}</bdi>
      </Link>
    </span>
  )
}
