import { settlementStoreShare } from './settlementDisplay.js'

export function settlementList(sources) {
  const people = new Map()
  for (const [key, entries] of Object.entries(sources)) {
    for (const item of entries) {
      const id = item.cast_id
      if (!people.has(id)) people.set(id, { id, name: item.cast_name, adjustments: [] })
      const person = people.get(id)
      if (key === 'adjustments') person.adjustments.push(item)
      else person[key] = item
    }
  }
  return [...people.values()].map(person => {
    const { actual, estimate, envelope, accounting, entry, adjustments } = person
    const l = person.ledger
    const alert = l?.missing ? '前日未確定' : l?.opening ? '要照合' : l?.stale ? '要再確認' : l?.unfinished ? '実績待ち'
      : l?.required && !l.closed ? '実受取待ち' : l?.difference ? '回収差額' : ''
    const amounts = estimate || (l?.closed ? l : null)
    const pending = !!amounts?.pending
    const short = amounts?.shortfall < 0
    const waiting = !!(alert || (accounting && !entry) || (envelope && !envelope.received) || actual?.can_register_by_store)
    const check = envelope?.needs_reconfirmation || actual?.unrecorded_prior_dates?.length || amounts?.pay < 0
    const status = alert || (pending ? '決済未設定' : short ? '受取不足' : check ? '要確認'
      : waiting ? '確認待ち' : entry || envelope?.received || actual?.cash_handover_recorded ? '確認済' : '—')
    return {
      ...person, status, waiting, review: !!(alert || pending || short || check), short,
      sales: actual?.total_sales, pay: actual?.compensation, share: settlementStoreShare(actual),
      net: actual?.net_pay, cash: amounts?.cash, deposit: amounts?.deposit,
      take: amounts?.take_home, shortage: amounts?.shortfall,
      refund: l?.refunds?.reduce((total, month) => total + month.amount, 0),
      due: l?.refunds?.some(m => m.due && m.amount > 0),
      adjustment: l ? l.balance : adjustments.reduce((sum, a) => sum + a.amount, 0)
    }
  })
}

const normalize = s => s.normalize('NFKC').toLowerCase().replace(/\s/g, '')
export function selectPeople(people, search, filter, key, direction) {
  const query = normalize(search)
  return people.filter(p => normalize(p.name).includes(query) && (!filter || p[filter]))
    .sort((a, b) => {
      if (a[key] == null || b[key] == null) return Number(a[key] == null) - Number(b[key] == null)
      return direction * (typeof a[key] === 'string'
        ? a[key].localeCompare(b[key], 'ja', { numeric: true }) : a[key] - b[key])
    })
}
