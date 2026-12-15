import { Link } from 'react-router'

export function NoPermission() {
  return (
    <section className="panel" aria-labelledby="no-permission-title">
      <h2 id="no-permission-title" className="panel__title">
        لا تملك صلاحية عرض هذه الصفحة
      </h2>
      <p className="muted">تظهر القائمة عناصر يستطيع حسابك استخدامها فقط. الخادم يقرر الصلاحية.</p>
      <p>
        <Link to="/contracts">العودة إلى العقود</Link>
      </p>
    </section>
  )
}

export function NotFound() {
  return (
    <section className="panel" aria-labelledby="not-found-title">
      <h2 id="not-found-title" className="panel__title">
        الصفحة غير موجودة
      </h2>
      <p>
        <Link to="/contracts">العودة إلى العقود</Link>
      </p>
    </section>
  )
}
