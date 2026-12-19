import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'

import { fetchContract, isContractId, type ContractDetail } from '../api/contracts'
import { STATUS_LABELS } from '../components/contractStatus'
import { NewerVersionNotice } from '../components/NewerVersionNotice'
import { formatDate, formatNumber } from '../utils/format'

type DetailState =
  | { readonly state: 'loading' }
  | { readonly state: 'ready'; readonly contract: ContractDetail }
  | { readonly state: 'notFound' }
  | { readonly state: 'limited' }
  | { readonly state: 'error'; readonly requestId: string | null }

interface ContractDetailScreenProps {
  readonly onSessionEnded: () => void
}

/**
 * One contract, from GET /api/contracts/{id}. Shows only the fields the API returns. A malformed
 * ID is never sent; it shows the same view as a missing or forbidden contract, because the
 * server answers all three with the same 404 (CLAUDE.md rule 4).
 */
export function ContractDetailScreen({ onSessionEnded }: ContractDetailScreenProps) {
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
          setDetail({ state: 'notFound' })
          break
        case 'limited':
          setDetail({ state: 'limited' })
          break
        case 'invalid':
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
      <dt>المدينة</dt>
      <dd>{contract.city.nameAr}</dd>
      <dt>الحالة</dt>
      <dd>{STATUS_LABELS[contract.status] ?? contract.status}</dd>
      <dt>بداية السريان</dt>
      <dd>{formatDate(contract.effectiveFrom)}</dd>
      <dt>نهاية السريان</dt>
      <dd>{formatDate(contract.effectiveTo)}</dd>
      <dt>عدد الصفحات</dt>
      <dd>{formatNumber(contract.pageCount)}</dd>
      {contract.archived && (
        <>
          <dt>الأرشفة</dt>
          <dd>مؤرشف</dd>
        </>
      )}
    </dl>
  )
}
