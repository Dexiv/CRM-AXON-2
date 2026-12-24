import {useState, useRef, useEffect} from 'react'
import {createRoot} from 'react-dom/client'
import {api,root,examples,explain} from './api'
import type {Code,User,Profile,Graph,Edge,Comparison,Trace,Guest,Offer,Row,Deal,Chat,Option,Role} from './api'
import './style.css'

const labels:Record<string,string>={first:'Первый граф',blocked:'Нет пути',lost:'Путь потерян',same:'Путь сохранён',gained:'Новый доступ',rerouted:'Другой маршрут',access_changed:'Изменены доступные переходы',incompatible:'Пример несовместим'}
const samples=['Сотрудник · подтверждено','Администратор · подтверждено','Нет подтверждения','Сообщение в обработке','Операция не завершена']
const roles:Record<string,string>={employee:'Сотрудник',admin:'Администратор'}
const stageNames:Record<string,string>={new:'Новые',work:'В работе',wait:'Ожидание',lost:'Отказ',done:'Обработаны'}
const modeName:Record<string,string>={waiting:'Ждёт сотрудника',human:'У сотрудника',auto:'Автоматически'}
const title=(g:Graph,id:string)=>g.stages.find(s=>s.id===id)?.title||id
type Run=(job:()=>Promise<void>)=>void
type Props={code:Code,run:Run}
type Tab='process'|'guest'|'cases'
function App(){
 const [user,setUser]=useState<User|null>(null)
 const [code,setCode]=useState<Code>('hotel')
 const [tab,setTab]=useState<Tab>('process')
 const [busy,setBusy]=useState(false)
 const [error,setError]=useState('')
 const [note,setNote]=useState('')
 const [dirty,setDirty]=useState(false)
 const locked=useRef(false)
 const run:Run=async job=>{
  if(locked.current)return
  locked.current=true
  setError('');setNote('');setBusy(true)
  try{await job()}catch(e){setError(e instanceof Error?e.message:'Проверьте соединение')}
  finally{locked.current=false;setBusy(false)}
 }
 function canLeave(){return !dirty||confirm('Есть несохранённые правки. Уйти без сохранения?')}
 function go(next:Tab,other=code){
  if(next===tab&&other===code)return
  if(!canLeave())return
  setDirty(false);setError('');setNote('');setTab(next);setCode(other)
 }
 async function identify(){
  const who=await api<User>(root+'/part1/me')
  setTab(who.role==='admin'?'process':'cases');setUser(who)
 }
 useEffect(()=>{run(async()=>{await api('/api/csrf');try{await identify()}catch(e){if(!(e instanceof Error&&e.message===explain.denied))throw e}})},[])
 useEffect(()=>{
  function warn(e:BeforeUnloadEvent){if(dirty){e.preventDefault();e.returnValue=''}}
  window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)
 },[dirty])
 const tabs:[Tab,string][] = user?.role==='admin'?[['process','Бизнес-процесс'],['guest','Путь гостя'],['cases','Заявки']]:[['cases','Заявки']]
 return <><header><b className="brand">AXON</b><span>Часть 1 · Учебный стенд</span>
 {user&&<><span className="right">{roles[user.role]}</span><button disabled={busy} onClick={()=>canLeave()&&run(async()=>{await api('/api/logout',{});setDirty(false);setUser(null)})}>Выйти</button></>}</header>
 <main><div role="status">{busy?'Выполняем запрос…':note}</div>{error&&<p className="error" role="alert">{error}</p>}
 <fieldset disabled={busy}>
 {!user?<form className="login panel" onSubmit={e=>{
    e.preventDefault();const data=Object.fromEntries(new FormData(e.currentTarget))
    run(async()=>{await api('/api/login',data);await identify()})
 }}><h1>Вход в AXON</h1><p>Выберите тестовую учётную запись. Пароль этого запуска показан в окне Start.cmd.</p>
 <label>Учётная запись<select name="username"><option value="demo">Администратор</option><option value="employee">Сотрудник</option></select></label>
 <label>Пароль<input type="password" name="password" autoComplete="current-password" required/></label>
 <button className="primary">Войти</button><small>Отдельная база PostgreSQL удалится при остановке стенда. Используйте только вымышленные данные.</small></form>:
 <><nav>{tabs.map(([id,name])=><button key={id} aria-pressed={tab===id} onClick={()=>go(id)}>{name}</button>)}
 <select className="right" aria-label="Профиль" value={code} onChange={e=>go(tab,e.target.value as Code)}><option value="hotel">Гостиница</option><option value="sport">Спортклуб</option></select></nav>
 <section key={tab+code}>
 {tab==='process'?<Editor code={code} run={run} dirty={dirty} setDirty={setDirty} note={setNote} go={go}/>:tab==='guest'?<GuestForm arrival={user.arrival} code={code} run={run} go={go}/>:<Cases code={code} user={user} run={run} note={setNote}/>}
 </section></>}
 </fieldset></main></>
}

