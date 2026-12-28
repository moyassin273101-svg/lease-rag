// Shared pieces of contract terms (P-21, F-139): the form fields, their checks, and the contract
// page beside them. Used by the terms screen (a contract whose number is confirmed) and by the
// pending city queue (the first confirmation: city, number and terms in one request).
import { useEffect, useRef, useState } from 'react'

import { isHijriDate, isIsoDate, termsBody } from '../../api/admin'
import type { ApiResult } from '../../api/client'
import {
  REASON_MAX,
  REASON_MIN,
  SHOWROOM_MAX,
  type AdminPort,
  type ContractTerms,
  type Showroom,
  type Terms,
  type TermsField,
} from '../../ports/admin'
import { formatNumber } from '../../utils/format'

export const NOT_STATED = 'غير مذكور في العقد'
export const NEEDS_REVIEW = 'يحتاج مراجعة'
export const SUGGESTED_FROM_FILE = 'مقترح من اسم الملف'

const RENT = /^\d+(\.\d{1,2})?$/

export interface Draft {
  readonly start: string
  readonly end: string
  readonly endNotStated: boolean
  readonly rent: string
  readonly rentNotStated: boolean
  readonly startHijri: string
  readonly endHijri: string
  /** P-22: the showroom name field (unused when the server reports no showroom). */
  readonly showroom: string
  readonly reason: string
}

export type DraftErrors = Partial<
  Record<'start' | 'end' | 'rent' | 'startHijri' | 'endHijri' | 'showroom' | 'reason', string>
>

/** The confirmed name, or else the file name's suggestion. */
function showroomStart(showroom: Showroom | null): string {
  return showroom?.name ?? showroom?.suggested ?? ''
}

/** The form starts from the confirmed values, or else from what extraction read. */
export function draftFrom(terms: ContractTerms): Draft {
  const confirmed = terms.confirmed
  if (confirmed !== null) {
    return {
      start: confirmed.startDate,
      end: confirmed.endDate ?? '',
      endNotStated: confirmed.endNotStated,
      rent: confirmed.annualRent === null ? '' : String(confirmed.annualRent),
      rentNotStated: confirmed.rentNotStated,
      startHijri: confirmed.startHijri ?? '',
      endHijri: confirmed.endHijri ?? '',
      showroom: showroomStart(terms.showroom),
      reason: '',
    }
  }
  const read = (field: TermsField): string => terms.readings[field]?.value ?? ''
  return {
    start: read('start_date'),
    end: read('end_date'),
    endNotStated: false,
    rent: read('annual_rent'),
    rentNotStated: false,
    startHijri: read('start_hijri'),
    endHijri: read('end_hijri'),
    showroom: showroomStart(terms.showroom),
    reason: '',
  }
}

// The field codes of a 422 on the two terms routes (frontend-api-needs.md, P-23), each with the
// form field its message stands beside. `end_not_stated` and `rent_not_stated` are the marks of
// the end date and the rent. A message names the field only: what was typed is never repeated.
const SERVER_FIELDS: Readonly<Record<string, readonly [keyof DraftErrors, string]>> = {
  start_date: ['start', 'رفض الخادم تاريخ البداية. تحقق من صيغته ومن أنه تاريخ صحيح.'],
  end_date: ['end', 'رفض الخادم تاريخ النهاية. تحقق من صيغته ومن أنه لا يسبق تاريخ البداية.'],
  end_not_stated: ['end', `رفض الخادم تاريخ النهاية: أدخل تاريخًا أو اختر «${NOT_STATED}»، لا الاثنين معًا.`],
  annual_rent: ['rent', 'رفض الخادم الأجرة السنوية. تحقق من أنها رقم موجب بمنزلتين عشريتين على الأكثر.'],
  rent_not_stated: ['rent', `رفض الخادم الأجرة السنوية: أدخل مبلغًا أو اختر «${NOT_STATED}»، لا الاثنين معًا.`],
  start_hijri: ['startHijri', 'رفض الخادم تاريخ البداية الهجري. تحقق من صيغته أو اتركه فارغًا.'],
  end_hijri: ['endHijri', 'رفض الخادم تاريخ النهاية الهجري. تحقق من صيغته أو اتركه فارغًا.'],
  showroom_name: ['showroom', 'رفض الخادم اسم المعرض. تحقق من طوله ومن خلوّه من الأحرف غير المسموحة.'],
  reason: ['reason', 'تغيير قيمة مؤكدة يحتاج سببًا. اكتب سبب التعديل ثم احفظ من جديد.'],
}

