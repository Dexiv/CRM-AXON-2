/** AXON 0.77 web guest session (axon.opening): a random opening key bound to this browser's cookie lets a reload
 *  return to the same draft; «end_session» closes the guest's access for good. */
export type Stores = {tab: Storage, device: Storage}
export type Phase = 'start' | 'offered' | 'submitted' | 'waiting'
const KEY = /^[0-9a-f]{64}$/

/** 32 fresh random bytes as lowercase hex, as axon.opening.binding requires. */
export function newOpeningKey(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(32))
  return Array.from(bytes, b => b.toString(16).padStart(2, '0')).join('')
}

const name = (root: string, code: string) => `axon.opening:${root}:${code}`

/** In the tab by default; on the device only when the guest asked to remember the draft (the core keeps it 7 days). */
export function saveOpening(stores: Stores, root: string, code: string, key: string, remember: boolean) {
  clearOpening(stores, root, code)
  ;(remember ? stores.device : stores.tab).setItem(name(root, code), key)
}

export function loadOpening(stores: Stores, root: string, code: string): {key: string, remember: boolean} | null {
  const tab = stores.tab.getItem(name(root, code))
  if (tab && KEY.test(tab)) return {key: tab, remember: false}
  const device = stores.device.getItem(name(root, code))
  if (device && KEY.test(device)) return {key: device, remember: true}
  return null
}

export function clearOpening(stores: Stores, root: string, code: string) {
  stores.tab.removeItem(name(root, code))
  stores.device.removeItem(name(root, code))
}

/** The step of the guest page for a restored dialogue. */
export function phaseOf(stage: string, mode: string, hasOffer: boolean): Phase {
  if (mode !== 'auto') return 'waiting'
  if (stage === 'requested' || stage === 'submitted') return 'submitted'
  return stage === 'offered' && hasOffer ? 'offered' : 'start'
}

/** Which chat reopened with a stored key comes back. The hotel and sport page: a draft before submission that the
 *  assistant leads; the schema v2 form: any stage before submission while the assistant leads; the web chat: the
 *  whole conversation (also submitted or led by staff), since the visitor goes on writing in it. */
export type Restorable = (stage: string, mode: string) => boolean
export const draftOfV1: Restorable = (stage, mode) => ['intake', 'offered'].includes(stage) && mode === 'auto'
export const draftOfV2: Restorable = (stage, mode) => mode === 'auto' && stage !== 'submitted'
export const anyChat: Restorable = () => true

/** Sign-out: the guest drafts of this tab belong to the staff session that opened them; device ones stay (opt-in). */
export function forgetTabOpenings(tab: Storage) {
  const names = Array.from({length: tab.length}, (_, i) => tab.key(i)).filter((k): k is string => !!k && k.startsWith('axon.opening:'))
  names.forEach(k => tab.removeItem(k))
}

export type GuestFormState = Partial<{start: string, end: string, count: number, category: string, children: string,
  kind: string, service: string, session: string}>
const FORM: Record<string, keyof GuestFormState> = {check_in: 'start', check_out: 'end', adults: 'count', category: 'category',
  children_ages: 'children', kind: 'kind', participants: 'count', service: 'service', session_id: 'session'}

/** The guest form's values from a restored case's facts, so a confirmation or a change uses the quoted stay. */
export function formOf(fields: Record<string, unknown>): GuestFormState {
  return Object.fromEntries(Object.entries(fields).filter(([k, v]) => FORM[k] && v !== null && v !== undefined)
    .map(([k, v]) => [FORM[k], v])) as GuestFormState
}
