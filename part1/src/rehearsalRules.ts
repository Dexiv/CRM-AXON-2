import type {Graph,Role} from './api'

export type Example={stage:string;role:Role;facts:Record<string,string|number|boolean>;submitted:boolean;pending:boolean;unresolved:boolean;disputed:string[];reason_supplied:boolean}
export type RehearsalEdge={from:string;to:string;title:string;kind:'open'|'completed'|'lost';status:'available'|'requires_reason'|'blocked';blocked_by:string|null;roles:Role[];evidence:'none'|'submitted';reason_required:boolean;missing_fields:string[];when:{field:string;equals:string|boolean}|null}
export type RehearsalResult={simulation:true;stage:string;role:Role;active:number;revision:number;transitions:RehearsalEdge[]}

/** Only public fields relevant to this stage may enter a fictional snapshot. */
export function usedFields(graph:Graph,stage:string):string[]{
 return [...new Set(graph.transitions.filter(e=>e.from===stage).flatMap(e=>[...e.fields,...(e.when?[e.when.field]:[])]))]
}
export function retainExample(example:Example,graph:Graph,publicIds:string[]):Example{
 const stage=graph.stages.some(s=>s.id===example.stage)?example.stage:graph.initial
 const allowed=new Set(usedFields(graph,stage).filter(id=>publicIds.includes(id)))
 return {...example,stage,facts:Object.fromEntries(Object.entries(example.facts).filter(([id])=>allowed.has(id))),
         disputed:example.disputed.filter(id=>allowed.has(id))}
}
/** Never show a stale or malformed response as the outcome of the current hypothetical input. */
export function matchingResult(r:RehearsalResult,e:Example,g:Graph,revision:number,active:number):boolean{
 if(!r||r.simulation!==true||r.stage!==e.stage||r.role!==e.role||r.revision!==revision||r.active!==active||!Array.isArray(r.transitions))return false
 const expected=g.transitions.filter(x=>x.from===e.stage)
 const ids=new Set<string>()
 return r.transitions.length===expected.length&&r.transitions.every(row=>{
   const edge=expected.find(x=>x.to===row?.to)
   if(!edge||ids.has(row.to)||row.from!==e.stage||!['available','requires_reason','blocked'].includes(row.status)||!Array.isArray(row.missing_fields))return false
   ids.add(row.to)
   return true
 })
}

