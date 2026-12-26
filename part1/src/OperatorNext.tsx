import type {Chat,Deal} from './api'
import {explain} from './api'
import {dueLabel} from './serviceRecords'
import {workLabel,w} from './operations/workbench'
import type {Work} from './operations/workbench'
import './operations/workbench.css'

function jump(target:string){
 const el=document.getElementById(target)
 if(!el)return
 if(el instanceof HTMLDetailsElement)el.open=true
 el.scrollIntoView({block:'start',behavior:'auto'})
 el.focus({preventScroll:true})
}

/** The queue's single projected obligation, plus the exact case's server-proved transitions.
 * Links never execute a transition or send to a guest. */
export function OperatorNext({work,chat,deal,due,overdue,openDialogue,claim}:{work?:Work,chat:Chat,deal:Deal,due?:string|null,overdue?:boolean|null,
 openDialogue?:()=>void,claim?:()=>void}){
 const ids={owner:'case-owner',booking:'case-booking',history:'case-log-actions',aftercare:'case-aftercare',transitions:'case-transitions'} as const
 const target=work?.target, anchor=target&&target in ids?ids[target as keyof typeof ids]:null
 const hasAnchor=anchor&&(target!=='transitions'||deal.enabled)
 const title=workLabel(work)
 const proof=deal.enabled&&deal.submission_verified
 return <section className="operator-next" aria-label={w('next')}>
 <div><span className="operator-kicker">{w('next')}</span><strong>{title||w('review_stage')}</strong>
 <small>{w('readOnly')}</small></div>
 {due&&<small className={overdue?'overdue':undefined}>{dueLabel(due,!!overdue)}</small>}
 <small>{w(proof?'proof':chat.submission?'notProof':'noConsent')}</small>
 {chat.closed_at&&<small>{w('closedHint')}</small>}
 <div className="operator-next-links">
 {target==='claim'&&claim&&<button type="button" className="primary" onClick={claim}>{w('sales')}</button>}
 {hasAnchor&&<button type="button" className="primary" onClick={()=>jump(anchor)}>{w('openSection')}</button>}
 {target==='dialogue'&&openDialogue&&<button type="button" className="primary" onClick={openDialogue}>{w('openDialogue')}</button>}
 {openDialogue&&target!=='dialogue'&&<button type="button" onClick={openDialogue}>{w('openDialogue')}</button>}
 </div>
 <div className="operator-routes">
 {deal.enabled?<><b>{w('reviewTransitions')} · {deal.available.length}</b>
 {deal.available.length>0?<div>{deal.available.map(o=><button type="button" key={o.to} onClick={()=>jump('case-transition-'+o.to)}>{w('jumpTransition')}: {o.title}</button>)}</div>:<small>{w('noTransitions')}</small>}
 {deal.unavailable.length>0&&<details><summary>{w('blockers')} · {deal.unavailable.length}</summary>{deal.unavailable.map(o=><p key={o.to}><b>{o.title}</b> · {explain[o.blocked_by!]??o.blocked_by}</p>)}</details>}</>:<small>{w('noPipeline')}</small>}
 </div></section>
}