/**
 * The messages for the field codes of a 422, each beside its field. `shown` says which optional
 * fields the form shows: a code whose field is not on the screen goes to `rest`, with every code
 * that is not a terms field (`version`, `terms`, the city queue's own fields, an unknown code),
 * so the caller can fall back to its general message and nothing is refused silently.
 */
export function serverFieldErrors(
  fields: readonly string[] | undefined,
  shown: { readonly showroom: boolean; readonly reason: boolean },
): { errors: DraftErrors; rest: readonly string[] } {
  const errors: DraftErrors = {}
  const rest: string[] = []
  for (const code of fields ?? []) {
    const known = Object.hasOwn(SERVER_FIELDS, code) ? SERVER_FIELDS[code] : undefined
    if (
      known === undefined ||
      (known[0] === 'showroom' && !shown.showroom) ||
      (known[0] === 'reason' && !shown.reason)
    ) {
      rest.push(code)
    } else {
      // The first code of a field keeps its message (the value before its «not stated» mark).
      errors[known[0]] ??= known[1]
    }
  }
  return { errors, rest }
}

/** Same dates and rent; the showroom name is left out: changing it alone needs no reason (P-22). */
function sameTerms(a: Terms, b: Terms): boolean {
  const datesAndRent = (terms: Terms): string => {
    const body = termsBody(terms)
    delete body['showroom_name']
    return JSON.stringify(body)
  }
  return datesAndRent(a) === datesAndRent(b)
}

// What the server refuses (P-22): control and format characters (line breaks, bidirectional
// marks, zero-width characters) and path separators. Checked here only to explain it early.
const SHOWROOM_FORBIDDEN = /[\p{Cc}\p{Cf}\p{Cs}\p{Co}/\\]/u

/**
 * The terms to send, or the problems to fix. An empty end date or rent is never sent silently:
 * it must be a value or marked «غير مذكور في العقد». `confirmed` decides whether a reason is
 * needed (a change to a confirmed value).
 */
export function checkDraft(
  draft: Draft,
  confirmed: Terms | null,
  showroom: Showroom | null,
): { terms: Terms; reason: string | null } | { errors: DraftErrors } {
  const errors: DraftErrors = {}
  const start = draft.start.trim()
  const end = draft.end.trim()
  const rent = draft.rent.trim()
  const startHijri = draft.startHijri.trim()
  const endHijri = draft.endHijri.trim()
  if (!isIsoDate(start)) {
    errors.start = 'أدخل تاريخ البداية بالصيغة سنة-شهر-يوم (مثل 2025-01-31).'
  }
  if (!draft.endNotStated && !isIsoDate(end)) {
    errors.end = `أدخل تاريخ النهاية بالصيغة سنة-شهر-يوم، أو اختر «${NOT_STATED}».`
  }
  if (!draft.rentNotStated && !RENT.test(rent)) {
    errors.rent = `أدخل الأجرة السنوية رقمًا (حتى منزلتين عشريتين)، أو اختر «${NOT_STATED}».`
  }
  if (startHijri !== '' && !isHijriDate(startHijri)) {
    errors.startHijri = 'التاريخ الهجري بالصيغة سنة-شهر-يوم (مثل 1446-07-01)، أو اتركه فارغًا.'
  }
  if (endHijri !== '' && !isHijriDate(endHijri)) {
    errors.endHijri = 'التاريخ الهجري بالصيغة سنة-شهر-يوم (مثل 1446-07-01)، أو اتركه فارغًا.'
  }
  // Single spaces, as the server stores it; an emptied field clears the name (null).
  const showroomName = draft.showroom.replace(/\s+/gu, ' ').trim()
  if (showroom !== null && SHOWROOM_FORBIDDEN.test(draft.showroom)) {
    errors.showroom = 'اسم المعرض فيه حرف غير مسموح (سطر جديد أو علامة اتجاه أو / أو \\).'
  } else if (showroom !== null && showroomName.length > SHOWROOM_MAX) {
    errors.showroom = `اسم المعرض أطول من ${formatNumber(SHOWROOM_MAX)} حرفًا.`
  }
  if (Object.keys(errors).length > 0) {
    return { errors }
  }
  const terms: Terms = {
    startDate: start,
    endDate: draft.endNotStated ? null : end,
    annualRent: draft.rentNotStated ? null : Number(rent),
    startHijri: startHijri === '' ? null : startHijri,
    endHijri: endHijri === '' ? null : endHijri,
    endNotStated: draft.endNotStated,
    rentNotStated: draft.rentNotStated,
    // Always sent once the server knows the key; never sent to a server that does not.
    ...(showroom === null ? {} : { showroomName: showroomName === '' ? null : showroomName }),
  }
  const reason = draft.reason.trim()
  const changesConfirmed = confirmed !== null && !sameTerms(terms, confirmed)
  if (changesConfirmed && (reason.length < REASON_MIN || reason.length > REASON_MAX)) {
    return {
      errors: {
        reason: `تغيير قيمة مؤكدة يحتاج سببًا من ${formatNumber(REASON_MIN)} إلى ${formatNumber(REASON_MAX)} حرف.`,
      },
    }
  }
  if (reason.length > REASON_MAX) {
    return { errors: { reason: `السبب أطول من ${formatNumber(REASON_MAX)} حرف.` } }
  }
  return { terms, reason: reason === '' ? null : reason }
}


