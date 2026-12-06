/**
 * Fork-owned app-locale overlay. Strings for fork features live here instead of
 * in upstream's bundled catalogs (`en.ts`, `zh.ts`, …, `types.ts`), so a sync
 * never conflicts on them. `registerForkLocaleOverlay()` layers them over every
 * bundled locale through upstream's runtime seam (`registerAppLocale`, see
 * `../registry.ts`): the merged catalog `useI18n().t` resolves carries them, and
 * a later plugin/backend pack can still override a key per language.
 *
 * `Translations` does not declare these keys, so consumers read them through
 * `forkThreadCopy(t)`, which falls back to English when the overlay is not
 * registered (unit tests that render without booting `main.tsx`).
 */

import { registerAppLocale } from '../registry'
import type { BundledLocale, Translations } from '../types'

/** Fork keys under `assistant.thread`. */
export type ForkThreadCopy = {
  /** Right-click / reaction-picker "Copy message" (95bb3ebee27). */
  copyMessage: string
}

/** The whole fork overlay, nested exactly where consumers read it. */
export type ForkTranslations = {
  assistant: { thread: ForkThreadCopy }
}

/** Registry source for the overlay. A `plugin:` id no real plugin uses, so a
 *  plugin's own `registerAppLocale` (source `app` / `plugin:<id>`) or the
 *  backend pack refresh (`backend`) never replaces or drops it. */
export const FORK_LOCALE_SOURCE = 'plugin:hermes-fork-i18n'

const thread = (copyMessage: string): ForkTranslations => ({ assistant: { thread: { copyMessage } } })

export const FORK_TRANSLATIONS: Record<BundledLocale, ForkTranslations> = {
  en: thread('Copy message'),
  zh: thread('复制消息'),
  'zh-hant': thread('複製訊息'),
  ja: thread('メッセージをコピー'),
  ar: thread('نسخ الرسالة'),
  ru: thread('Копировать сообщение'),
  fr: thread('Copier le message'),
  de: thread('Nachricht kopieren'),
  es: thread('Copiar mensaje')
}

/** Register the overlay for every bundled locale; returns one disposer. */
export function registerForkLocaleOverlay(): () => void {
  const disposers = Object.entries(FORK_TRANSLATIONS).map(([id, translations]) =>
    registerAppLocale(id, { translations }, FORK_LOCALE_SOURCE)
  )

  return () => disposers.forEach(dispose => dispose())
}

/** Typed view of the fork keys on a resolved `t.assistant.thread` block. */
export function forkThreadCopy(thread: Translations['assistant']['thread']): ForkThreadCopy {
  const resolved = thread as Partial<ForkThreadCopy>

  return { copyMessage: resolved.copyMessage ?? FORK_TRANSLATIONS.en.assistant.thread.copyMessage }
}
