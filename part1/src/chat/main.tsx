import {createRoot} from 'react-dom/client'
import {setOrganization} from '../api'
import {parseParams} from './chatRules'
import {ChatProblem, WebChat} from './WebChat'
import './chat.css'

const params = parseParams(location.search)
const root = createRoot(document.getElementById('root')!)
if (params) {
  setOrganization(params.org)
  root.render(<WebChat key={params.org + ':' + params.profile} params={params}/>)
} else {
  root.render(<ChatProblem message="Неверная ссылка на чат. Откройте чат по ссылке с сайта."/>)
}
