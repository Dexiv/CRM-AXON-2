'use strict'
// Deterministic simulator. Production checks must run server-side.
const Axon = (() => {
  const rows = ['T1','D1','T2','D2']
  const dates = ['10.01.2027','11.01.2027','12.01.2027']
  const values = ['свободен','занят','неизвестно']
  const grid = {T1:[0,0,1], D1:[0,1,0], T2:[1,0,0], D2:[0,0,1]}
  const targets = {Twin:[['T1'],['T2']],Family:[['T1','D1'],['T2','D2']]}
  function serialize(source) {
    return [['Номер',...dates],...rows.map(id=>[id,...source[id].map(x=>values[x])])]
      .map(a=>a.join('\t')).join('\n')
  }
  function parse(text) {
    const [header,...lines] = text.replace(/\r/g,'').replace(/\n+$/,'').split('\n')
    if(header!=='Номер\t'+dates.join('\t') || lines.length!==4)
      throw Error('Вставьте B5:E9 вместе с датами 10–12 января 2027 года.')
    const result={}
    for(const line of lines) {
      const [id,...cells]=line.split('\t').map(x=>x.trim())
      if(!rows.includes(id)||result[id]||cells.length!==3)
        throw Error('Нужны четыре разные строки T1, D1, T2 и D2 по три ночи.')
      result[id]=cells.map((x,i)=>{
        const v=values.indexOf(x.toLowerCase())
        if(v<0) throw Error(id+' за '+dates[i]+'. Выберите «свободен», «занят» или «неизвестно».')
        return v
      })
    }
    return result
  }
  function defaults(type) {
    return type==='hotel'
      ? {type,grid,rates:[4000,4500,4900],family:7800,route:'Отдел продаж',version:1}
      : {type,rates:[800,900],slots:[2,0],route:'Администратор',version:1}
  }
  function request(type,index=0) {
    return type==='hotel'
      ? {item:index===1?'Family':'Twin',from:10,to:12,people:index===1?4:2}
      : {item:'Йога',slot:index===1?1:0,people:1}
  }
  const unknown=reason=>({status:'unknown',reason})
  const valid=n=>Number.isSafeInteger(n)&&n>0&&n<=1000000
  function hotel(p,q) {
    if(!Object.hasOwn(targets,q.item)||!Number.isInteger(q.from)||!Number.isInteger(q.to)
      || q.from<10||q.to>13||q.from>=q.to) return unknown('Нет данных на весь срок')
    if(!valid(q.people)||q.people>(q.item==='Twin'?2:4))return unknown('Нужно уточнить размещение')
    const nights=Array.from({length:q.to-q.from},(_,i)=>q.from+i)
    let uncertain=false
    for(const rooms of targets[q.item]) {
      const cells=rooms.flatMap(id=>nights.map(d=>p.grid[id]?.[d-10]))
      if(cells.includes(1))continue
      if(cells.some(x=>x!==0)){uncertain=true;continue}
      const costs=nights.map(d=>q.item==='Twin'?p.rates[d-10]:p.family)
      if(!costs.every(valid))return unknown('Тариф не заполнен')
      return {status:'offer',resource:rooms.join(' + '),costs,units:nights.map(n=>n+' янв.')}
    }
    if(uncertain)return unknown('В шахматке есть неизвестный статус')
    return {status:'closed',reason:q.item==='Family'?'Нет одной смежной пары на весь срок':'Нет одного номера на весь срок'}
  }
  function sport(p,q) {
    const seats=p.slots[q.slot]
    if(q.item!=='Йога'||![0,1].includes(q.slot)||!valid(q.people)||!Number.isInteger(seats)||seats<0)
      return unknown('Нужно уточнить расписание')
    if(seats<q.people)return {status:'closed',reason:'Недостаточно мест на занятии'}
    if(!valid(p.rates[q.slot]))return unknown('Тариф не заполнен')
    return {status:'offer',resource:'Свободно — '+seats,costs:[p.rates[q.slot]*q.people],
      units:[q.people+' × '+p.rates[q.slot]]}
  }
  function check(profile,query,stale=false) {
    if(stale)return unknown('Источник устарел')
    const result=profile.type==='hotel'?hotel(profile,query):profile.type==='sport'?sport(profile,query):unknown('Профиль неизвестен')
    if(result.status==='offer')Object.assign(result,{total:result.costs.reduce((a,b)=>a+b,0),
      currency:'KGS',discount:0,version:profile.version,query:{...query},type:profile.type})
    return result
  }
  function sameOffer(old,current) {
    return old?.status==='offer'&&current.status==='offer'&&JSON.stringify(old)===JSON.stringify(current)
  }
  function create(profile,index) {
    const query=request(profile.type,index), stale=index===2
    const result=check(profile,query,stale)
    return {profile,query,stale,result,stage:result.status==='unknown'?'waiting':'auto',events:[],ticket:null}
  }
  function act(state,action,eventId) {
    if(!eventId||state.events.includes(eventId)||state.stage==='human')return state
    const next={...state,events:[...state.events,eventId]}
    if(action==='take')return {...next,stage:'human'}
    if(state.stage!=='auto'||state.ticket)return state
    if(action==='help')return {...next,stage:'waiting',reason:'По просьбе клиента'}
    if(!['change','discount','submit'].includes(action))return state
    const q={...state.query}
    if(action==='change'){
      if(state.profile.type==='hotel')q.to=q.to===12?11:12
      else q.slot=1-q.slot
    }
    const result=check(state.profile,q,state.stale)
    if(action==='submit') {
      if(!sameOffer(state.result,result))
        return {...next,result:unknown('Условия изменились'),stage:'waiting'}
      next.ticket={eventId,offer:result,status:'requested'}
      next.stage='waiting'
      next.reason='Заявка ожидает решения сотрудника'
    }
    return {...next,query:q,result,stage:result.status==='unknown'?'waiting':next.stage}
  }
  return {check,create,act,request,defaults,serialize,parse,rows,dates,values,sameOffer}
})()
if(typeof module!=='undefined')module.exports=Axon

