import {useRef,useState} from 'react'
import type {Config,Field} from './api'
import {explain} from './api'
import {useTranslation} from './i18n/locale'
import type {Locale} from './i18n/locale'
import {FactInput} from './CheckSections'
import {matchingResult,retainExample,usedFields} from './rehearsalRules'
import type {Example,RehearsalResult} from './rehearsalRules'
import {roles,title} from './shared'

const strings={
 heading:['Проверка одного перехода','Бир өтүүнү текшерүү','Rehearse one transition'],
 intro:['Учебная заявка: выберите этап и состояние. Сервер проверит правила черновика, но не изменит ни одной заявки.',
        'Окуу арызы: этапты жана абалды тандаңыз. Сервер черновиктин эрежелерин текшерет, бирок арыздарды өзгөртпөйт.',
        'Hypothetical case: choose a stage and its state. The server checks draft rules but changes no cases.'],
 stage:['Исходный этап','Баштапкы этап','Current stage'],
 role:['Роль сотрудника','Кызматкердин ролу','Staff role'],
 reason:['Причина уже указана (условно)','Себеп көрсөтүлгөн (шарттуу)','Reason supplied (hypothetical)'],
 disputed:['Значение не подтверждено','Маани ырасталган эмес','Value disputed'],
 none:['На этом этапе нет полей, влияющих на выбранные переходы.','Бул этаптагы өтүүлөргө таасир эткен талаалар жок.','No fields affect the outgoing transitions at this stage.'],
 pending:['Сообщение в обработке','Билдирүү иштетилүүдө','Message being processed'],
 submitted:['Гость подтвердил заявку','Конок арызды ырастаган','Guest submitted request'],
 unresolved:['Операция не сверена','Операция тактала элек','Operation unresolved'],
 run:['Проверить переходы','Өтүүлөрдү текшерүү','Check transitions'],
 result:['Результат проверки','Текшерүүнүн жыйынтыгы','Rehearsal result'],
 noEdges:['Из этого этапа переходов нет. Это может быть конечным исходом.','Бул этаптан өтүү жок. Бул акыркы жыйынтык болушу мүмкүн.','There are no outgoing transitions. This may be a final outcome.'],
 available:['Переход доступен','Өтүү жеткиликтүү','Transition available'],
 blocked:['Переход закрыт','Өтүү жабык','Transition blocked'],
 requires_reason:['Доступен после указания причины','Себеп көрсөтүлгөндөн кийин жеткиликтүү','Available once a reason is supplied'],
 missing:['Не подтверждены поля','Ырасталбаган талаалар','Missing or disputed fields'],
 review:['Посмотреть правило','Эрежени көрүү','Review rule'],
 condition:['Условие','Шарт','Condition'],
 valueYes:['Да','Ооба','Yes'],valueNo:['Нет','Жок','No'],
 stale:['Ответ больше не соответствует вашему примеру. Проверьте снова.','Жооп мисалыңызга туура келбейт. Кайра текшериңиз.','The result no longer reflects this example. Check again.'],
 note:['Результат относится только к выбранному состоянию и ревизии; это не разрешение изменить реальную заявку.',
       'Жыйынтык тандалган абалга жана ревизияга гана тиешелүү; чыныгы арызды өзгөртүүгө уруксат эмес.',
       'This result applies only to the chosen state and revision; it is not permission to change a real case.'],
 staleReview:['Набор сценариев изменился. Проверьте новый набор перед публикацией. Правки черновика сохранены на странице.',
              'Сценарийлер топтому өзгөрдү. Жарыялоодон мурда жаңы топтомду текшериңиз. Черновиктин түзөтүүлөрү бетте сакталган.',
              'The scenario set changed. Review the new set before publishing. Your draft edits remain on this page.'],
 refresh:['Загрузить актуальные сценарии и проверить','Учурдагы сценарийлерди жүктөп текшерүү','Load current scenarios and recheck'],
 discardScenarios:['Заменить несохранённые правки сценариев актуальным набором?','Сакталбаган сценарий түзөтүүлөрүн учурдагы топтомго алмаштырасызбы?','Replace unsaved scenario edits with the current set?'],
 draftStatus:['Черновик не меняет действующие правила. Версия воронки и поля закрепляются за заявкой; условия продажи проверяются заново при расчёте и подтверждении.',
              'Черновик учурдагы эрежелерди өзгөртпөйт. Воронканын версиясы жана талаалар арызга бекитилет; сатуу шарттары эсептөөдө жана ырастоодо кайра текшерилет.',
              'A draft does not change live rules. The process version and fields are pinned to a case; commercial terms are checked again for estimates and confirmation.']
} satisfies Record<string,readonly [string,string,string]>
export type ProcessCopy=keyof typeof strings
export const processText=(locale:Locale,key:ProcessCopy)=>strings[key][locale==='ru'?0:locale==='ky'?1:2]

