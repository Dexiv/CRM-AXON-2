import {t as uiText,useLocale} from './i18n/locale'
import {useEffect,useRef,useState} from 'react'
import {api,ApiError,root} from './api'
import type {Notifications as Data} from './api'
import {when} from './serviceRecords'
import type {Run} from './shared'
import {taskSnapshot} from './workspace/workspaceRules'
import {wc} from './workspace/copy'

type Props = {fetch: Run, stamp: string, overdueOnly: boolean, toggleOverdue: () => void}

/** Counts across all accessible profiles of this organisation, not the current queue filter. */
export function Notifications({fetch, stamp, overdueOnly, toggleOverdue}: Props) {
  const locale=useLocale(),[data,setData]=useState<Data>(),[state,setState]=useState<'loading'|'ready'|'error'>('loading')
  const turn=useRef(0)
  async function load(){
    const ticket=++turn.current;setState('loading');setData(undefined)
    try{
      const result=await api<Data>(root+'/part1/notifications')
      if(!taskSnapshot(result))throw Error('invalid notification summary')
      if(ticket===turn.current){setData(result);setState('ready')}
    }catch(e){
      if(ticket===turn.current){setState('error');if(e instanceof ApiError&&e.code==='denied')throw e}
    }
  }
  useEffect(()=>{fetch(load);return()=>{turn.current++}},[stamp])
  return <section className="row notifications" aria-label={uiText("Уведомления")}>
    <div className="ops-notification-title"><strong>{uiText("Мои задачи")}</strong><small>{uiText("По всем профилям организации")}</small></div>
    {state==='loading'&&<small role="status">{wc(locale,'taskLoad')}</small>}
    {state==='error'&&<><small role="alert">{wc(locale,'taskError')}</small><button type="button" onClick={()=>fetch(load)}>{wc(locale,'refresh')}</button></>}
    {state==='ready'&&data&&<>
      <span>{uiText("Назначено мне: ")}<b>{data.assigned}</b></span>
      <span className={data.overdue ? 'overdue' : undefined}>{uiText("Мои просроченные: ")}<b>{data.overdue}</b></span>
      <button aria-pressed={overdueOnly} onClick={toggleOverdue}>{overdueOnly ? uiText("Показать все заявки") : uiText("Только просроченные")}</button>
      {data.handed.length > 0 && <details><summary>{uiText("Передано мне · ")}{data.handed.length}</summary>
        {data.handed.map(h => <p key={h.chat_id + h.created_at}><small>{when(h.created_at)}{uiText(" · от ")}{h.by ?? uiText("системы")}{uiText(" · разговор ")}{h.chat_id.slice(0, 8)}{uiText(", заявок: ")}{h.cases}</small></p>)}
      </details>}
    </>}
  </section>
}
