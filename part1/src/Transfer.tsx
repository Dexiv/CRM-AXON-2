import {useEffect, useState} from 'react'
import {api, root} from './api'
import type {Conversation, Member, TransferResult} from './api'
import {failedCount, merge, plan, resultLine, retryItems} from './transferPlan'
import type {Item} from './transferPlan'
import type {Run} from './shared'

type Props = {chats: string[], me: string, run: Run, fetch: Run, note: (s: string) => void, done: () => Promise<void>, clear: () => void}

/** E05: hand the selected conversations to an enabled colleague. The unit is the conversation:
 *  every related case is listed with it, and each conversation gets its own result. */
export function Transfer({chats, me, run, fetch, note, done, clear}: Props) {
  const [found, setFound] = useState<Conversation[]>([])
  const [members, setMembers] = useState<Member[]>([])
  const [target, setTarget] = useState('')
  const [items, setItems] = useState<Item[]>([])
  const [results, setResults] = useState<TransferResult[]>([])

  async function load() {
    const q = new URLSearchParams(chats.map(c => ['chat', c]))
    const [preview, team] = await Promise.all([
      api<{conversations: Conversation[]}>(root + '/part1/transfers?' + q),
      api<{members: Member[]}>(root + '/part1/team')])
    setFound(preview.conversations); setMembers(team.members); setItems([]); setResults([])
  }
  useEffect(() => { fetch(load) }, [chats.join()])

  async function send(batch: Item[], previous: TransferResult[]) {
    const answer = await api<{results: TransferResult[]}>(root + '/part1/transfers', {target, items: batch})
    const merged = merge(previous, answer.results)
    setResults(merged)
    const failed = failedCount(merged)
    note(failed ? `Не передано разговоров: ${failed}. Остальные переданы.` : 'Все выбранные разговоры переданы.')
    await done()
  }
  function start() {
    // New keys only for a new request; «Повторить неудавшиеся» reuses them.
    const batch = plan(found, () => crypto.randomUUID())
    setItems(batch); setResults([])
    return send(batch, [])
  }

  const failed = failedCount(results)
  const result = (id: string) => results.find(r => r.chat_id === id)
  return <section className="panel" aria-label="Передача разговоров">
    <div className="spread"><h2>Передача коллеге · {found.length}</h2><button onClick={clear}>Снять выбор</button></div>
    <small>Единица передачи — разговор: все его заявки переходят новому владельцу вместе. Сервер проверит, что владелец не сменился.</small>
    {!found.length && <p>Выбранные разговоры недоступны для передачи. Обновите очередь.</p>}
    {found.map(c => <div className="line" key={c.chat_id} aria-label={'Разговор ' + c.chat_id.slice(0, 8)}>
      <div><b>Разговор {c.chat_id.slice(0, 8)}</b><small>Сейчас у: {c.owner === me ? 'вас' : c.owner_name ?? '—'}</small>
        <small>Заявки: {c.cases.map(x => '№ ' + x.case_number + ' (' + x.id.slice(0, 8) + ')').join(', ')}</small>
        {result(c.chat_id) && <small className={result(c.chat_id)!.ok ? undefined : 'overdue'} role="status">{resultLine(result(c.chat_id)!)}</small>}</div>
    </div>)}
    <label>Кому передать<select value={target} onChange={e => setTarget(e.target.value)}>
      <option value="">Выберите сотрудника</option>
      {members.map(m => <option key={m.id} value={m.id}>{m.name} · {m.role === 'admin' ? 'администратор' : 'сотрудник'}</option>)}</select></label>
    <div className="row">
      <button className="primary" disabled={!target || !found.length || items.length > 0} onClick={() => run(start)}>Передать выбранные</button>
      {failed > 0 && <button onClick={() => run(() => send(retryItems(items, results), results))}>Повторить неудавшиеся ({failed})</button>}
    </div>
  </section>
}
