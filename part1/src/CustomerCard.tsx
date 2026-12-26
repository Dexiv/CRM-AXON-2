import {t as uiText,useLocale,formatDateTime} from './i18n/locale'
import {useState, useEffect, useRef} from 'react'
import {api, ApiError, root} from './api'
import {contactLine, caseRow, caseStageTitle} from './contacts'
import {customerText} from './customerCopy'
import type {Customer} from './contacts'
import {modeName} from './shared'
import type {Run} from './shared'

const PAGE = 20
type Opened = NonNullable<ReturnType<typeof caseRow>>

/** Existing staff history, reused in the directory and in the case. The
 *  server, not this component, authorizes every history page and its contacts. */
export function CustomerCard({id, stamp, fetch, run, open, close, headingId}: {id: string, stamp: string, fetch: Run, run: Run, open: (row: Opened) => Promise<void>, close: () => void, headingId?:string}) {
  const locale=useLocale()
  const t=(key:Parameters<typeof customerText>[0])=>customerText(key,locale)
  const [customer, setCustomer] = useState<Customer>()
  const [failed, setFailed] = useState(false)
  const [refresh,setRefresh]=useState(0)
  const generation=useRef(0)
  const scope=root
  const url = (offset: number) => scope + '/customers/' + id + '?limit=' + PAGE + '&offset=' + offset
  useEffect(() => {
    const ticket=++generation.current
    setCustomer(undefined); setFailed(false)
    fetch(async () => {
      try {
        const item=await api<Customer>(url(0))
        if(generation.current===ticket)setCustomer(item)
      } catch (e) {
        if(generation.current===ticket){setCustomer(undefined);setFailed(true);throw e}
      }
    })
    return()=>{generation.current++}
  }, [scope,id,stamp,refresh])
  async function more() {
    if (customer?.next_offset == null) return
    const ticket=generation.current
    try {
      const page = await api<Customer>(url(customer.next_offset))
      if(generation.current!==ticket)return
      setCustomer(c => c && {...page, chats: [...c.chats, ...page.chats.filter(x => !c.chats.some(y => y.chat_id === x.chat_id))], cases: [...c.cases, ...page.cases.filter(x => !c.cases.some(y => y.case_id === x.case_id))]})
    }catch(e){
      if(generation.current===ticket){
        if(e instanceof ApiError&&['denied','not_found','contact_restricted'].includes(e.code)){setCustomer(undefined);setFailed(true)}
        throw e
      }
    }
  }
  const contact = customer && contactLine(customer.contacts, customer.contacts.contact ? 'customer' : null)
  return <section className="panel customer-history" aria-label={uiText("Карточка клиента")}>
    <div className="spread"><h3 id={headingId} tabIndex={headingId?-1:undefined}>{uiText("Карточка клиента")}{customer ? ' · ' + customer.name : ''}</h3><button onClick={close}>{uiText("Закрыть")}</button></div>
    {!customer ? failed ? <div role="status" className="stack-tight"><small>{t('failed')}</small><button type="button" onClick={()=>setRefresh(n=>n+1)}>{t('retry')}</button></div>
      : <small role="status">{uiText("Загрузка…")}</small> : <>
      {contact ? <div className="line">{contact.label}<b>{contact.value}</b></div> : <small>{uiText("Общий контакт скрыт или не указан.")}</small>}
      <small>{t('loadedChats')}{customer.chats.length}{t('loadedCases')}{customer.cases.length}{uiText(" · показаны заявки, доступные вашей роли.")}</small>
      {!customer.cases.length&&<p>{t('noCases')}</p>}
      {customer.cases.map(c => {
        const row = caseRow(c, customer.chats, customer.name)
        const chat = customer.chats.find(x => x.chat_id === c.chat_id)
        return <div className="line" key={c.case_id}>
          <div><b>№ {c.case_number} · {caseStageTitle(c)}</b>
            <small>{chat ? chat.profile + ' · v' + chat.version + ' · ' + modeName[chat.mode] : ''}{chat?.closed_at?' · '+t('closed'):''}</small>
            {c.updated_at&&<small>{formatDateTime(c.updated_at,{dateStyle:'short',timeStyle:'short'},locale)}</small>}</div>
          {row && <button onClick={() => run(() => open(row))}>{uiText("Открыть")}</button>}</div>
      })}
      {customer.next_offset !== null && <button onClick={() => run(more)}>{uiText("Показать ещё")}</button>}</>}
  </section>
}
