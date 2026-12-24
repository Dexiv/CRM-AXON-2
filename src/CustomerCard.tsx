import {useState, useEffect} from 'react'
import {api, root} from './api'
import {contactLine, caseRow} from './contacts'
import type {Customer} from './contacts'
import {modeName, stageNames} from './shared'
import type {Run} from './shared'

const PAGE = 20
type Opened = NonNullable<ReturnType<typeof caseRow>>

/** Customer history as the server shows it to this member: shared contact, chats and visible cases. */
/** stamp changes after every action on the open case, so the card never shows a stage or mode from before it. */
export function CustomerCard({id, stamp, fetch, run, open, close}: {id: string, stamp: string, fetch: Run, run: Run, open: (row: Opened) => Promise<void>, close: () => void}) {
  const [customer, setCustomer] = useState<Customer>()
  const [failed, setFailed] = useState(false)
  const url = (offset: number) => root + '/customers/' + id + '?limit=' + PAGE + '&offset=' + offset
  useEffect(() => {
    setCustomer(undefined); setFailed(false)
    fetch(async () => { try { setCustomer(await api<Customer>(url(0))) } catch (e) { setFailed(true); throw e } })
  }, [id, stamp])
  async function more() {
    if (!customer?.next_offset) return
    const page = await api<Customer>(url(customer.next_offset))
    setCustomer(c => c && {...page, chats: [...c.chats, ...page.chats.filter(x => !c.chats.some(y => y.chat_id === x.chat_id))], cases: [...c.cases, ...page.cases.filter(x => !c.cases.some(y => y.case_id === x.case_id))]})
  }
  const contact = customer && contactLine(customer.contacts, customer.contacts.contact ? 'customer' : null)
  return <section className="panel" aria-label="Карточка клиента">
    <div className="spread"><h3>Карточка клиента{customer ? ' · ' + customer.name : ''}</h3><button onClick={close}>Закрыть</button></div>
    {!customer ? <small>{failed ? 'Карточку не удалось загрузить. Закройте её и откройте снова.' : 'Загрузка…'}</small> : <>
      {contact ? <div className="line">{contact.label}<b>{contact.value}</b></div> : <small>Общий контакт скрыт или не указан.</small>}
      <small>Разговоров: {customer.chats.length} · показаны заявки, доступные вашей роли.</small>
      {customer.cases.map(c => {
        const row = caseRow(c, customer.chats, customer.name)
        const chat = customer.chats.find(x => x.chat_id === c.chat_id)
        return <div className="line" key={c.case_id}>
          <div><b>№ {c.case_number} · {c.deal_stage ? stageNames[c.deal_stage] ?? c.deal_stage : 'без этапа'}</b>
            <small>{chat ? chat.profile + ' · v' + chat.version + ' · ' + modeName[chat.mode] : ''}</small></div>
          {row && <button onClick={() => run(() => open(row))}>Открыть</button>}</div>
      })}
      {customer.next_offset !== null && <button onClick={() => run(more)}>Показать ещё</button>}</>}
  </section>
}