/** The page the panel opens at: that of the first value read, in the order of the form. */
export function firstPage(terms: ContractTerms): number {
  for (const field of ['start_date', 'start_hijri', 'end_date', 'end_hijri', 'annual_rent'] as const) {
    const reading = terms.readings[field]
    if (reading !== null) {
      return reading.page
    }
  }
  return 1
}

export const NO_PAGE_IMAGE = 'لا توجد صورة لهذه الصفحة'

/** 409 `no_page_images` on a confirmation: not a stale form, so nothing is reloaded. */
export const PAGES_NOT_READY =
  'صور صفحات هذا العقد غير جاهزة بعد، فلا يمكن تأكيده الآن. يجب أن يشغّل مسؤول إنشاء صور الصفحات ثم تعيد المحاولة. لم يُحفظ شيء.'

const ZOOMS = [1, 1.5, 2, 3] as const

/** Where the pictures come from: one page, fetched when it is shown. A stable function. */
export type PageSource = (page: number, signal: AbortSignal) => Promise<ApiResult<Blob>>

/**
 * The contract's current document through the port, or another source: the pages of an uploaded
 * document that waits for a decision come from the upload's own image route (P-23).
 */
type PanelSource =
  | { readonly port: AdminPort; readonly contractId: string; readonly source?: undefined }
  | { readonly source: PageSource; readonly port?: undefined; readonly contractId?: undefined }

export type PagePanelProps = PanelSource & {
  /** The name of the panel and of what its pictures show. Default: the contract. */
  readonly labels?: { readonly title: string; readonly of: string }
  /** The page shown; the parent keeps it so a reading's button can open its page. */
  readonly page: number
  readonly onPage: (page: number) => void
  /** Known for a waiting contract; otherwise «التالية» stays enabled and a page past the end is a 404. */
  readonly pageCount: number | null
  readonly onSessionEnded: () => void
}

const CONTRACT_LABELS = { title: 'صفحات العقد', of: 'العقد' }

type Shown =
  | { readonly page: number; readonly url: string }
  /** `retry`: the load failed or was limited. A missing picture (404) offers none. */
  | { readonly page: number; readonly problem: string; readonly retry: boolean }

/**
 * The picture of the contract page beside the values (F-141). Only the page shown is fetched;
 * its object URL is revoked when the page changes and when the panel closes. Nothing is stored,
 * and no extracted text ever stands in for a missing picture.
 */
