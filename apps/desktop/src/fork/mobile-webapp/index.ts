/** Fork-owned (browser-hosted Desktop / Webapp on phones and tablets).
 *
 *  iOS Safari fixes that live outside upstream components: each one is a
 *  document-level listener or a stylesheet scoped to the browser host, so the
 *  upstream files only carry the one installer call in main.tsx (FORK ANCHOR:
 *  mobile-webapp). Native Electron windows never install any of it.
 *
 *  Retire a piece when upstream ships the equivalent; each module names its bug. */
import './mobile-webapp.css'

import { isBrowserHostedDesktop } from '@/lib/platform'

import { installComposerTapFocus } from './composer-tap-focus'
import { installDrawerCloseOnPick } from './drawer-close-on-pick'
import { installTapActivation } from './tap-activation'
import { installTouchEnterNewline } from './touch-enter'

export function installForkMobileWebapp(doc: Document = document): () => void {
  if (!isBrowserHostedDesktop()) {
    return () => {}
  }

  const uninstalls = [
    installComposerTapFocus(doc),
    installTouchEnterNewline(doc),
    installDrawerCloseOnPick(doc),
    installTapActivation(doc)
  ]

  return () => uninstalls.forEach(uninstall => uninstall())
}
