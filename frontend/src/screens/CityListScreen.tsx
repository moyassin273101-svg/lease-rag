import { useId, useState, type SyntheticEvent } from 'react'

import type { ApiResult } from '../api/client'
import type { AdminCity, AdminPort, CityChange } from '../ports/admin'
import {
  AdminLoadStatus,
  DoneNotice,
  ConfirmStep,
  SampleBadge,
  failureText,
  useAdminData,
  useFocusReturn,
} from './admin/common'

const readCities = (port: AdminPort, signal: AbortSignal): Promise<ApiResult<AdminCity[]>> =>
  port.listAdminCities(signal)

const CITY_TEXTS = {
  conflict: 'يوجد بالفعل مدينة أو اسم بديل بهذه القيمة.',
  invalid: 'إحدى القيم غير صالحة.',
  notFound: 'المدينة غير موجودة أو لا يمكن تعديلها.',
}

const CODE_PATTERN = /^[A-Z][A-Z0-9_]{1,31}$/

function nameProblem(value: string): boolean {
  const name = value.trim()
  return name === '' || name.length > 100 || /[\x00-\x1f\x7f]/.test(name)
}

interface ResultHandlers {
  readonly onDone: (message: string) => void
  readonly onSessionEnded: () => void
}

function CreateCityForm({ port, onDone, onSessionEnded }: ResultHandlers & { port: AdminPort }) {
  const formId = useId()
  const [code, setCode] = useState('')
  const [name, setName] = useState('')
  const [nameAr, setNameAr] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)

  async function submit(event: SyntheticEvent) {
    event.preventDefault()
    if (!CODE_PATTERN.test(code)) {
      setProblem('الرمز: حرف لاتيني كبير أولًا، ثم حروف كبيرة أو أرقام أو «_»، من ٢ إلى ٣٢ محرفًا.')
      return
    }
    if (nameProblem(name) || nameProblem(nameAr)) {
      setProblem('أدخل الاسمين (حتى ١٠٠ محرف لكل منهما).')
      return
    }
    setBusy(true)
    setProblem(null)
    const result = await port.createCity({ code, name: name.trim(), nameAr: nameAr.trim() })
    setBusy(false)
    if (result.kind === 'ok') {
      setCode('')
      setName('')
      setNameAr('')
      onDone(`أُضيفت مدينة ${result.data.nameAr}.`)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setProblem(failureText(result, CITY_TEXTS))
    }
  }

  return (
    <form className="admin__form" aria-labelledby={`${formId}-title`} onSubmit={(event) => void submit(event)} noValidate>
      <h4 id={`${formId}-title`} className="admin__subtitle">
        إضافة مدينة
      </h4>
      <label className="form__label" htmlFor={`${formId}-code`}>
        الرمز
      </label>
      <input
        id={`${formId}-code`}
        className="form__input"
        dir="ltr"
        autoComplete="off"
        maxLength={32}
        value={code}
        disabled={busy}
        onChange={(event) => {
          setCode(event.target.value)
        }}
      />
      <label className="form__label" htmlFor={`${formId}-name-ar`}>
        الاسم بالعربية
      </label>
      <input
        id={`${formId}-name-ar`}
        className="form__input"
        autoComplete="off"
        maxLength={100}
        value={nameAr}
        disabled={busy}
        onChange={(event) => {
          setNameAr(event.target.value)
        }}
      />
      <label className="form__label" htmlFor={`${formId}-name`}>
        الاسم بالإنجليزية
      </label>
      <input
        id={`${formId}-name`}
        className="form__input"
        dir="ltr"
        autoComplete="off"
        maxLength={100}
        value={name}
        disabled={busy}
        onChange={(event) => {
          setName(event.target.value)
        }}
      />
      <button type="submit" className="button button--primary" disabled={busy}>
        إضافة المدينة
      </button>
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </form>
  )
}

