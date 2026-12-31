import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'

import {
  fetchContract,
  fetchVersions,
  isContractId,
  type ContractDetail,
  type ContractVersion,
} from '../api/contracts'
import { HIDDEN_CONTRACT } from '../components/contractStatus'
import { ContractStatus } from '../components/ContractStatusBadge'
import { NewerVersionNotice } from '../components/NewerVersionNotice'
import { ContractDate, ShowroomName } from '../components/UnconfirmedDate'
import { formatDate, formatNumber } from '../utils/format'

type DetailState =
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly contract: ContractDetail }
  | { readonly state: 'notFound' }
  | { readonly state: 'limited' }
  | { readonly state: 'error'; readonly requestId: string | null }

interface ContractDetailScreenProps {
  readonly onSessionEnded: () => void
  /** The caller holds contract:assign_city (from /me; presentation only, the server decides). */
  readonly showVersions?: boolean
  /** The caller holds contract:confirm_terms: a link to confirm or correct the terms. */
  readonly canConfirmTerms?: boolean
}

/**
 * One contract, from GET /api/contracts/{id}. Shows only the fields the API returns. A malformed
 * ID is never sent; it shows the same view as a missing or forbidden contract, because the
 * server answers all three with the same 404 (CLAUDE.md rule 4).
 */
