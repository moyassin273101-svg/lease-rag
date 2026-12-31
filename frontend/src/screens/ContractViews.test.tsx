// The views of the contracts and the derived status (docs/design/bulk-import-design.md, 5.0 and
// 5.1) on the readers' list, the administrators' table and the contract page. Synthetic data only.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { parseAdminContract } from '../api/adminContracts'
import { ConfirmedRenewal, ContractStatus } from '../components/ContractStatusBadge'
import { calls, empty, json, NO_UPCOMING, stubApi, type Routes } from '../test/stubApi'

const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const RENEWING_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa9'
const RENEWED_BY = { contract_id: RENEWING_ID, contract_number: 'SYN-6009' }

const contract = (n: number, change: Record<string, unknown> = {}) => ({
  id: `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa${String(n)}`,
  contract_number: `SYN-600${String(n)}`,
  showroom_name: null,
  city: RIYADH,
  status: 'active',
  renewed_by: null,
  effective_from: '2026-01-01',
  effective_to: '2027-12-31',
  unconfirmed: [],
  archived: false,
  ...change,
})
const adminContract = (n: number, change: Record<string, unknown> = {}) => ({
  ...contract(n),
  start_hijri: null,
  end_hijri: null,
  annual_rent: null,
  end_not_stated: false,
  rent_not_stated: false,
  lessee_name: null,
  unit_number: null,
  confirmation: 'confirmed',
  number_confirmed_at: null,
  terms_confirmed_at: null,
  number_confirmed_by: null,
  terms_confirmed_by: null,
  version: 1,
  version_count: 1,
  newer_version_pending: false,
  page_count: 3,
  created_at: '2026-11-20T10:00:00Z',
  ...change,
})

const list = (view: string, extra = '') => `GET /api/contracts?limit=20&view=${view}${extra}`
const ask = (view: string, extra = '') => `GET /api/contracts?limit=1&view=${view}${extra}`
const adminList = (view: string, extra = '') => `GET /api/admin/contracts?limit=20&view=${view}${extra}`
const adminAsk = (view: string, extra = '') => `GET /api/admin/contracts?limit=1&view=${view}${extra}`
const page = (...items: unknown[]) => json({ items, next_cursor: null, total: items.length })

function open(path: string, permissions: string[], routes: Routes) {
  window.history.replaceState(null, '', path)
  const fetchMock = stubApi({
    'GET /api/health/live': json({ status: 'ok' }),
    'GET /api/me': json({ display_name: 'قارئ تجريبي', cities: [RIYADH], permissions }),
    ...NO_UPCOMING,
    ...routes,
  })
  render(<App />)
  return fetchMock
}
const reader = (routes: Routes, path = '/contracts') => open(path, ['contract:read'], routes)
const admin = (routes: Routes) => open('/admin/contracts', ['contract:read_details'], routes)

const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent)
const tab = (name: string) => screen.getByRole('tab', { name })
const selected = () => screen.getByRole('tab', { selected: true }).textContent

afterEach(() => {
  cleanup()
})

