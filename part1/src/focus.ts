let requests = 0

// Return-to-focus from a pending screen load must not win against a new input
// gesture. Capture the start of the gesture, before native focus/click.
if (typeof document !== 'undefined') {
  const interacted = () => { requests++ }
  document.addEventListener('pointerdown', interacted, true)
  document.addEventListener('keydown', interacted, true)
}

/** How many focus requests or user input gestures have occurred: App.tsx compares it to know whether to give the focus back. */
export const focusRequests = () => requests

/** Focus an element as soon as it can take focus. While the screen loads or runs a command, App.tsx disables its
 *  fieldset and a disabled control refuses focus, so one attempt in the next frame can silently fail (5.3).
 *  Retries only while the focus does not land, for at most `frames` frames. */
export function focusSoon(target: () => HTMLElement | null | undefined, frames = 300) {
  const ticket = ++requests
  // An async React state update may not have committed the card's ref in the
  // first animation frame. Keep waiting, but never steal focus after a newer
  // explicit focus request or user gesture.
  retry(target, frames, false, () => requests === ticket, true)
}

function retry(target: () => HTMLElement | null | undefined, left: number, preventScroll = false,
               current = () => true, waitForMount = false) {
  requestAnimationFrame(() => {
    if (!current()) return
    const el = target()
    if (!el || !el.isConnected) {
      if (waitForMount && left > 0) retry(target, left - 1, preventScroll, current, true)
      return
    }
    el.focus({preventScroll})
    if (document.activeElement !== el && left > 0) retry(target, left - 1, preventScroll, current, waitForMount)
  })
}

/** App.tsx: give the focus back to the control that had it before the screen was disabled, unless a screen has asked
 *  for the focus itself in the meantime (its request wins) or the focus is already somewhere else. */
export function restoreFocus(el: HTMLElement, since: number) {
  retry(() => requests === since && (document.activeElement === document.body || !document.activeElement) ? el : null, 300, true)
}