export function ContractDetailScreen({
  onSessionEnded,
  showVersions = false,
  canConfirmTerms = false,
}: ContractDetailScreenProps) {
  const { id = '' } = useParams()
  const valid = isContractId(id)
  const [detail, setDetail] = useState<DetailState>({ state: 'loading' })
  const headingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (!valid) {
      return
    }
    const controller = new AbortController()
    let active = true
    setDetail({ state: 'loading' })
    void fetchContract(id, controller.signal).then((result) => {
      if (!active) {
        return
      }
      switch (result.kind) {
        case 'ok':
          setDetail({ state: 'ready', contract: result.data })
          break
        case 'unauthorized':
          onSessionEnded()
          break
        case 'notFound':
        case 'forbidden':
          setDetail({ state: 'notFound' })
          break
        case 'limited':
          setDetail({ state: 'limited' })
          break
        case 'invalid':
        case 'conflict':
          setDetail({ state: 'error', requestId: null })
          break
        case 'error':
          setDetail({ state: 'error', requestId: result.requestId ?? null })
          break
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [id, valid, onSessionEnded])

  const shown: DetailState = valid ? detail : { state: 'notFound' }

  useEffect(() => {
    if (shown.state !== 'loading') {
      headingRef.current?.focus()
    }
  }, [shown.state])

  if (shown.state === 'notFound') {
    return (
      <section className="panel" aria-labelledby="detail-title">
        <h2 id="detail-title" className="panel__title" tabIndex={-1} ref={headingRef}>
          العقد غير موجود أو لا تملك صلاحية الوصول إليه
        </h2>
        <p>
          <Link to="/contracts">العودة إلى العقود</Link>
        </p>
      </section>
    )
  }

  return (
    <section
      className="panel"
      aria-labelledby="detail-title"
      aria-busy={shown.state === 'loading'}
    >
      <h2 id="detail-title" className="panel__title" tabIndex={-1} ref={headingRef}>
        {shown.state === 'ready' ? (
          <>
            العقد <bdi dir="ltr">{shown.contract.contractNumber}</bdi>
          </>
        ) : (
          'تفاصيل العقد'
        )}
      </h2>
      {shown.state === 'ready' && shown.contract.newerVersionPending && <NewerVersionNotice />}
      {shown.state === 'loading' && (
        <p className="muted" role="status">
          جارٍ التحميل…
        </p>
      )}
      {shown.state === 'limited' && (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا
        </p>
      )}
      {shown.state === 'error' && (
        <div className="problem" role="alert">
          <p>تعذّر تحميل العقد.</p>
          {shown.requestId !== null && (
            <p>
              رقم الطلب: <code dir="ltr">{shown.requestId}</code>
            </p>
          )}
        </div>
      )}
      {shown.state === 'ready' && <ContractFields contract={shown.contract} />}
      {shown.state === 'ready' && canConfirmTerms && (
        // Display only: the server checks contract:confirm_terms on every terms request.
        <p>
          <Link to={`/admin/terms?contract=${shown.contract.id}`}>تأكيد أو تصحيح التواريخ والأجرة</Link>
        </p>
      )}
      {shown.state === 'ready' && showVersions && (
        <VersionList contractId={shown.contract.id} onSessionEnded={onSessionEnded} />
      )}
      <p>
        <Link to="/contracts">العودة إلى العقود</Link>
      </p>
    </section>
  )
}

function ContractFields({ contract }: { readonly contract: ContractDetail }) {
  return (
    <dl className="fields">
      <dt>رقم العقد</dt>
      <dd dir="ltr" className="table__code">
        {contract.contractNumber}
      </dd>
      <dt>المعرض</dt>
      <dd>
        <ShowroomName contract={contract} />
      </dd>
      <dt>المدينة</dt>
      <dd>{contract.city.nameAr}</dd>
      <dt>الحالة</dt>
      <dd>
        <ContractStatus contract={contract} />
      </dd>
      <dt>بداية السريان</dt>
      <dd>
        <ContractDate contract={contract} field="effective_from" />
      </dd>
      <dt>نهاية السريان</dt>
      <dd>
        <ContractDate contract={contract} field="effective_to" />
      </dd>
      <dt>عدد الصفحات</dt>
      <dd>{formatNumber(contract.pageCount)}</dd>
      {contract.archived && (
        <>
          <dt>{HIDDEN_CONTRACT}</dt>
          <dd>نعم</dd>
        </>
      )}
    </dl>
  )
}

const VERSION_LABELS: Readonly<Record<ContractVersion['state'], string>> = {
  current: 'النسخة الحالية',
  previous: 'نسخة سابقة',
  pending: 'بانتظار المعالجة',
  needs_attention: 'بحاجة إلى متابعة',
  awaiting_decision: 'مرفوعة، بانتظار قرار مسؤول النظام',
  rejected: 'رفضها مسؤول النظام',
}

type VersionsState =
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly items: readonly ContractVersion[] }
  | { readonly state: 'hidden' }
  | { readonly state: 'limited' }
  | { readonly state: 'error' }

/** The document versions, newest first, for holders of contract:assign_city. */
function VersionList({
  contractId,
  onSessionEnded,
}: {
  readonly contractId: string
  readonly onSessionEnded: () => void
}) {
  const [versions, setVersions] = useState<VersionsState>({ state: 'loading' })

  useEffect(() => {
    const controller = new AbortController()
    let active = true
    void fetchVersions(contractId, controller.signal).then((result) => {
      if (!active) {
        return
      }
      if (result.kind === 'ok') {
        setVersions({ state: 'ready', items: result.data })
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else if (result.kind === 'forbidden' || result.kind === 'notFound') {
        // Not for this caller after all: the section is simply not shown.
        setVersions({ state: 'hidden' })
      } else if (result.kind === 'limited') {
        setVersions({ state: 'limited' })
      } else {
        setVersions({ state: 'error' })
      }
    })
    return () => {
      active = false
      controller.abort()
    }
  }, [contractId, onSessionEnded])

  if (versions.state === 'hidden') {
    return null
  }
  return (
    <section aria-labelledby="versions-title" aria-busy={versions.state === 'loading'}>
      <h3 id="versions-title" className="admin__subtitle">
        نسخ المستند
      </h3>
      {versions.state === 'loading' && (
        <p className="muted" role="status">
          جارٍ التحميل…
        </p>
      )}
      {versions.state === 'limited' && (
        <p className="problem" role="alert">
          حاولت كثيرًا، انتظر قليلًا
        </p>
      )}
      {versions.state === 'error' && (
        <p className="problem" role="alert">
          تعذّر تحميل نسخ المستند.
        </p>
      )}
      {versions.state === 'ready' && versions.items.length === 0 && (
        <p className="muted">لا توجد نسخ.</p>
      )}
      {versions.state === 'ready' && versions.items.length > 0 && (
        <ul className="versions" aria-label="نسخ المستند">
          {versions.items.map((item) => (
            <li key={item.version}>
              النسخة {formatNumber(item.version)}: {VERSION_LABELS[item.state]} · استُلمت{' '}
              {formatDate(item.receivedAt.slice(0, 10))}
              {item.pageCount !== null && <> · {formatNumber(item.pageCount)} صفحة</>}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