export function ProcessRehearsal({config,fields,active,revision,run,ask,onRule}:{
 config:Config;fields:Field[];active:number;revision:number;run:(job:()=>Promise<void>)=>void;
 ask:(example:Example)=>Promise<RehearsalResult|null>;onRule:(from:string,to:string,reason:string)=>void
}) {
 const {locale}=useTranslation(),t=(key:ProcessCopy)=>processText(locale,key)
 const graph=config.pipeline
 const [raw,setRaw]=useState<Example>(()=>({stage:graph.initial,role:'employee',facts:{},submitted:false,pending:false,unresolved:false,disputed:[],reason_supplied:false}))
 const current=retainExample(raw,graph,fields.map(f=>f.id))
 const relevant=new Set(usedFields(graph,current.stage)),inputs=fields.filter(f=>relevant.has(f.id)&&config.profile.fields.some(d=>d.id===f.id))
 const [snapshot,setSnapshot]=useState<{stamp:string,result:RehearsalResult}|null>(null)
 const [error,setError]=useState(false)
 const ticket=useRef(0),stamp=JSON.stringify({config,revision,active,current})
 const shown=snapshot?.stamp===stamp?snapshot.result:null
 function change(patch:Partial<Example>){ticket.current++;setRaw(retainExample({...current,...patch},graph,fields.map(f=>f.id)));setError(false)}
 function fact(id:string,v:string|number|boolean|undefined){const values={...current.facts};if(v===undefined)delete values[id];else values[id]=v;change({facts:values})}
 async function simulate(){
    const turn=++ticket.current
    setSnapshot(null);setError(false)
    const result=await ask(current)
    if(ticket.current!==turn||!result)return
    if(!matchingResult(result,current,graph,revision,active)){setError(true);return}
    setSnapshot({stamp,result})
 }
 return <details className="group" aria-label={t('heading')}><summary>{t('heading')}</summary>
  <p>{t('intro')}</p>
  <form onSubmit={e=>{e.preventDefault();run(simulate)}}>
   <div className="row">
    <label>{t('stage')}<select aria-label={t('stage')} value={current.stage} onChange={e=>change({stage:e.target.value})}>{graph.stages.map(s=><option key={s.id} value={s.id}>{s.title}</option>)}</select></label>
    <label>{t('role')}<select aria-label={t('role')} value={current.role} onChange={e=>change({role:e.target.value==='admin'?'admin':'employee'})}><option value="employee">{roles.employee}</option><option value="admin">{roles.admin}</option></select></label>
   </div>
   <div className="row">{(['submitted','pending','unresolved','reason_supplied'] as const).map(key=>
     <label className="inline" key={key}><input type="checkbox" checked={current[key]} onChange={e=>change({[key]:e.target.checked})}/>
       {t(key==='reason_supplied'?'reason':key)}</label>)}</div>
   {inputs.length===0?<small>{t('none')}</small>:<div className="row">{inputs.map(f=><div key={f.id}>
    <FactInput f={f} value={current.facts[f.id]} onChange={v=>fact(f.id,v)}/>
    <label className="inline"><input type="checkbox" checked={current.disputed.includes(f.id)} onChange={e=>change({disputed:e.target.checked?[...current.disputed,f.id]:current.disputed.filter(id=>id!==f.id)})}/>{t('disputed')} · {f.title}</label>
   </div>)}</div>}
   <button type="submit" className="primary">{t('run')}</button>
  </form>
  {error&&<p role="alert">{t('stale')}</p>}
  {shown&&<section aria-label={t('result')}><h3>{t('result')}</h3><small>v{shown.active} · #{shown.revision}</small>
    {shown.transitions.length===0&&<p>{t('noEdges')}</p>}
    {shown.transitions.map(row=><article key={row.to} className="check">
      <div className="spread"><strong>{title(graph,row.from)} → {title(graph,row.to)}</strong><b className={row.status==='available'?'ok':'bad'}>{t(row.status)}</b></div>
      {row.blocked_by&&<small>{explain[row.blocked_by]??row.blocked_by}</small>}
      {row.missing_fields.length>0&&<small>{t('missing')}: {row.missing_fields.map(id=>fields.find(f=>f.id===id)?.title??id).join(', ')}</small>}
      {row.when&&<small>{t('condition')}: {fields.find(f=>f.id===row.when!.field)?.title??row.when.field} = {typeof row.when.equals==='boolean'?t(row.when.equals?'valueYes':'valueNo'):row.when.equals}</small>}
      <button className="rule" type="button" onClick={()=>onRule(row.from,row.to,row.blocked_by??'')}>{t('review')}</button>
    </article>)}
    <p role="note">{t('note')}</p>
  </section>}
 </details>
}

