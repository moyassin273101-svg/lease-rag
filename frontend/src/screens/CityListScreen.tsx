import { useEffect, useState } from 'react'

import { MockBadge } from '../components/MockBadge'
import { loadAdminCities, type AdminCity } from '../mocks/admin'
import { formatNumber } from '../utils/format'

/** The city list (OPEN-20). Adding a city and variants needs `city:manage` and has no API yet. */
export function CityListScreen() {
  const [cities, setCities] = useState<AdminCity[] | null>(null)

  useEffect(() => {
    let active = true
    void loadAdminCities().then((items) => {
      if (active) {
        setCities(items)
      }
    })
    return () => {
      active = false
    }
  }, [])

  return (
    <section className="admin__panel" aria-labelledby="cities-title">
      <div className="panel__head">
        <h3 id="cities-title" className="admin__subtitle">
          المدن
        </h3>
        <MockBadge label="قائمة المدن" />
      </div>
      <p className="muted">
        المدينة المحجوزة «غير مسندة» نظامية ولا يمكن منحها لمستخدم ولا اختيارها كمدينة عقد.
      </p>
      {cities === null && <p className="muted">جارٍ التحميل…</p>}
      {cities !== null && (
        <div className="table-scroll">
          <table className="table">
            <caption className="visually-hidden">قائمة المدن وأسماؤها البديلة</caption>
            <thead>
              <tr>
                <th scope="col">المدينة</th>
                <th scope="col">الرمز</th>
                <th scope="col">أسماء بديلة</th>
                <th scope="col">العقود</th>
                <th scope="col">النوع</th>
              </tr>
            </thead>
            <tbody>
              {cities.map((city) => (
                <tr key={city.id}>
                  <td>{city.nameAr}</td>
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
                  <td>{formatNumber(city.contractCount)}</td>
                  <td>
                    {city.isSystem ? (
                      <span className="badge badge--system">نظامية</span>
                    ) : (
                      <span className="badge">عادية</span>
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