describe('readers’ list: the views', () => {
  it('opens on the current contracts, and the archive is asked for by its view', async () => {
    const fetchMock = reader({
      [list('current')]: page(contract(1)),
      [list('archive')]: page(contract(2, { status: 'expired' }), contract(3, { status: 'renewed' })),
    })
    await screen.findByText('SYN-6001')
    expect(tabs()).toEqual(['العقود السارية', 'الأرشيف'])
    expect(selected()).toBe('العقود السارية')
    fireEvent.click(tab('الأرشيف'))
    await screen.findByText('SYN-6002')
    expect(screen.getByText('SYN-6003')).toBeInTheDocument()
    expect(screen.queryByText('SYN-6001')).not.toBeInTheDocument()
    expect(selected()).toBe('الأرشيف')
    expect(screen.getByRole('tabpanel', { name: 'الأرشيف' })).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(list('archive'))
    expect(window.location.search).toBe('')
  })

  it('has an upcoming tab only when the server returns such a contract, with the start date', async () => {
    const coming = contract(4, { status: 'not_started', effective_from: '2027-03-01' })
    reader({ [list('current')]: page(), [ask('upcoming')]: page(coming), [list('upcoming')]: page(coming) })
    fireEvent.click(await screen.findByRole('tab', { name: 'العقود القادمة' }))
    expect(await screen.findByText('يبدأ في ١ مارس ٢٠٢٧')).toBeInTheDocument()
    expect(tabs()).toEqual(['العقود السارية', 'العقود القادمة', 'الأرشيف'])
  })

  it('a failed question about upcoming contracts leaves the list usable and is asked again', async () => {
    let fail = true
    const coming = contract(4, { status: 'not_started' })
    reader({
      [list('current')]: page(contract(1)),
      [ask('upcoming')]: () => (fail ? empty(500)() : page(coming)()),
    })
    await screen.findByText('SYN-6001')
    expect(tabs()).toEqual(['العقود السارية', 'الأرشيف'])
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    expect(await screen.findByRole('tab', { name: 'العقود القادمة' })).toBeInTheDocument()
  })

  it('the answer of the view that was left is dropped', async () => {
    let late: (response: Response) => void = () => undefined
    reader({
      [list('current')]: () => new Promise<Response>((resolve) => { late = resolve }),
      [list('archive')]: page(contract(2, { status: 'expired' })),
    })
    fireEvent.click(await screen.findByRole('tab', { name: 'الأرشيف' }))
    await screen.findByText('SYN-6002')
    await act(async () => {
      late(page(contract(1))())
      await new Promise((resolve) => setTimeout(resolve, 20))
    })
    expect(screen.queryByText('SYN-6001')).not.toBeInTheDocument()
  })

  it('a search that finds nothing here names the view that has it, and opens it with the same text', async () => {
    const q = '&q=SYN-6002'
    const old = contract(2, { status: 'expired' })
    reader({
      [list('current')]: page(contract(1)),
      [list('current', q)]: page(),
      [ask('upcoming', q)]: page(),
      [ask('archive', q)]: page(old),
      [list('archive', q)]: page(old),
    })
    await screen.findByText('SYN-6001')
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'SYN-6002' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    fireEvent.click(await screen.findByRole('button', { name: 'عرضها في «الأرشيف»' }))
    expect(await screen.findByText('SYN-6002')).toBeInTheDocument()
    expect(selected()).toBe('الأرشيف')
    await vi.waitFor(() => {
      expect(tab('الأرشيف')).toHaveFocus()
    })
  })

  it('the arrow keys move the focus right to left and open nothing', async () => {
    const fetchMock = reader({ [list('current')]: page(contract(1)) })
    await screen.findByText('SYN-6001')
    const before = calls(fetchMock).length
    tab('العقود السارية').focus()
    fireEvent.keyDown(tab('العقود السارية'), { key: 'ArrowLeft' })
    expect(tab('الأرشيف')).toHaveFocus()
    fireEvent.keyDown(tab('الأرشيف'), { key: 'ArrowRight' })
    expect(tab('العقود السارية')).toHaveFocus()
    fireEvent.keyDown(tab('العقود السارية'), { key: 'End' })
    expect(tab('الأرشيف')).toHaveFocus()
    expect(selected()).toBe('العقود السارية')
    expect(calls(fetchMock)).toHaveLength(before)
  })

  it('marks an end date that is not known, and an unknown status does not break the list', async () => {
    reader({
      [list('current')]: page(
        contract(1, { effective_to: null }),
        contract(2, { status: 'suspended' }),
        contract(3, { status: 'constructor' }),
      ),
    })
    await screen.findByText('SYN-6001')
    const rows = screen.getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('تاريخ النهاية غير معروف')
    expect(rows[1]).toHaveTextContent('حالة غير معروفة')
    expect(rows[1]).not.toHaveTextContent('suspended')
    expect(rows[1]).not.toHaveTextContent('تاريخ النهاية غير معروف')
    expect(rows[2]).toHaveTextContent('حالة غير معروفة')
  })
})