export function PagePanel({ port, contractId, source, labels, page, onPage, pageCount, onSessionEnded }: PagePanelProps) {
  const { title, of } = labels ?? CONTRACT_LABELS
  const [shown, setShown] = useState<Shown | null>(null)
  const [zoom, setZoom] = useState(0)
  // Counts the retries: a new value asks for the same page again.
  const [attempt, setAttempt] = useState(0)
  const viewRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    let url: string | null = null
    const answer =
      source !== undefined ? source(page, controller.signal) : port.getPageImage(contractId, page, controller.signal)
    void answer.then((result) => {
      if (controller.signal.aborted) {
        return
      }
      if (result.kind === 'ok') {
        url = URL.createObjectURL(result.data)
        setShown({ page, url })
      } else if (result.kind === 'unauthorized') {
        onSessionEnded()
      } else {
        setShown({
          page,
          problem:
            result.kind === 'notFound'
              ? NO_PAGE_IMAGE
              : result.kind === 'limited'
                ? 'طلبات كثيرة، انتظر قليلًا ثم أعد المحاولة.'
                : 'تعذّر تحميل صورة الصفحة.',
          retry: result.kind !== 'notFound',
        })
      }
    })
    return () => {
      controller.abort()
      if (url !== null) {
        URL.revokeObjectURL(url)
      }
      // What was shown belongs to the request that ends here: its URL is revoked, so coming
      // back to the same page (1, 2, then 1 before 2 arrived) must wait for the new answer.
      setShown(null)
    }
  }, [port, contractId, source, page, attempt, onSessionEnded])

  const current = shown?.page === page ? shown : null
  const last = pageCount !== null && page >= pageCount
  const scale = ZOOMS[zoom] ?? 1
  return (
    <aside className="terms__page" aria-label={title}>
      <h5 className="admin__subtitle">{title}</h5>
      <div className="terms__page-tools">
        <button
          type="button"
          className="button"
          disabled={page <= 1}
          onClick={() => {
            onPage(page - 1)
          }}
        >
          الصفحة السابقة
        </button>
        <p className="terms__page-number" aria-live="polite">
          الصفحة {formatNumber(page)}
          {pageCount !== null && pageCount > 0 && <> من {formatNumber(pageCount)}</>}
        </p>
        <button
          type="button"
          className="button"
          disabled={last}
          onClick={() => {
            onPage(page + 1)
          }}
        >
          الصفحة التالية
        </button>
        <button
          type="button"
          className="button"
          disabled={zoom === 0}
          onClick={() => {
            setZoom(zoom - 1)
          }}
        >
          تصغير
        </button>
        <button
          type="button"
          className="button"
          disabled={zoom === ZOOMS.length - 1}
          onClick={() => {
            setZoom(zoom + 1)
          }}
        >
          تكبير
        </button>
        <span className="muted">{formatNumber(Math.round(scale * 100))}٪</span>
      </div>
      {/* Focusable: a zoomed picture scrolls, and a keyboard user scrolls it with the arrows. */}
      <div ref={viewRef} className="terms__page-view" role="region" aria-label="عرض الصفحة" tabIndex={0}>
        {current === null && (
          <p className="muted" role="status">
            جارٍ تحميل صورة الصفحة…
          </p>
        )}
        {current !== null && 'url' in current && (
          <img
            src={current.url}
            alt={`صورة الصفحة ${formatNumber(page)} من ${of}`}
            style={{ inlineSize: `${String(scale * 100)}%` }}
          />
        )}
        {current !== null && 'problem' in current && (
          <>
            <p className="notice" role="status">
              {current.problem}
            </p>
            {current.retry && (
              <button
                type="button"
                className="button"
                onClick={() => {
                  // The button leaves with the message: focus stays in the panel, on the view.
                  viewRef.current?.focus()
                  setAttempt((count) => count + 1)
                }}
              >
                إعادة المحاولة
              </button>
            )}
          </>
        )}
      </div>
    </aside>
  )
}

