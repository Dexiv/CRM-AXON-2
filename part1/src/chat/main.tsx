import {createRoot} from 'react-dom/client'
import {setOrganization} from '../api'
import {parseParams} from './chatRules'
import {WebChat} from './WebChat'
import '../style.css'
import './chat.css'

const params = parseParams(location.search)
const root = createRoot(document.getElementById('root')!)
if (params) {
  setOrganization(params.org)  // every request of the page goes to this organization only
  root.render(<WebChat params={params}/>)
} else {
  root.render(<main className="wc-page"><h1>Онлайн-чат</h1>
    <p role="alert" className="inline-error">Неверная ссылка на чат. Откройте чат по ссылке с сайта.</p></main>)
}
