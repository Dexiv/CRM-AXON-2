import {useState, useRef, useEffect} from 'react'
import {api,root,explain} from './api'
import type {Code,User} from './api'
import {roles} from './shared'
import type {Run,Tab} from './shared'
import {Editor} from './Editor'
import {GuestForm} from './GuestForm'
import {Cases} from './Cases'

export function App(){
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

