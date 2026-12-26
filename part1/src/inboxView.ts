import {channelLabel, isUnread, matches} from './inboxRules'
import type {InboxItem, Seen} from './inboxRules'

/** Client filters describe only the loaded, already role-scoped page(s), never the entire queue. */
export function channelOptions(items: InboxItem[], current: string): [string, string][] {
  const values = new Set(items.map(c => c.channel))
  if (current) values.add(current) // Keep the choice visible when polling removes the last item.
  return [...values].filter(Boolean).map((id): [string, string] => [id, channelLabel(id).title])
    .sort((a, b) => a[1].localeCompare(b[1], 'ru') || a[0].localeCompare(b[0]))
}

export function filterInbox(items: InboxItem[], search: string, channel: string, unreadOnly: boolean, seen: Seen): InboxItem[] {
  return items.filter(item => (!channel || item.channel === channel) && (!unreadOnly || isUnread(item, seen)) &&
    matches(item.openable ? item : {...item, preview: null}, search))
}
