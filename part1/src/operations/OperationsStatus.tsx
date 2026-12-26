import {useEffect,useRef,useState} from 'react'
import {api,root} from '../api'
import {formatLocale,useLocale} from '../i18n/locale'
import './operationsStatus.css'

type Labels=readonly [string,string,string]
const text:Record<string,Labels>={
 title:['Операционная диагностика','Операциялык диагностика','Operations diagnostics'],
 hint:['Проверка по запросу. Только состояния реестра и журнал, без внешних запросов и текста гостей.','Сурам боюнча текшерүү. Реестр жана журнал гана, тышкы сурамдарсыз жана коноктордун тексти жок.','On-demand check of state and audit evidence only; no external calls or guest messages.'],
 check:['Проверить состояние','Абалды текшерүү','Check status'],
 loading:['Проверяем…','Текшерилүүдө…','Checking…'],
 failed:['Не удалось проверить. Данные неизвестны, не нулевые.','Текшерүү мүмкүн болбоду. Маалымат нөл эмес, белгисиз.','Could not check. Data is unknown, not zero.'],
 degraded:['Требуется техническая проверка','Техникалык текшерүү керек','Technical attention needed'],
 attention:['Есть задачи для проверки','Текшериле турган иштер бар','Attention needed'],
 unobserved:['Часть компонентов не наблюдается','Айрым компоненттер байкалбайт','Some components unobserved'],
 observed:['Срез получен (не сетевой тест)','Маалымат алынды (тармак тести эмес)','Snapshot read (not a network test)'],
 unavailable:['Не удалось получить срез','Маалымат алынган жок','Snapshot unavailable'],
 offline:['Намеренно офлайн','Атайын офлайн','Intentionally offline'],
 not_configured:['Не настроен','Конфигурацияланган эмес','Not configured'],
 configured_unobserved:['Настроен, результата ещё нет','Конфигурацияланган, жыйынтык жок','Configured, no observed result'],
 stale_evidence:['Наблюдение устарело','Байкоо эскирди','Observation stale'],
 observed_failure:['Последнее наблюдение: ошибка','Акыркы байкоо: ката','Last observation: failure'],
 observed_outcome:['Последнее наблюдение: успешное чтение','Акыркы байкоо: ийгиликтүү окуу','Last observation: successful reading'],
 observed_other:['Есть наблюдение, результат неясен','Байкоо бар, жыйынтык белгисиз','Observed outcome unclear'],
 provider:['Модель / свидетельство','Модель / далил','Model / evidence'],
 worker:['Каналы / процессы','Каналдар / процесстер','Channels / processes'],
 separate:['Внешние воркеры из этого процесса не наблюдаются.','Тышкы воркерлер бул процесстен байкалбайт.','External workers cannot be observed from this process.'],
 local:['Локальные наблюдения процессов стенда.','Стенд процесстеринин жергиликтүү байкоосу.','Process-local stand observations.'],
 not_started:['Не запущен в стенде','Стендде иштетилген эмес','Not started in stand'],
 disabled:['Отключено','Өчүрүлгөн','Disabled'],
 stopped:['Остановлен','Токтотулган','Stopped'],
 starting:['Запускается','Ишке кирүүдө','Starting'],
 stale:['Нет свежего наблюдения','Жаңы байкоо жок','No fresh observation'],
 pending_model_turns:['Незавершённые чтения модели','Аяктабаган модель окуулары','Pending model turns'],
 input_queued:['Входящие в очереди','Кезектеги кирүүлөр','Queued inbound'],
 input_processing:['Входящие в обработке','Иштелип жаткан кирүүлөр','Processing inbound'],
 input_review:['На разбор сотруднику','Кызматкер карай турган','Needs staff review'],
 delivery_queued:['Ответы в очереди','Кезектеги жооптор','Queued deliveries'],
 delivery_sending:['Ответы отправляются','Жооптор жөнөтүлүүдө','Sending deliveries'],
 delivery_unknown:['Доставка не подтверждена','Жеткирүү тастыкталган эмес','Uncertain deliveries'],
 reservation_pending:['Операции брони без результата','Жыйынтыксыз брондоо операциялары','Pending reservation operations'],
 reservation_unknown:['Бронь не подтверждена','Брондоо тастыкталган эмес','Uncertain reservations'],
 event_outbox_queued:['События CRM в очереди (не доставка)','CRM окуялары кезекте (жеткирүү эмес)','CRM outbox events (not delivery)'],
 waiting_conversations:['Диалоги ждут сотрудника','Диалогдор кызматкерди күтөт','Conversations awaiting staff'],
 queue:['Очереди и состояния','Кезектер жана абалдар','Queues and states'],
 entry:['Состояние','Абалы','State'],
 count:['Количество','Саны','Count'],
 evidenceAge:['Возраст наблюдения, с','Байкоонун жашы, с','Observation age, s'],
 workerObserved:['Есть свежая активность','Жаңы активдүүлүк бар','Recent activity observed'],
 age:['Возраст старейшей записи, с','Эски жазуунун жашы, с','Oldest record age, s'],
 expired:['За границей контрольного срока','Көзөмөл мөөнөтүнөн өткөн','Past control threshold'],
 evidence:['Выборка журнала и границы','Журнал тандоосу жана чектери','Audit sample and limits'],
 limit:['Ограниченная выборка; ≥ означает минимум. Возраст записи — не время ответа сотрудника.','Чектелген тандоо; ≥ минимумду билдирет. Жазуунун жашы кызматкердин жооп убактысы эмес.','Bounded sample; ≥ means at least. Record age is not staff response time.'],
 modelCalls:['Зарегистрированных вызовов модели','Катталган модель сурамдары','Recorded model calls'],
 timed:['Чтений с измеренным временем','Убакыты өлчөнгөн окуулар','Timed readings'],
 sample:['Событий журнала','Журнал окуялары','Audit events'],
 warning:['Рекомендации оператору','Операторго сунуштар','Operator checks'],
 recover_pending:['Проверить восстановление незавершённых чтений.','Аяктабаган окууларды калыбына келтирүүнү текшериңиз.','Check pending-turn recovery.'],
 inspect_intake_worker:['Проверить обработчик входящих.','Кирүүлөрдү иштетүүчүнү текшериңиз.','Check the inbound worker.'],
 reconcile_delivery:['Сверить доставку с подтверждением поставщика; не повторять неизвестную отправку.','Провайдердин ырастоосу менен жеткирүүнү тактаңыз; белгисиз жөнөтүүнү кайталабаңыз.','Reconcile delivery with provider evidence; do not retry an uncertain send.'],
 reconcile_reservation:['Сверить операцию брони с поставщиком; не подтверждать наугад.','Брондоо операциясын жеткирүүчү менен тактаңыз; болжоп тастыктабаңыз.','Reconcile reservation with the supplier; do not guess confirmation.'],
 inspect_worker:['Проверить процессы каналов.','Канал процесстерин текшериңиз.','Check channel workers.'],
 inspect_provider:['Проверить статус/квоту модели; оставить безопасную эскалацию.','Модель абалын/квотасын текшерип, коопсуз кызматкерге өткөрүүнү сактаңыз.','Check model status/quota; preserve safe escalation.'],
 configure_provider:['Проверить серверную конфигурацию модели.','Модель сервер конфигурациясын текшериңиз.','Check server-side model configuration.'],
 review_inputs:['Разобрать входящие в разделе «Каналы».','«Каналдар» бөлүмүндө кирүүлөрдү караңыз.','Review inbound items in Channels.'],
 assign_dialogues:['Назначить сотрудников через очередь.','Кезек аркылуу кызматкерлерди дайындаңыз.','Assign staff from the queue.'],
 inspect_queue:['Проверить старые записи очередей.','Кезектин эски жазууларын текшериңиз.','Inspect old queue entries.'],
 review_diagnostics:['Проверить неполные записи журнала.','Журналдын толук эмес жазууларын текшериңиз.','Review incomplete audit evidence.'],
 bounded_snapshot:['Предел выборки достигнут.','Тандоонун чеги жетти.','Sample cap reached.'],
 retry_diagnostics:['Повторить проверку позже; при постоянном отказе проверить БД.','Кийин кайра текшериңиз; туруктуу ката болсо БДны текшериңиз.','Retry later; inspect DB if failure persists.'],
}
const queueKeys=['pending_model_turns','input_queued','input_processing','input_review','delivery_queued','delivery_sending','delivery_unknown','reservation_pending','reservation_unknown','waiting_conversations','event_outbox_queued']
const workerKeys=['observed','degraded','stale','stopped','starting','not_started','unobserved','disabled']
type Queue={count:number,at_least:boolean,oldest_age_s:number|null,stale:number|null}
type Snapshot={version:1,status:string,checked_at:string,queues:Record<string,Queue>|null,
 provider:{state:string,evidence_age_s:number|null}|null,workers:{scope:string,states:Record<string,number>,at_least:boolean}|null,
 model_evidence:{sample:{events:number,truncated:boolean},remote:{calls:number,timed_turns:number,p50_turn_ms:number|null,p95_turn_ms:number|null}}|null,actions:string[]}
