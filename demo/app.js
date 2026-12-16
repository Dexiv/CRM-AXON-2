'use strict'
const $=id=>document.getElementById(id)
const names=['Айдана','Артём','София']
const icons=[
  'M3 4h18v13H9l-6 4z M7 9h10M7 12h6',
  'M3 5h18v16H3z M7 3v5m10-5v5M3 11h18M8 16l2 2 5-5',
  'M4 15v-4a8 8 0 0 1 16 0v7l-4 2M4 12h3v6H4zM17 12h3v6h-3z',
  'M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M8 12l3 3 5-6'
]
const icon=i=>'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[i]+'"/></svg>'
const amount=n=>new Intl.NumberFormat('ru-RU').format(n)+' сом'
const row=(a,b)=>'<div class="row"><span>'+a+'</span><b>'+b+'</b></div>'
const btn=(id,text,main=false)=>'<button type="button" data-act="'+id+'" class="'+(main?'primary':'')+'">'+text+'</button>'
const hotel=p=>p.type==='hotel'
const title=(p,q)=>hotel(p)?q.item+', '+q.from+'–'+q.to+' января':'Йога, 10 января в '+(q.slot?'19:00':'17:00')
function reply(p,q,r,action){
  if(action==='help')return 'Передаю диалог сотруднику. Ваши пожелания сохранены.'
  if(action==='submit'&&r.status==='offer')return 'Заявка принята. Подтверждение пришлёт сотрудник.'
  if(r.status==='unknown')return 'Не удалось проверить наличие. Передаю запрос сотруднику вместе с деталями.'
  if(r.status==='closed')return hotel(p)?r.reason+'. Проверить другие даты?':'На это занятие мест не хватает. Проверить другое время?'
  const prefix=action==='discount'?'Для этого варианта скидок нет. ':''
  return prefix+title(p,q)+' — '+amount(r.total)+(hotel(p)?' за весь срок.':' за занятие.')+' По данным на 10:00 '+(hotel(p)?'номер свободен.':'есть место.')+' Оставить заявку?'
}
const stages={auto:'Ассистент',waiting:'Ждёт менеджера',human:'У менеджера'}
function session(p){
  const states=names.map((name,i)=>{
    const s=Axon.create(p,i)
    const ask=hotel(p)?['Нас двое. Есть Twin с 10 по 12 января? Сколько за обе ночи?','Нужен Family с 10 по 12 января на четверых. Без переезда.','Нас двое. Свободен Twin с 10 по 12 января?'][i]:
      'Есть место на йогу 10 января в '+(i===1?'19:00':'17:00')+'?'
    return {...s,log:[[ask,reply(p,s.query,s.result)]]}
  })
  return {p,states,idx:0}
}
const work={hotel:session(Axon.defaults('hotel')),sport:session(Axon.defaults('sport'))}
let w=work.hotel, counter=0
function evidence(p,r){
  if(r.status!=='offer')return '<div class="proof"><h3>'+icon(1)+r.reason+'</h3><p>'+(r.status==='closed'?'Выбранный вариант предложить нельзя.':'Цена и наличие скрыты до проверки сотрудником.')+'</p></div>'
  return '<div class="proof"><h3>'+icon(3)+'Основание расчёта</h3>'+
    row(hotel(p)?'Свободный номер':'По расписанию',r.resource)+
    r.costs.map((n,i)=>row(r.units[i],amount(n))).join('')+
    '<div class="row total">Итого<b>'+amount(r.total)+'</b></div>'+
    '<details><summary>Источники и условия</summary><p>Профиль v'+p.version+' · '+title(p,r.query)+' 2027 г. · Гостей — '+r.query.people+'. Тариф в KGS, без скидок. '+(hotel(p)?'Шахматка от 09.01.2027, 10:00. Выезд не оплачивается.':'Расписание от 09.01.2027, 10:00.')+' Бронирования нет.</p>'+btn('source','Открыть настройки тарифа')+'</details></div>'
}
function render(){
  const {p,idx,states}=w, s=states[idx]
  $('spots').innerHTML=states.map((state,i)=>'<button class="pin" data-index="'+i+'" aria-pressed="'+(idx===i)+'">'+icon(i)+names[i]+' · '+(state.stage==='auto'?(state.result.status==='offer'?'Расчёт':'Поиск'):state.stage==='waiting'?'Передача':'Менеджер')+'</button>').join('')
  $('queue').innerHTML=states.map((t,i)=>'<button data-index="'+i+'" aria-pressed="'+(idx===i)+'"><b>'+names[i]+'</b><span class="info">'+title(p,t.query)+'</span><span class="status '+(t.stage==='waiting'?'wait':'')+'">'+stages[t.stage]+'</span></button>').join('')
  const [ask,answer]=s.log.at(-1)
  const log='<div class="message">'+ask+'</div><div class="message response"><b>AXON</b>'+answer+'</div>'
  const offer=s.result.status==='offer'
  const controls=s.stage==='human'?'<p class="hint">Диалог у вас. Автоответы остановлены.</p>':
    s.stage==='waiting'?'<p>'+ (s.reason||s.result.reason)+' · '+p.route+'</p><div class="actions">'+btn('take','Взять диалог',true)+'</div>':
    '<p class="hint">Продолжить от лица '+(hotel(p)?'гостя':'клиента')+'</p><div class="actions">'+
    (offer?btn('discount','А скидка 20%?'):'')+btn('change',hotel(p)?'Выезд '+(s.query.to===12?11:12)+' января':s.query.slot?'В 17:00':'В 19:00')+
    btn('help','Позвать менеджера')+(offer?btn('submit','Оставить заявку',true):'')+'</div>'
  $('chat').innerHTML='<div class="topline"><div class="person"><div class="avatar">'+names[idx][0]+'</div><div><h2>'+names[idx]+'</h2><small>Тестовый чат · v'+p.version+'</small></div></div><span class="status '+(s.stage==='waiting'?'wait':'')+'">'+stages[s.stage]+'</span></div>'+
    (s.log.length>1?'<details><summary>Ранее в диалоге ('+(s.log.length-1)+')</summary>'+s.log.slice(0,-1).map(([a,b])=>'<p>'+a+'</p><p>AXON — '+b+'</p>').join('')+'</details><br>':'')+
    '<div aria-live="polite">'+log+'</div>'+evidence(p,s.result)+controls+
    (s.events.length?'<div class="actions">'+btn('reset','Повторить пример')+'</div>':'')
  $('note').textContent='Симуляция на 9 января 2027 г., 10:05 · Бишкек. Данные вымышлены. Диалоги по сценариям, без подключения ИИ. При перезагрузке изменения сбросятся.'
}
$('profile').onchange=e=>{w=work[e.target.value];render()}
for(const id of ['office','list'])$(id).onclick=()=>{
  $('scene').hidden=id==='list'
  for(const key of ['office','list'])$(key).setAttribute('aria-pressed',id===key)
}
$('main').addEventListener('click',e=>{
  const button=e.target.closest('button')
  if(!button)return
  const {index,act}=button.dataset
  if(index!=null){
    w.idx=Number(index)
    render()
    $('chat').focus({preventScroll:true})
    if(matchMedia('(max-width:840px)').matches)$('chat').scrollIntoView({block:'start'})
    return
  }
  if(!act)return
  if(act==='source'){openEditor();return}
  const old=w.states[w.idx]
  if(act==='reset')w.states[w.idx]=session(w.p).states[w.idx]
  else {
    const s=Axon.act(old,act,++counter)
    if(s===old)return
    if(act!=='take')s.log=[...old.log,[button.textContent,reply(w.p,s.query,s.result,act)]]
    w.states[w.idx]=s
  }
  render()
  $('chat').focus({preventScroll:true})
})
const drafts={}, steps=['Цены','Наличие','Передача','Проверка']
let step,d
function openEditor(){
  step=0
  d=drafts[w.p.type]??={...structuredClone(w.p),version:w.p.version+1,raw:hotel(w.p)?Axon.serialize(w.p.grid):''}
  $('editor').showModal()
  edit()
}
$('settings').onclick=openEditor
$('close').onclick=()=>$('editor').close()
const input=(label,name,n,min=1,max=1000000)=>'<label>'+label+'<input type="number" required autocomplete="off" name="'+name+'" min="'+min+'" max="'+max+'" value="'+n+'"></label>'
function matrix(){
  return '<table><thead><tr><th>Номер</th><th>10 янв.</th><th>11 янв.</th><th>12 янв.</th></tr></thead><tbody>'+
    Axon.rows.map(id=>'<tr><th>'+id+'</th>'+d.grid[id].map(v=>'<td class="'+(v===0?'free':'')+'">'+Axon.values[v]+'</td>').join('')+'</tr>').join('')+'</tbody></table>'
}
function review(p,q){
  const r=Axon.check(p,q)
  return r.status==='offer'?amount(r.total):r.reason
}
function edit(){
  const h=hotel(d)
  $('steps').textContent='Шаг '+(step+1)+' из 4 · '+steps[step]
  let html=''
  if(step===0)html='<p>'+(h?'Сколько стоит номер за ночь в январе?':'Сколько стоит занятие 10 января?')+'</p><small>Цены в сомах. Скидки отключены.</small>'+
    d.rates.map((n,i)=>input(h?'Twin, '+(10+i)+' января':'Йога, '+(i?'19:00':'17:00'),'r'+i,n??'')).join('')+(h?input('Family, каждая ночь','family',d.family??''):'')
  if(step===1)html=h?'<p>Какие комнаты свободны?</p><small>Пары Family — T1 с D1 и T2 с D2. Скопируйте B5:E9 из <a href="../outputs/01a26f1e-05f6-7563-869c-9c8802b3a4a9/Шахматка.xlsx" download>тестового файла</a> или оставьте пример.</small><label>Из Excel<textarea name="raw" rows="5" autocomplete="off" spellcheck="false" maxlength="600"></textarea></label><div id="grid"></div>':
    '<p>Сколько мест осталось на каждом занятии?</p>'+d.slots.map((n,i)=>input(i?'19:00':'17:00','s'+i,n??'',0,100)).join('')
  if(step===2)html='<p>Кто принимает заявку или помогает при сбое?</p><label>Ответственный отдел<select name="route">'+['Отдел продаж','Администратор','Старший менеджер'].map(x=>'<option '+(x===d.route?'selected':'')+'>'+x+'</option>').join('')+'</select></label><br><p class="hint">Запрос → Проверка наличия → Предложение → Заявка. Если сведения устарели или клиент просит помощи, сразу подключаем сотрудника.</p>'
  if(step===3){
    html='<p>Сравните ответы до и после изменения</p>'+[0,1].map(i=>{
      const q=Axon.request(d.type,i)
      return '<div class="proof"><b>'+title(d,q)+'</b>'+row('Сейчас',review(w.p,q))+row('Черновик',review(d,q))+'</div>'
    }).join('')+'<p>Передача — '+d.route+'.</p><small>Новая версия откроет три тестовых диалога. Предыдущий набор можно вернуть в настройках.</small>'
  }
  $('form').innerHTML=html+'<p role="alert" id="error"></p><div class="actions">'+(step?btn('back','Назад'):'')+
    '<button class="primary">'+['Проверить наличие','Выбрать отдел','Сравнить ответы','Применить в демо'][step]+'</button></div>'+
    (!step&&w.previous?'<div class="actions">'+btn('undo','Вернуться к версии '+w.previous.p.version)+'</div>':'')
  if(h&&step===1){$('form').elements.raw.value=d.raw;preview()}
  $('steps').tabIndex=-1
  $('steps').focus()
}
function preview(){
  try{d.grid=Axon.parse(d.raw);$('grid').innerHTML=matrix();$('error').textContent='';return true}
  catch(e){$('grid').replaceChildren();$('error').textContent=e.message;return false}
}
$('form').oninput=({target:t})=>{
  if(t.name==='raw'){d.raw=t.value;preview()}
  else if(t.name==='route')d.route=t.value
  else if(t.name==='family')d.family=t.valueAsNumber
  else if(t.name)d[t.name[0]==='r'?'rates':'slots'][Number(t.name[1])]=t.valueAsNumber
}
$('form').onclick=e=>{
  if(e.target.dataset.act==='back'){step--;edit()}
  if(e.target.dataset.act==='undo'){
    delete drafts[w.p.type]
    w=work[w.p.type]=w.previous
    $('editor').close();render()
  }
}
$('form').onsubmit=e=>{
  e.preventDefault()
  if(step===1&&hotel(d)&&!preview()){$('form').elements.raw.focus();return}
  if(step<3){step++;edit();return}
  delete drafts[d.type]
  w=work[d.type]={...session(d),previous:w}
  $('editor').close()
  render()
}
render()