interface InputProps {
  readonly id: string
  readonly label: string
  readonly value: string
  readonly onChange: (value: string) => void
  readonly error: string | undefined
  readonly reading: ContractTerms['readings'][TermsField]
  readonly disabled?: boolean
  readonly inputMode?: 'decimal' | 'numeric'
  readonly placeholder: string
  readonly onShowPage: ((page: number) => void) | undefined
}

function TermsInput({
  id,
  label,
  value,
  onChange,
  error,
  reading,
  disabled,
  inputMode,
  placeholder,
  onShowPage,
}: InputProps) {
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const described = [reading !== null ? hintId : null, error !== undefined ? errorId : null].filter(Boolean).join(' ')
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        dir="ltr"
        className="form__input"
        autoComplete="off"
        value={value}
        placeholder={placeholder}
        inputMode={inputMode ?? 'numeric'}
        disabled={disabled === true}
        aria-invalid={error !== undefined}
        {...(described === '' ? {} : { 'aria-describedby': described })}
        onChange={(event) => {
          onChange(event.target.value)
        }}
      />
      {reading !== null && (
        <p id={hintId} className="muted terms__reading">
          المقروء آليًا: <bdi dir="ltr">{reading.value}</bdi> · صفحة {formatNumber(reading.page)}
          {onShowPage !== undefined && (
            <>
              {' '}
              <button
                type="button"
                className="button"
                aria-label={`اعرض الصفحة ${formatNumber(reading.page)} لقيمة ${label}`}
                onClick={() => {
                  onShowPage(reading.page)
                }}
              >
                اعرض الصفحة
              </button>
            </>
          )}
        </p>
      )}
      {error !== undefined && (
        <p id={errorId} className="problem">
          {error}
        </p>
      )}
    </div>
  )
}

interface ShowroomInputProps {
  readonly id: string
  readonly showroom: Showroom
  readonly needsReview: boolean
  readonly value: string
  readonly error: string | undefined
  readonly onChange: (value: string) => void
}

/**
 * «اسم المعرض» (P-22): one text field. A name that only the file name suggests is labelled as
 * such; on «يحتاج مراجعة» the confirmed name is shown beside the new suggestion.
 */
function ShowroomInput({ id, showroom, needsReview, value, error, onChange }: ShowroomInputProps) {
  const hintId = `${id}-hint`
  const errorId = `${id}-error`
  const { name, suggested } = showroom
  const review = needsReview && name !== null && suggested !== null && suggested !== name
  const hint = review ? (
    <>
      الاسم المؤكد: <bdi>{name}</bdi> · {SUGGESTED_FROM_FILE} الجديد: <bdi>{suggested}</bdi>
    </>
  ) : name === null && suggested !== null ? (
    <>
      {SUGGESTED_FROM_FILE}: <bdi>{suggested}</bdi>
    </>
  ) : null
  const described = [hint !== null ? hintId : null, error !== undefined ? errorId : null].filter(Boolean).join(' ')
  return (
    <div className="field">
      <label htmlFor={id}>اسم المعرض</label>
      <input
        id={id}
        dir="auto"
        className="form__input"
        autoComplete="off"
        maxLength={SHOWROOM_MAX}
        value={value}
        aria-invalid={error !== undefined}
        {...(described === '' ? {} : { 'aria-describedby': described })}
        onChange={(event) => {
          onChange(event.target.value)
        }}
      />
      {hint !== null && (
        <p id={hintId} className={review ? 'notice' : 'muted'}>
          {hint}
        </p>
      )}
      <p className="muted">اترك الحقل فارغًا لحذف اسم المعرض.</p>
      {error !== undefined && (
        <p id={errorId} className="problem">
          {error}
        </p>
      )}
    </div>
  )
}

export interface TermsFieldsProps {
  /** A unique prefix for the field IDs. */
  readonly idPrefix: string
  readonly terms: ContractTerms
  readonly draft: Draft
  readonly errors: DraftErrors
  readonly onChange: (change: Partial<Draft>) => void
  /** The reason field: only where a confirmed value can be changed (PUT). */
  readonly withReason: boolean
  /** Opens a reading's page in the page panel. */
  readonly onShowPage?: (page: number) => void
}