const count=(v:unknown):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=0
const measure=(v:unknown):v is number|null=>v===null||typeof v==='number'&&Number.isFinite(v)&&v>=0
function safeSnapshot(v:unknown):v is Snapshot{
 if(!v||typeof v!=='object')return false
 const s=v as Snapshot
 if(s.version!==1||!['degraded','attention','unobserved','observed','unavailable'].includes(s.status)
   ||!Array.isArray(s.actions)||!s.actions.every(a=>typeof a==='string'&&Object.hasOwn(text,a)))return false
 if(s.status==='unavailable')return s.queues===null&&s.workers===null&&s.provider===null
 if(!s.queues||!s.provider||!s.workers||!s.model_evidence||!['offline','not_configured','configured_unobserved','stale_evidence','observed_failure','observed_outcome','observed_other'].includes(s.provider.state)
   ||!measure(s.provider.evidence_age_s)||!['stand_process','external_workers_unobserved'].includes(s.workers.scope)||typeof s.workers.at_least!=='boolean')return false
 return queueKeys.every(k=>{const q=s.queues?.[k];return !!q&&count(q.count)&&typeof q.at_least==='boolean'&&measure(q.oldest_age_s)&&measure(q.stale)})
   &&workerKeys.every(k=>count(s.workers?.states[k]))&&count(s.model_evidence.sample.events)&&typeof s.model_evidence.sample.truncated==='boolean'
   &&count(s.model_evidence.remote.calls)&&count(s.model_evidence.remote.timed_turns)
   &&measure(s.model_evidence.remote.p50_turn_ms)&&measure(s.model_evidence.remote.p95_turn_ms)
}
export function OperationsStatus(){
 const locale=useLocale(),tr=(k:string)=>text[k]?.[locale==='ru'?0:locale==='ky'?1:2]??'—'
 const [data,setData]=useState<Snapshot|null>(null),[phase,setPhase]=useState<'idle'|'loading'|'ready'|'failed'>('idle')
 const generation=useRef(0),scope=root
 useEffect(()=>()=>{generation.current++},[scope])
 async function read(){
   const ticket=++generation.current
   setData(null);setPhase('loading')
   try{const next=await api<unknown>(scope+'/part1/operations');if(!safeSnapshot(next))throw Error('invalid snapshot')
       if(ticket===generation.current){setData(next);setPhase('ready')}}
   catch{if(ticket===generation.current)setPhase('failed')}
 }
 const num=(n:number|null|undefined)=>n==null?'—':n.toLocaleString(formatLocale(locale),{maximumFractionDigits:1})
 return <details className="panel ops-diagnostic" aria-label={tr('title')}><summary>{tr('title')}</summary>
  <p>{tr('hint')}</p><button type="button" onClick={()=>void read()} disabled={phase==='loading'}>{tr('check')}</button>
  <p role="status" aria-live="polite" className="ops-diag-status">{phase==='loading'?tr('loading'):phase==='failed'?tr('failed'):data?tr(data.status):''}</p>
  {data?.provider&&data.workers&&data.queues&&data.model_evidence&&<>
    <div className="ops-diag-cards"><div><small>{tr('provider')}</small><strong>{tr(data.provider.state)}</strong><span>{tr('evidenceAge')}: {num(data.provider.evidence_age_s)}</span></div>
      <div><small>{tr('worker')}</small><strong>{tr(data.workers.scope==='stand_process'?'local':'separate')}</strong>
      <span>{workerKeys.filter(k=>(data.workers?.states[k]??0)>0).map(k=>tr(k==='observed'?'workerObserved':k)+': '+(data.workers?.at_least?'≥ ':'')+num(data.workers?.states[k])).join(' · ')||'—'}</span></div></div>
    <div className="ops-diag-scroll" tabIndex={0} aria-label={tr('queue')}><table><caption>{tr('queue')}</caption><thead><tr><th>{tr('entry')}</th><th>{tr('count')}</th><th>{tr('age')}</th><th>{tr('expired')}</th></tr></thead><tbody>
      {queueKeys.map(k=>{const q=data.queues![k];return <tr key={k}><th scope="row">{tr(k)}</th><td>{q.at_least?'≥ ':''}{num(q.count)}</td><td>{num(q.oldest_age_s)}</td><td>{q.at_least&&q.stale!==null?'≥ ':''}{num(q.stale)}</td></tr>})}</tbody></table></div>
    <p>{tr('limit')}</p>
    <p><strong>{tr('evidence')}:</strong> {tr('sample')}: {data.model_evidence.sample.truncated?'≥ ':''}{num(data.model_evidence.sample.events)} · {tr('modelCalls')}: {num(data.model_evidence.remote.calls)} · {tr('timed')}: {num(data.model_evidence.remote.timed_turns)} · p50/p95 ms: {num(data.model_evidence.remote.p50_turn_ms)} / {num(data.model_evidence.remote.p95_turn_ms)}</p>
  </>}
  {!!data?.actions.length&&<section aria-label={tr('warning')}><strong>{tr('warning')}</strong><ul>{data.actions.map(key=><li key={key}>{tr(key)}</li>)}</ul></section>}
 </details>
}