describe('administrators’ table: the views', () => {
  it('opens on current; a chosen status opens the view that holds it; a tab clears the status', async () => {
    admin({
      [adminList('current')]: page(adminContract(1)),
      [adminList('archive', '&status=expired')]: page(adminContract(2, { status: 'expired' })),
      [adminList('archive')]: page(adminContract(2, { status: 'expired' }), adminContract(3, { status: 'renewed' })),
    })
    await screen.findByText('SYN-6001')
    expect(tabs()).toEqual(['العقود السارية', 'الأرشيف'])
    fireEvent.change(screen.getByLabelText('الحالة'), { target: { value: 'expired' } })
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))
    await screen.findByText('SYN-6002')
    expect(selected()).toBe('الأرشيف')
    fireEvent.click(tab('الأرشيف'))
    expect(await screen.findByText('SYN-6003')).toBeInTheDocument()
    expect(screen.getByLabelText('الحالة')).toHaveValue('')
  })

  it('shows the upcoming tab by the server’s total and says where a search has a match', async () => {
    const coming = adminContract(4, { status: 'not_started', effective_from: '2027-03-01' })
    const q = '&q=SYN-6004'
    admin({
      [adminList('current')]: page(adminContract(1)),
      [adminAsk('upcoming')]: page(coming),
      [adminList('current', q)]: page(),
      [adminAsk('upcoming', q)]: page(coming),
      [adminAsk('archive', q)]: page(),
      [adminList('upcoming', q)]: page(coming),
    })
    await screen.findByRole('tab', { name: 'العقود القادمة' })
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'SYN-6004' } })
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))
    fireEvent.click(await screen.findByRole('button', { name: 'عرضها في «العقود القادمة»' }))
    expect(await screen.findByText('يبدأ في ١ مارس ٢٠٢٧')).toBeInTheDocument()
  })

  it('an unknown status is a row like any other; «not stated» is not «unknown»', async () => {
    expect(parseAdminContract(adminContract(1, { status: 'suspended' }))?.status).toBe('suspended')
    admin({
      [adminList('current')]: page(
        adminContract(1, { status: 'suspended', effective_to: null }),
        adminContract(2, { effective_to: null, end_not_stated: true }),
      ),
    })
    const first = (await screen.findByText('SYN-6001')).closest('tr')
    expect(first).toHaveTextContent('حالة غير معروفة')
    expect(first).toHaveTextContent('تاريخ النهاية غير معروف')
    const second = screen.getByText('SYN-6002').closest('tr')
    expect(second).toHaveTextContent('غير مذكور في العقد')
    expect(second).not.toHaveTextContent('غير معروف')
  })
})

describe('the status of a contract', () => {
  const show = (change: { status: string; renewedBy?: { contractId: string; contractNumber: string } | null }) =>
    render(
      <MemoryRouter>
        <ContractStatus contract={{ renewedBy: null, effectiveFrom: '2027-03-01', ...change }} />
      </MemoryRouter>,
    ).container

  it('in the gap: expired, and a confirmed renewal is named', () => {
    const renewedBy = { contractId: RENEWING_ID, contractNumber: 'SYN-6009' }
    expect(show({ status: 'expired', renewedBy })).toHaveTextContent('منتهي يوجد تجديد مؤكد: SYN-6009')
  })

  it('expired alone, and an early renewal of a current contract, say nothing of a renewal', () => {
    expect(show({ status: 'expired' }).textContent).toBe('منتهي')
    const renewedBy = { contractId: RENEWING_ID, contractNumber: 'SYN-6009' }
    expect(show({ status: 'active', renewedBy }).textContent).toBe('ساري')
  })

  it('the renewal text has the date when there is one', () => {
    expect(render(<ConfirmedRenewal startsOn="2027-03-01" />).container.textContent).toBe(
      'يبدأ التجديد في ١ مارس ٢٠٢٧',
    )
    expect(render(<ConfirmedRenewal startsOn={null} />).container.textContent).toBe('يوجد تجديد مؤكد')
  })

  it('the contract page shows the gap, the unknown end and the hidden flag', async () => {
    const shown = contract(1, { status: 'expired', renewed_by: RENEWED_BY, effective_to: null, archived: true })
    reader({ [`GET /api/contracts/${shown.id}`]: json({ ...shown, page_count: 2 }) }, `/contracts/${shown.id}`)
    const heading = await screen.findByRole('heading', { name: /SYN-6001/ })
    const section = heading.closest('section')
    if (section === null) {
      throw new Error('no section')
    }
    expect(within(section).getByRole('link', { name: 'SYN-6009' })).toBeInTheDocument()
    expect(section).toHaveTextContent('يوجد تجديد مؤكد')
    expect(section).toHaveTextContent('تاريخ النهاية غير معروف')
    expect(within(section).getByText('عقد مخفي')).toBeInTheDocument()
    expect(section).not.toHaveTextContent(/أرشي?ف/)
  })
})