function CityActions({
  port,
  city,
  onDone,
  onSessionEnded,
}: ResultHandlers & { port: AdminPort; city: AdminCity }) {
  const fieldId = useId()
  const [mode, setMode] = useState<'idle' | 'rename' | 'variant' | 'confirm-off'>('idle')
  const [name, setName] = useState(city.name)
  const [nameAr, setNameAr] = useState(city.nameAr)
  const [variant, setVariant] = useState('')
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const { container, remember } = useFocusReturn<HTMLDivElement>(mode === 'idle')

  async function change(body: CityChange, message: string) {
    setBusy(true)
    setProblem(null)
    const result = await port.updateCity(city.id, body)
    setBusy(false)
    if (result.kind === 'ok') {
      setMode('idle')
      setVariant('')
      onDone(message)
    } else if (result.kind === 'unauthorized') {
      onSessionEnded()
    } else {
      setProblem(failureText(result, CITY_TEXTS))
    }
  }

  function rename(event: SyntheticEvent) {
    event.preventDefault()
    if (nameProblem(name) || nameProblem(nameAr)) {
      setProblem('أدخل الاسمين (حتى ١٠٠ محرف لكل منهما).')
      return
    }
    const body: { name?: string; nameAr?: string } = {}
    if (name.trim() !== city.name) {
      body.name = name.trim()
    }
    if (nameAr.trim() !== city.nameAr) {
      body.nameAr = nameAr.trim()
    }
    if (body.name === undefined && body.nameAr === undefined) {
      setMode('idle')
      return
    }
    void change(body, `حُدّث اسم مدينة ${city.nameAr}.`)
  }

  function addVariant(event: SyntheticEvent) {
    event.preventDefault()
    if (nameProblem(variant)) {
      setProblem('أدخل اسمًا بديلًا (حتى ١٠٠ محرف).')
      return
    }
    void change({ addVariants: [variant.trim()] }, `أُضيف اسم بديل لمدينة ${city.nameAr}.`)
  }

  return (
    <div className="city-actions" ref={container}>
      {mode === 'idle' && (
        <div className="row-actions">
          <button
            type="button"
            className="button"
            aria-label={`تعديل الاسم لمدينة ${city.nameAr}`}
            onClick={(event) => {
              remember(event)
              setProblem(null)
              // Start from the current names, never from a cancelled draft.
              setName(city.name)
              setNameAr(city.nameAr)
              setMode('rename')
            }}
          >
            تعديل الاسم
          </button>
          <button
            type="button"
            className="button"
            aria-label={`إضافة اسم بديل لمدينة ${city.nameAr}`}
            onClick={(event) => {
              remember(event)
              setProblem(null)
              setMode('variant')
            }}
          >
            إضافة اسم بديل
          </button>
          {city.isActive ? (
            <button
              type="button"
              className="button"
              aria-label={`إيقاف مدينة ${city.nameAr}`}
              disabled={busy}
              onClick={(event) => {
                remember(event)
                setProblem(null)
                setMode('confirm-off')
              }}
            >
              إيقاف
            </button>
          ) : (
            <button
              type="button"
              className="button"
              aria-label={`تفعيل مدينة ${city.nameAr}`}
              disabled={busy}
              onClick={() => void change({ isActive: true }, `فُعّلت مدينة ${city.nameAr}.`)}
            >
              تفعيل
            </button>
          )}
        </div>
      )}
      {mode === 'confirm-off' && (
        <ConfirmStep
          question={`إيقاف مدينة ${city.nameAr}؟ لن تُسند إليها عقود جديدة، وتبقى عقودها الحالية كما هي.`}
          confirmLabel="تأكيد الإيقاف"
          onConfirm={() => void change({ isActive: false }, `أُوقفت مدينة ${city.nameAr}.`)}
          onCancel={() => {
            setMode('idle')
          }}
        />
      )}
      {mode === 'rename' && (
        <form className="row-form" onSubmit={rename} noValidate>
          <label className="form__label" htmlFor={`${fieldId}-ar`}>
            الاسم بالعربية
          </label>
          <input
            id={`${fieldId}-ar`}
            className="form__input"
            maxLength={100}
            value={nameAr}
            disabled={busy}
            onChange={(event) => {
              setNameAr(event.target.value)
            }}
          />
          <label className="form__label" htmlFor={`${fieldId}-en`}>
            الاسم بالإنجليزية
          </label>
          <input
            id={`${fieldId}-en`}
            className="form__input"
            dir="ltr"
            maxLength={100}
            value={name}
            disabled={busy}
            onChange={(event) => {
              setName(event.target.value)
            }}
          />
          <button type="submit" className="button button--primary" disabled={busy}>
            حفظ
          </button>
          <button
            type="button"
            className="button"
            onClick={() => {
              setMode('idle')
            }}
          >
            إلغاء
          </button>
        </form>
      )}
      {mode === 'variant' && (
        <form className="row-form" onSubmit={addVariant} noValidate>
          <label className="form__label" htmlFor={`${fieldId}-variant`}>
            اسم بديل
          </label>
          <input
            id={`${fieldId}-variant`}
            className="form__input"
            maxLength={100}
            value={variant}
            disabled={busy}
            onChange={(event) => {
              setVariant(event.target.value)
            }}
          />
          <button type="submit" className="button button--primary" disabled={busy}>
            إضافة
          </button>
          <button
            type="button"
            className="button"
            onClick={() => {
              setMode('idle')
            }}
          >
            إلغاء
          </button>
        </form>
      )}
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
    </div>
  )
}