function Route({trace,g}:{trace?:Trace,g:Graph}){
 if(!trace?.enabled)return <small>Нет сравнимого графа</small>
 return <span>{trace.path?trace.path.map(k=>title(g,k)).join(' → '):'Завершение недоступно'}</span>
}

function Editor({code,run,dirty,setDirty,note,go}:Props&{dirty:boolean,setDirty:(v:boolean)=>void,note:(s:string)=>void,go:(t:Tab)=>void}){
 const [profile,set]=useState<Profile>()
 const [result,checked]=useState<Comparison>()
 const [activeStep,focus]=useState(0)
 const [stage,setStage]=useState('work')
 const url=root+'/profiles/'+code
 async function load(){const p=await api<Profile>(url);set(p);checked(undefined);setDirty(false)}
 // New screens mount during a navigation event after the previous command completes.
 useEffect(()=>{run(load)},[code])
 if(!profile)return <button onClick={()=>run(load)}>Загрузить процесс</button>
 const g=profile.config.pipeline
 function patch(i:number,props:Partial<Edge>){
  if(!profile)return
  const pipeline={...g,transitions:g.transitions.map((x,j)=>i===j?{...x,...props}:x)}
  set({...profile,config:{...profile.config,pipeline}});setDirty(true);checked(undefined);note('')
 }
 async function save(){
  if(!profile)return
  const p=await api<Profile>(url,{revision:profile.revision,action:'save',config:profile.config})
  set(p);checked(undefined);setDirty(false);note('Черновик сохранён. Действующие правила остались прежними.')
 }
 async function compare(){
  if(!profile||dirty)return
  checked(await api<Comparison>(root+'/part1/'+code+'/compare',{revision:profile.revision,active:profile.active,examples:examples(code)}))
  focus(1)
 }
 function editRule(from:string,to:string){
   setStage(from);focus(0)
   requestAnimationFrame(()=>document.getElementById(from+'-'+to)?.focus())
 }
 const ready=result&&result.results.slice(0,2).every(x=>x.after?.path)
  &&result.results.slice(2).every(x=>x.status==='blocked')&&!dirty
 const different=result&&JSON.stringify(result.previous)!==JSON.stringify(g)
 return <>
 <div className="spread"><div><h1>Правила переходов</h1><p>Действует v{profile.active} · Черновик № {profile.revision} {dirty?'· Правки не сохранены':''}</p></div>
 <button onClick={()=>{if(!dirty||confirm('Заменить свои правки сохранённым черновиком?'))run(load)}}>Загрузить с сервера</button></div>
 <div className="split"><aside>{['Настроить','Проверить','Опубликовать'].map((x,i)=><button key={i} aria-pressed={activeStep===i} disabled={i>0&&!result} onClick={()=>focus(i)}>{i+1}. {x}</button>)}
 <small>Проверяется граф, закреплённый за профилем. Изменения увидят только новые диалоги.</small></aside>
 <article className="panel">
 {activeStep===0&&<><h2>Откуда переходим</h2>
 <div className="row">{g.stages.map(x=><button key={x.id} aria-pressed={x.id===stage} onClick={()=>setStage(x.id)}>{x.title}</button>)}</div>
 <p>Выберите, кому разрешён каждый переход. Отказ и возврат требуют причины. Для завершения нужна подача гостя.</p>
 {g.transitions.map((e,i)=>e.from===stage&&<div className="line" key={i}>
 <div><strong>{title(g,e.from)} → {title(g,e.to)}</strong><small>{[e.reason_required?'Указать причину':'',e.evidence==='submitted'?'После подачи':''].filter(Boolean).join(' · ')||'Без дополнительных условий'}</small></div>
 <select id={e.from+'-'+e.to} aria-label={'Права на переход в '+title(g,e.to)} disabled={g.stages.find(s=>s.id===stage)?.kind!=='open'} value={e.roles.length===2?'both':e.roles[0]} onChange={ev=>patch(i,{roles:ev.target.value==='both'?['employee','admin']:[ev.target.value as Role]})}>
 <option value="both">Обе роли</option><option value="admin">Администратор</option><option value="employee">Сотрудник</option></select></div>)}
 <div className="row"><button className={dirty?'primary':''} disabled={!dirty} onClick={()=>run(save)}>Сохранить черновик</button>
 <button className={dirty?'':'primary'} disabled={dirty} onClick={()=>run(compare)}>Проверить маршруты</button></div></>}
 {activeStep===1&&result&&<><h2>Проверка до публикации</h2>
 <p>Сейчас v{result.active} → черновик № {result.revision}. Первые два примера должны завершаться. В остальных трёх завершение должно оставаться закрытым.</p>
 {result.results.map((item,i)=><section className="check" key={i}>
 <div className="spread"><strong>{samples[i]}</strong><b className={item.status==='incompatible'||(i<2?!item.after?.path:!!item.after?.path)?'bad':'ok'}>{labels[item.status]}</b></div>
 <small>Сейчас · <Route trace={item.before} g={result.previous}/></small>
 <small>Черновик · <Route trace={item.after} g={g}/></small>
 {item.after?.stops.map(b=><button key={b.from+b.to} className="rule" onClick={()=>editRule(b.from,b.to)}>{title(g,b.from)} → {title(g,b.to)} · {explain[b.reason]} Изменить</button>)}
 </section>)}
 <div className="row"><button onClick={()=>focus(0)}>К правилам</button><button className="primary" disabled={!ready||!different} onClick={()=>focus(2)}>К публикации</button></div>
 {!different?<p>Граф совпадает с опубликованным.</p>:!ready?<p className="bad">Проверьте обязательные примеры перед публикацией.</p>:null}</>}
 {activeStep===2&&result&&<><h2>Опубликовать v{profile.active+1}?</h2>
 {g.transitions.map(e=>{
  const old=result.previous.transitions.find(o=>o.from===e.from&&o.to===e.to)
  if(old&&JSON.stringify(old.roles)===JSON.stringify(e.roles))return null
  return <div className="check" key={e.from+e.to}><b>{title(g,e.from)} → {title(g,e.to)}</b><small>{old?.roles.map(k=>roles[k]).join(', ')} → {e.roles.map(k=>roles[k]).join(', ')}</small></div>
 })}
 <p>У старых диалогов сохранится их версия. Проверены пять примеров с фиксированными данными.</p>
 <div className="row"><button onClick={()=>focus(1)}>Назад</button><button className="primary" disabled={!ready||!different} onClick={()=>run(async()=>{
  const p=await api<Profile>(url,{action:'publish',revision:profile.revision})
  set(p);checked(undefined);focus(0);note('Опубликована v'+p.active+'. Откройте «Путь гостя» для проверки.')
 })}>Опубликовать</button></div></>}
 </article></div><button onClick={()=>go('guest')}>Открыть путь гостя</button>
 </>
}
function GuestForm({run,code,go,arrival}:Props&{go:(tab:Tab)=>void,arrival:string}){
 const [chat,setChat]=useState<Guest>()
 const [offer,setOffer]=useState<Offer>()
 const [phase,setPhase]=useState<'start'|'offered'|'submitted'|'waiting'>('start')
 const [count,setCount]=useState(2)
 const [start,from]=useState(arrival)
 const [end,to]=useState(new Date(Date.parse(arrival)+172800000).toISOString().slice(0,10))
 const [kind,setKind]=useState('class')
 const [contact,setContact]=useState('guest@example.invalid')
 const hotel=code==='hotel'
 async function send<T>(c:Guest,command:object){
   return api<T>(root+'/chats/'+c.id,{...command,case_id:c.case_id,event_id:crypto.randomUUID()},c.token)
 }
 async function submit(){
  if(phase==='start'){
    if(hotel&&start>=end)throw Error('Дата выезда должна быть позже даты заезда.')
    const c=chat||await api<Guest>(root+'/chats',{profile:code})
    setChat(c)
    const fields=hotel?{category:'Twin',adults:count,rooms:1,children_ages:'none',check_in:start,check_out:end}:
      {kind,participants:count,service:'yoga',...(kind==='class'?{session_id:'slot-1'}:{})}
    const reply=await send<{offer?:Offer,reason?:string}>(c,{action:'quote',fields})
    if(reply.reason==='package_dates')throw Error('На эти даты действует пакет. Выберите другие даты заезда и выезда.')
    if(reply.reason==='sales_closed')throw Error('Продажи пакета закрыты. Измените даты.')
    if(!reply.offer)throw Error('Предложение не найдено. Проверьте даты и число гостей. Для Twin выберите 2 взрослых.')
    setOffer(reply.offer);setPhase('offered')
  }else if(chat&&offer&&phase==='offered'){
    await send(chat,{action:'accept',offer_id:offer.id,fields:{contact:contact.trim()}})
    setPhase('submitted')
  }else if(chat&&phase==='submitted'){
    await send(chat,{action:'handoff'});setPhase('waiting')
  }
 }
 return <><h1>Путь гостя</h1><p>Оформите учебное обращение и позовите сотрудника. После ухода со страницы гостевая сессия завершится.</p>
 <div className="split"><aside>{['Расчёт','Подтверждение','Передача','Очередь'].map((x,i)=><div key={x} className={['start','offered','submitted','waiting'][i]===phase?'selected':''}>{i+1}. {x}</div>)}</aside>
 <form className="panel" onSubmit={ev=>{ev.preventDefault();run(submit)}}>
 <h2>{hotel?'Номер Twin':'Йога'} {chat?'· v'+chat.version:''}</h2>
 {phase==='start'&&<>
 {hotel?<div className="row"><label>Заезд<input type="date" required value={start} onChange={e=>from(e.target.value)}/></label><label>Выезд<input type="date" required value={end} onChange={e=>to(e.target.value)}/></label></div>:<label>Услуга<select value={kind} onChange={e=>setKind(e.target.value)}><option value="class">Занятие</option><option value="membership">Абонемент</option></select></label>}
 <label>{hotel?'Взрослых · 1 номер, без детей':'Участников'}<input type="number" min={1} max={hotel?12:8} required value={count||''} onChange={e=>setCount(+e.target.value)}/></label>
 <button className="primary">Получить расчёт</button></>}
 {phase!=='start'&&offer&&<><div className="quote">{Number(offer.total).toLocaleString('ru-RU')} {offer.currency}</div>
 {phase==='offered'?<><p>Предложение действует до {new Date(offer.expires_at).toLocaleTimeString('ru-RU')}. Подтверждение регистрирует обращение без оплаты и брони.</p>
 <label>Вымышленный контакт<input required value={contact} onChange={e=>setContact(e.target.value)}/></label>
 <div className="row"><button className="primary">Подтвердить заявку</button><button type="button" onClick={()=>setPhase('start')}>Пересчитать</button></div></>:phase==='submitted'?<><b>Подача подтверждена</b><button className="primary">Позвать сотрудника</button></>:<><b>Диалог передан в очередь</b>
 <p>Выйдите и войдите как сотрудник либо примите заявку от лица администратора.</p>
 <button type="button" className="primary" onClick={()=>go('cases')}>Открыть очередь</button></>}</>}
 </form></div></>
}

type Selected={row:Row,chat:Chat,deal:Deal}
function Cases({code,run,user,note}:Props&{user:User,note:(s:string)=>void}){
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
createRoot(document.getElementById('root')!).render(<App/>)
