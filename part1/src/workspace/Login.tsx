import {t as uiText,useLocale} from '../i18n/locale'
import {LocalePicker} from '../i18n/LocalePicker'
import {useState} from 'react'
import {STAND} from '../build'
import {Glyph, Shoreline, Signature} from './Symbols'
import {wc} from './copy'

type LoginData={username:string;password:string}
export function Login({submit,busy,retrySession}:{submit:(data:LoginData)=>void;busy:boolean;retrySession?:()=>void}){
 const [visible,showPassword]=useState(false),[username,setUsername]=useState('')
 const locale=useLocale()
 return <div className="ax-login-grid">
   <div className="ax-story">
    <Signature/>
    <div className="ax-story-text"><span className="ax-eyebrow"><i/>{uiText("Клиентский сервис")}</span>
     <p className="ax-story-title">{uiText("От диалога")}<br/>{uiText("к решению.")}</p>
     <p className="ax-story-copy">{uiText("Обращения, заявки и работа команды в одном пространстве.")}</p>
    </div>
    <div className="ax-atlas"><Shoreline/></div>
    <div className="ax-story-foot"><Glyph id={STAND?'pin':'layers'} size={18}/>
      <div><strong>{STAND?uiText("Nomad Camp · Кажы-Сай"):'AXON CRM'}</strong><span>{STAND?uiText("Иссык-Куль / демонстрационный кейс"):uiText("Рабочее пространство команды")}</span></div>
    </div>
   </div>
   <div className="ax-login-body">
    <form className="ax-login-form" onSubmit={e=>{
      e.preventDefault();const data=new FormData(e.currentTarget)
      submit({username:String(data.get('username')??'').trim(),password:String(data.get('password')??'')})
    }}>
     <LocalePicker disabled={busy}/>
     <span className="ax-form-emblem" aria-hidden="true"><Glyph id="lock" size={24}/></span>
     <div><span className="ax-eyebrow">{uiText("Рабочее пространство")}</span><h1>{uiText("Вход в AXON")}</h1>
      <p className="ax-form-intro">{uiText("Войдите под своей учётной записью, чтобы открыть CRM.")}</p></div>
     <div className="ax-fields">
      <label>{uiText("Учётная запись")}<input name="username" value={username} onChange={e=>setUsername(e.target.value)} list={STAND?'stand-accounts':undefined} autoComplete="username" placeholder={uiText("Введите логин")} required maxLength={150} autoCapitalize="none" spellCheck={false} aria-describedby={STAND?'accounts-hint':undefined}/></label>
      {STAND&&<datalist id="stand-accounts">
       <option value="demo">{uiText("администратор Nomad Lab, сотрудник Steppe Hostel")}</option>
       <option value="employee">{uiText("сотрудник Nomad Lab")}</option><option value="employee_b">{uiText("сотрудник Nomad Lab")}</option>
       <option value="admin2">{uiText("администратор Steppe Hostel")}</option>
       <option value="staff2a">{uiText("сотрудник Steppe Hostel")}</option><option value="staff2b">{uiText("сотрудник Steppe Hostel")}</option>
      </datalist>}
      <div><label htmlFor="ax-password">{uiText("Пароль")}</label><div className="ax-password"><input id="ax-password" type={visible?'text':'password'} name="password" autoComplete="current-password" required placeholder={uiText("Введите пароль")}/>
       <button type="button" aria-label={visible?uiText("Скрыть пароль"):uiText("Показать пароль")} aria-pressed={visible} onClick={()=>showPassword(s=>!s)}><Glyph id={visible?'eye-off':'eye'} size={19}/></button></div></div>
     </div>
     <button type="submit" className="ax-login-submit primary" disabled={busy}>{uiText("Войти")}<Glyph id="arrow" size={18}/></button>
     {retrySession&&<button type="button" className="ax-retry-login" onClick={retrySession} disabled={busy}>{wc(locale,'retrySession')}</button>}
     {STAND&&<details className="ax-demo-help"><summary>{uiText("Как войти в учебный стенд")}</summary><div>
       <strong className="ax-demo-title">{wc(locale,'chooseDemo')}</strong><p>{wc(locale,'demoPick')}</p>
       <div className="ax-demo-choices">{(['demo','employee','admin2','staff2a'] as const).map((login,i)=><button type="button" key={login} onClick={()=>{setUsername(login);document.getElementById('ax-password')?.focus()}}><b>{login}</b><small>{wc(locale,(['demoAdmin','demoStaff','demoSteppe','demoSteppeStaff'] as const)[i])}</small></button>)}</div>
       <p id="accounts-hint">{uiText("В Nomad Lab: ")}<b>demo</b>{uiText(" (администратор), ")}<b>employee</b>{uiText(" или ")}<b>employee_b</b>{uiText(" (сотрудник).")}</p>
       <p>{uiText("В Steppe Hostel: ")}<b>admin2</b>{uiText(" (администратор), ")}<b>staff2a</b>{uiText(" или ")}<b>staff2b</b>{uiText(" (сотрудник). Аккаунт demo может переключаться между организациями.")}</p>
       <p>{uiText("Пароль показан в окне запущенного стенда. База стенда временная: используйте только вымышленные данные.")}</p><p>{wc(locale,'demoSafety')}</p></div>
     </details>}
    </form>
   </div>
 </div>
}