/** Cities and their spelling variants (city:manage). The reserved UNASSIGNED city is read-only. */
export function CityListScreen({ onSessionEnded }: { readonly onSessionEnded: () => void }) {
  const { data, reload } = useAdminData(readCities, onSessionEnded)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeRound, setNoticeRound] = useState(0)
  const cities = data.state === 'ready' ? data.data : null

  function done(message: string) {
    setNoticeRound((count) => count + 1)
    setNotice(message)
    reload()
  }

  return (
    <section className="admin__panel" aria-labelledby="cities-title" aria-busy={data.state === 'loading'}>
      <div className="panel__head">
        <h3 id="cities-title" className="admin__subtitle">
          المدن
        </h3>
        <SampleBadge data={data} label="قائمة المدن" />
      </div>
      <p className="muted">
        المدينة المحجوزة «غير مسندة» نظامية للقراءة فقط. المدينة الموقوفة لا تُسند إليها عقود جديدة.
        الأسماء البديلة تُضاف فقط ولا تُحذف.
      </p>
      <DoneNotice message={notice} round={noticeRound} />
      <AdminLoadStatus data={data} what="قائمة المدن" />
      {data.state === 'ready' && (
        <CreateCityForm port={data.port} onDone={done} onSessionEnded={onSessionEnded} />
      )}
      {cities !== null && cities.length === 0 && <p className="muted">لا توجد مدن.</p>}
      {data.state === 'ready' && cities !== null && cities.length > 0 && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">قائمة المدن وأسماؤها البديلة</caption>
            <thead>
              <tr>
                <th scope="col">المدينة</th>
                <th scope="col">الرمز</th>
                <th scope="col">أسماء بديلة</th>
                <th scope="col">الحالة</th>
                <th scope="col">الإجراءات</th>
              </tr>
            </thead>
            <tbody>
              {cities.map((city) => (
                <tr key={city.id}>
                  <td>
                    {city.nameAr}
                    <span className="table__secondary" dir="ltr">
                      {city.name}
                    </span>
                  </td>
                  <td dir="ltr" className="table__code">
                    {city.code}
                  </td>
                  <td>
                    {city.variants.length === 0 ? (
                      <span className="muted">لا توجد</span>
                    ) : (
                      <ul className="inline-list" aria-label={`أسماء بديلة لمدينة ${city.nameAr}`}>
                        {city.variants.map((variant) => (
                          <li key={variant} className="chip">
                            {variant}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                  <td>
                    {city.isSystem ? (
                      <span className="badge badge--system">نظامية</span>
                    ) : city.isActive ? (
                      <span className="badge badge--ok">نشطة</span>
                    ) : (
                      <>
                        <span className="badge badge--down">موقوفة</span>
                        <span className="table__secondary">لا تُسند إليها عقود جديدة</span>
                      </>
                    )}
                  </td>
                  <td>
                    {city.isSystem ? (
                      <span className="muted">للقراءة فقط</span>
                    ) : (
                      <CityActions
                        port={data.port}
                        city={city}
                        onDone={done}
                        onSessionEnded={onSessionEnded}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
