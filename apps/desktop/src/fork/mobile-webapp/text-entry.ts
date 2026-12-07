/** Fork-owned — iOS bug 6: no autocorrect / auto-capitalisation in the composer.
 *
 *  Upstream turns the platform's casing, correction and spelling on for the
 *  composer only on a coarse-pointer / no-hover browser host
 *  (composerTextEntryProps(touch) in composer/touch-text-entry.ts). An iPad
 *  with a Magic Keyboard / trackpad (and iPadOS Safari's desktop-class mode)
 *  reports `(hover: hover) and (pointer: fine)`, so it got the desktop
 *  attributes: autocorrect, autocapitalize and spellcheck all OFF. Apple touch
 *  hardware types prose through the system text engine either way, so the
 *  browser host keeps those attributes on there. A Mac (maxTouchPoints 0) and
 *  native Desktop are unchanged. */
import { isBrowserHostedDesktop } from '@/lib/platform'

type NavigatorLike = Pick<Navigator, 'maxTouchPoints' | 'userAgent'>

export function appleTouchTyping(nav: NavigatorLike | undefined = globalThis.navigator): boolean {
  return Boolean(
    nav && isBrowserHostedDesktop() && nav.maxTouchPoints > 1 && /iPhone|iPad|iPod|Macintosh/.test(nav.userAgent)
  )
}
