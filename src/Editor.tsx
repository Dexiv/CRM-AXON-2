import {useState, useEffect} from 'react'
import {api,root,examples,explain} from './api'
import type {Profile,Graph,Edge,Comparison,Trace,Role} from './api'
import {labels,samples,roles,title} from './shared'
import type {Props,Tab} from './shared'

function Route({trace,g}:{trace?:Trace,g:Graph}){
 if(!trace?.enabled)return <small>Нет сравнимого графа</small>
 return <span>{trace.path?trace.path.map(k=>title(g,k)).join(' → '):'Завершение недоступно'}</span>
}

export function Editor({code,run,dirty,setDirty,note,go}:Props&{dirty:boolean,setDirty:(v:boolean)=>void,note:(s:string)=>void,go:(t:Tab)=>void}){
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
