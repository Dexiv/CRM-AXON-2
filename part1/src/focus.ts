let requests = 0

/** How many focus requests screens have made so far: App.tsx compares it to know whether to give the focus back. */
export const focusRequests = () => requests

/** Focus an element as soon as it can take focus. While the screen loads or runs a command, App.tsx disables its
 *  fieldset and a disabled control refuses focus, so one attempt in the next frame can silently fail (5.3).
 *  Retries only while the focus does not land, for at most `frames` frames. */
export function focusSoon(target: () => HTMLElement | null | undefined, frames = 300) {
  requests++
  retry(target, frames)
}

function retry(target: () => HTMLElement | null | undefined, left: number) {
  requestAnimationFrame(() => {
    const el = target()
    if (!el || !el.isConnected) return
    el.focus()
    if (document.activeElement !== el && left > 0) retry(target, left - 1)
  })
}

/** App.tsx: give the focus back to the control that had it before the screen was disabled, unless a screen has asked
 *  for the focus itself in the meantime (its request wins) or the focus is already somewhere else. */
export function restoreFocus(el: HTMLElement, since: number) {
  retry(() => requests === since && (document.activeElement === document.body || !document.activeElement) ? el : null, 300)
}
