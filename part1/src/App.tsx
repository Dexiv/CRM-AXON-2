import {useState, useRef, useEffect} from 'react'
import {api,root,explain,setOrganization,abortPending} from './api'
import type {Code,Membership,User} from './api'
import {roles} from './shared'
import type {Run,Tab} from './shared'
import {Editor} from './Editor'
import {GuestForm} from './GuestForm'
import {GuestIntake} from './GuestIntake'
import {Cases} from './Cases'
import {Channels} from './Channels'
import {Summary} from './Summary'

export function App(){
 const [user,setUser]=useState<User|null>(null)
 const [orgs,setOrgs]=useState<Membership[]>([])
 const [org,setOrg]=useState('')
 const [code,setCode]=useState<Code>('hotel')
 const [tab,setTab]=useState<Tab>('process')
 const [busy,setBusy]=useState(false)
 const [error,setError]=useState('')
 const [note,setNote]=useState('')
 const [dirty,setDirty]=useState(false)
 const locked=useRef(false)
 const loading=useRef(0)
 function report(e:unknown){if(!(e instanceof Error&&e.name==='AbortError'))setError(e instanceof Error?e.message:'Проверьте соединение')}
 /** User commands: one at a time, so a double click cannot send a command twice. */
 const run:Run=async job=>{
  if(locked.current)return
  locked.current=true
  setError('');setNote('');setBusy(true)
  try{await job()}catch(e){report(e)}
  finally{locked.current=false;setBusy(loading.current>0)}
 }
 /** Screen loads on mount: never dropped by a command in flight, so a quick switch cannot leave a screen empty. */
 const fetchScreen:Run=async job=>{
  loading.current++;setBusy(true)
  try{await job()}catch(e){report(e)}
  finally{loading.current--;setBusy(locked.current||loading.current>0)}
 }
 function canLeave(){return !dirty||confirm('Есть несохранённые правки. Уйти без сохранения?')}
 function go(next:Tab,other=code){
  if(next===tab&&other===code)return
  if(!canLeave())return
  setDirty(false);setError('');setNote('');setTab(next);setCode(other)
 }
 async function enter(slug:string){
  setOrganization(slug);setOrg(slug)
  const who=await api<User>(root+'/part1/me')
  setTab(who.role==='admin'?'process':'cases');setCode(who.profiles[0]?.code??'hotel');setUser(who)
 }
 async function identify(){
  const list=(await api<{memberships:Membership[]}>('/api/part1/memberships')).memberships
  if(!list.length)throw Error('У этой учётной записи нет доступных организаций.')
  setOrgs(list)
  await enter(list.find(m=>'/api/'+m.slug===root)?.slug??list[0].slug)
 }
 function switchOrganization(slug:string){
  if(slug===org||!canLeave())return
  // A late answer from the previous organization must not land on the new screens.
  abortPending();setDirty(false);setError('');setNote('');setUser(null)
  run(()=>enter(slug))
 }
 useEffect(()=>{run(async()=>{await api('/api/csrf');try{await identify()}catch(e){if(!(e instanceof Error&&e.message===explain.denied))throw e}})},[])
 useEffect(()=>{
  function warn(e:BeforeUnloadEvent){if(dirty){e.preventDefault();e.returnValue=''}}
  window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)
 },[dirty])
 const general=user?.profiles.find(p=>p.code===code&&p.schema===2)
 const tabs:[Tab,string][] = user?.experiment?[['process','Бизнес-процесс']]:user?.role==='admin'?[['process','Бизнес-процесс'],['guest','Путь гостя'],['cases','Заявки'],['summary','Сводка'],['channels','Каналы']]:[['cases','Заявки'],['summary','Сводка']]
 return <><header><b className="brand">AXON</b><span>Часть 1 · Учебный стенд</span>
 {user&&<>{orgs.length>1?<select className="right" aria-label="Организация" disabled={busy} value={org} onChange={e=>switchOrganization(e.target.value)}>
  {orgs.map(m=><option key={m.slug} value={m.slug}>{m.name} · {roles[m.role]}</option>)}</select>:<span className="right">{user.organization}</span>}
 <span>{roles[user.role]}</span><button disabled={busy} onClick={()=>canLeave()&&run(async()=>{await api('/api/logout',{});abortPending();setOrganization('');setOrgs([]);setOrg('');setDirty(false);setUser(null)})}>Выйти</button></>}</header>
 <main><div role="status">{busy?'Выполняем запрос…':note}</div>{error&&<p className="error" role="alert">{error}</p>}
 <fieldset disabled={busy}>
 {!user?<form className="login panel" onSubmit={e=>{
    e.preventDefault();const form=new FormData(e.currentTarget)
    const data={username:String(form.get('username')??'').trim(),password:String(form.get('password')??'')}
    run(async()=>{await api('/api/login',data);await identify()})
 }}><h1>Вход в AXON</h1><p>Введите имя своей учётной записи и пароль. Пароль этого запуска показан в окне Start.cmd.</p>
 <label>Учётная запись<input name="username" list="stand-accounts" autoComplete="username" required maxLength={150} spellCheck={false} aria-describedby="accounts-hint"/></label>
 <datalist id="stand-accounts">
  <option value="demo">администратор Nomad Lab, сотрудник Steppe Hostel</option>
  <option value="employee">сотрудник Nomad Lab</option><option value="employee_b">сотрудник Nomad Lab</option>
  <option value="admin2">администратор Steppe Hostel</option>
  <option value="staff2a">сотрудник Steppe Hostel</option><option value="staff2b">сотрудник Steppe Hostel</option></datalist>
 <small id="accounts-hint">Учётные записи стенда: demo, employee, employee_b, admin2, staff2a, staff2b. Чтобы сменить роль, выйдите и войдите под другой учётной записью.</small>
 <label>Пароль<input type="password" name="password" autoComplete="current-password" required/></label>
 <button className="primary">Войти</button><small>Отдельная база PostgreSQL удалится при остановке стенда. Используйте только вымышленные данные.</small></form>:
 <><nav>{tabs.map(([id,name])=><button key={id} aria-pressed={tab===id} onClick={()=>go(id)}>{name}</button>)}
 <select className="right" aria-label="Профиль" value={code} onChange={e=>go(tab,e.target.value)}>
  {user.profiles.map(p=><option key={p.code} value={p.code}>{p.title}</option>)}</select></nav>
 <section key={org+tab+code}>
 {general&&tab==='process'?<p className="panel">Профиль «{general.title}» универсальной схемы v2 создан и опубликован конструктором AXON. Редактор воронки части 1 работает с профилями гостиницы и спортклуба; для этого профиля откройте «Путь гостя» и «Заявки».</p>
 :general&&tab==='guest'?<GuestIntake code={code} title={general.title} run={run} go={go}/>
 :tab==='process'?<Editor code={code} run={run} fetch={fetchScreen} dirty={dirty} setDirty={setDirty} note={setNote} go={go} locked={user.experiment?.interface}/>:tab==='guest'?<GuestForm arrival={user.arrival} code={code} run={run} fetch={fetchScreen} go={go}/>:tab==='summary'?<Summary code={code} role={user.role} run={run} fetch={fetchScreen} note={setNote}/>:tab==='channels'?<Channels code={code} run={run} fetch={fetchScreen} note={setNote}/>:<Cases code={code} user={user} run={run} fetch={fetchScreen} note={setNote}/>}
 </section></>}
 </fieldset></main></>
}

