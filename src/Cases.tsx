import {useState, useRef, useEffect} from 'react'
import {api,root,explain} from './api'
import type {User,Row,Deal,Chat,Option} from './api'
import {stageNames,modeName} from './shared'
import type {Props} from './shared'

type Selected={row:Row,chat:Chat,deal:Deal}
export function Cases({code,run,user,note}:Props&{user:User,note:(s:string)=>void}){
 const [rows,setRows]=useState<Row[]>([])
 const [selected,select]=useState<Selected>()
 const [reason,why]=useState('')
 const [reply,text]=useState('')
 const [intent,choose]=useState<Option>()
 const [filter,search]=useState('')
 const [loaded,setLoaded]=useState(false)
 const last=useRef<{body:string,id:string}|null>(null)
 async function load(){
  const list=await api<{cases:Row[]}>(root+'/cases?closed=all&profile='+code)
  setRows(list.cases);setLoaded(true)
 }
 useEffect(()=>{run(load)},[code])
 async function read(row:Row){
  const chat=await api<Chat>(root+'/chats/'+row.chat_id+'?case_id='+row.id)
  const deal=await api<Deal>(root+'/cases/'+row.id+'/deal')
  if(deal.enabled&&deal.case_revision!==chat.revision)throw Error('Данные изменились при открытии. Обновите карточку.')
  select({row,chat,deal});choose(undefined)
 }
 async function command(row:Row,body:object,move=false){
  const key=JSON.stringify([row.id,body])
  if(last.current?.body!==key)last.current={body:key,id:crypto.randomUUID()}
  const url=move?'/cases/'+row.id+'/deal':'/chats/'+row.chat_id
  await api(root+url,{...body,...(move?{}:{case_id:row.id}),event_id:last.current.id})
  last.current=null;why('');text('');choose(undefined)
  note(move?'Этап изменён. Решение записано в историю.':'Действие выполнено.')
  await load()
  await read(row)
 }
 const data=rows.filter(r=>[r.id,r.customer,stageNames[r.deal_stage||'']].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
 function take(r:Row){return <button className="primary" onClick={()=>run(()=>command(r,{action:'take'}))}>Взять диалог</button>}
 return <><div className="spread"><h1>Заявки</h1><button onClick={()=>run(async()=>{await load();if(selected)await read(selected.row)})}>Обновить</button></div>
 <p>До 100 последних заявок. Взятие диалога назначает вам все его заявки. Этап каждой меняется отдельно.</p>
 <div className="columns"><div className="panel"><input aria-label="Поиск по загруженным заявкам" placeholder="Имя, код или этап" value={filter} onChange={e=>search(e.target.value)}/>
 {loaded&&!data.length&&<p>{filter?'Совпадений нет. Очистите поиск.':'Пока нет доступных обращений. Для создания пройдите путь гостя под администратором.'}</p>}
 {data.map(r=><div className="line" key={r.id}>
 <div><b>{r.customer||'Свободный диалог'}</b><small>{r.id.slice(0,8)} · v{r.version} · {modeName[r.mode]}</small>
 <small>{r.deal_stage?stageNames[r.deal_stage]||r.deal_stage:''}{r.deal_review?' · Нужен пересмотр':''}</small></div>
 {r.mode==='waiting'&&user.role==='employee'&&!r.assignee?take(r):<button aria-pressed={selected?.row.id===r.id} onClick={()=>run(async()=>{why('');text('');await read(r)})}>Открыть</button>}
 </div>)}</div>
 {selected? <article className="panel">
 <div className="spread"><h2>{selected.deal.title||'Без воронки'}</h2><small>v{selected.row.version} · {selected.row.id.slice(0,8)}</small></div>
 <b>{modeName[selected.chat.mode]} · {selected.deal.submission_verified?'Подача подтверждена':'Нет подтверждения'}</b>
 {selected.chat.mode==='waiting'&&take(selected.row)}
 <details><summary>Данные заявки</summary>
 {Object.entries(selected.chat.fields).map(([k,v])=><div key={k} className="line">{({adults:'Взрослых',rooms:'Номеров',contact:'Контакт',children_ages:'Дети',category:'Категория',check_in:'Заезд',check_out:'Выезд',kind:'Тип услуги',service:'Услуга',participants:'Участников',session_id:'Занятие'} as Record<string,string>)[k]||k}<b>{String(v)}</b></div>)}</details>
 {selected.deal.enabled&&<>
 <h3>Куда можно перевести</h3>
 <div className="row">{selected.deal.available.map(x=><button key={x.to} aria-pressed={intent?.to===x.to} onClick={()=>{choose(x);why('')}}>{x.title}</button>)}</div>
 {!selected.deal.available.length&&<small>Для вашей роли нет доступного перехода.</small>}
 {selected.deal.unavailable.map(x=><small key={x.to}>{x.title} · {explain[x.blocked_by!]}</small>)}
 {intent&&<form className="confirm" onSubmit={e=>{e.preventDefault();run(()=>command(selected.row,{to:intent.to,expected_revision:selected.deal.revision,expected_case_revision:selected.deal.case_revision,...(intent.reason_required?{reason:reason.trim()}:{})},true))}}>
 <b>{selected.deal.title} → {intent.title}</b>
 {intent.reason_required&&<label>Причина<textarea required maxLength={500} value={reason} onChange={e=>why(e.target.value)}/></label>}
 <button className="primary" disabled={intent.reason_required&&!reason.trim()}>Подтвердить переход</button></form>}
 <details><summary>История переходов · {selected.deal.history.length}</summary>{selected.deal.history.map(h=><p key={h.revision}>{stageNames[h.source]||h.source} → {stageNames[h.target]||h.target} {h.reason}</p>)}</details></>}
 <details><summary>Переписка · {selected.chat.messages.length}</summary>{selected.chat.messages.map(m=><p key={m.seq}><b>{m.author}</b> · {m.body}</p>)}</details>
 {selected.chat.mode==='human'&&selected.chat.owner===user.member&&!selected.chat.closed_at&&<form className="row" onSubmit={e=>{e.preventDefault();run(()=>command(selected.row,{action:'reply',text:reply.trim()}))}}><input aria-label="Ответ гостю" placeholder="Ответ гостю" required value={reply} onChange={e=>text(e.target.value)}/><button disabled={!reply.trim()}>Ответить</button></form>}
 </article>:<div className="placeholder">Выберите обращение в очереди</div>}
 </div></>
}