/** The terms inputs: dates, Hijri dates, rent, the «غير مذكور في العقد» marks, the reason. */
export function TermsFields({ idPrefix, terms, draft, errors, onChange, withReason, onShowPage }: TermsFieldsProps) {
  const confirmed = terms.confirmed
  return (
    <>
      {terms.needsReview && (
        <p className="notice" role="note">
          {NEEDS_REVIEW}: قراءة أحدث للعقد تختلف عن القيمة المؤكدة.
        </p>
      )}
      <p className="muted">
        {confirmed === null
          ? 'القيم معبأة مما قُرئ آليًا من العقد ولم يؤكدها أحد بعد. قارنها بالصفحة ثم أكّدها أو صحّحها.'
          : 'القيم الظاهرة هي المؤكدة. تغيير أي منها يحتاج سببًا.'}
      </p>
      <TermsInput
        id={`${idPrefix}-start`}
        label="تاريخ البداية (ميلادي)"
        placeholder="2025-01-31"
        value={draft.start}
        onChange={(start) => {
          onChange({ start })
        }}
        error={errors.start}
        reading={terms.readings.start_date}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-start-hijri`}
        label="تاريخ البداية (هجري، اختياري)"
        placeholder="1446-07-01"
        value={draft.startHijri}
        onChange={(startHijri) => {
          onChange({ startHijri })
        }}
        error={errors.startHijri}
        reading={terms.readings.start_hijri}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-end`}
        label="تاريخ النهاية (ميلادي)"
        placeholder="2025-12-31"
        value={draft.endNotStated ? '' : draft.end}
        disabled={draft.endNotStated}
        onChange={(end) => {
          onChange({ end })
        }}
        error={errors.end}
        reading={terms.readings.end_date}
        onShowPage={onShowPage}
      />
      <label className="checks__item">
        <input
          type="checkbox"
          checked={draft.endNotStated}
          onChange={(event) => {
            onChange({ endNotStated: event.target.checked })
          }}
        />
        تاريخ النهاية {NOT_STATED}
      </label>
      <TermsInput
        id={`${idPrefix}-end-hijri`}
        label="تاريخ النهاية (هجري، اختياري)"
        placeholder="1447-06-30"
        value={draft.endHijri}
        onChange={(endHijri) => {
          onChange({ endHijri })
        }}
        error={errors.endHijri}
        reading={terms.readings.end_hijri}
        onShowPage={onShowPage}
      />
      <TermsInput
        id={`${idPrefix}-rent`}
        label="الأجرة السنوية (ريال)"
        placeholder="120000.50"
        inputMode="decimal"
        value={draft.rentNotStated ? '' : draft.rent}
        disabled={draft.rentNotStated}
        onChange={(rent) => {
          onChange({ rent })
        }}
        error={errors.rent}
        reading={terms.readings.annual_rent}
        onShowPage={onShowPage}
      />
      <label className="checks__item">
        <input
          type="checkbox"
          checked={draft.rentNotStated}
          onChange={(event) => {
            onChange({ rentNotStated: event.target.checked })
          }}
        />
        الأجرة السنوية {NOT_STATED}
      </label>
      {terms.showroom !== null && (
        <ShowroomInput
          id={`${idPrefix}-showroom`}
          showroom={terms.showroom}
          needsReview={terms.needsReview}
          value={draft.showroom}
          error={errors.showroom}
          onChange={(showroom) => {
            onChange({ showroom })
          }}
        />
      )}
      {withReason && confirmed !== null && (
        <div className="field">
          <label htmlFor={`${idPrefix}-reason`}>سبب التعديل (مطلوب عند تغيير قيمة مؤكدة)</label>
          <textarea
            id={`${idPrefix}-reason`}
            className="form__textarea"
            maxLength={REASON_MAX}
            value={draft.reason}
            aria-invalid={errors.reason !== undefined}
            {...(errors.reason === undefined ? {} : { 'aria-describedby': `${idPrefix}-reason-error` })}
            onChange={(event) => {
              onChange({ reason: event.target.value })
            }}
          />
          {errors.reason !== undefined && (
            <p id={`${idPrefix}-reason-error`} className="problem">
              {errors.reason}
            </p>
          )}
        </div>
      )}
    </>
  )
}
