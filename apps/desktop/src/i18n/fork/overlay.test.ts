import { afterEach, describe, expect, it } from 'vitest'

import { BUNDLED_LOCALES, TRANSLATIONS } from '../catalog'
import { languageOptions } from '../languages'
import { registerAppLocale, resetAppLocaleRegistry, resolveTranslations } from '../registry'
import { translateNow } from '../runtime'

import { FORK_TRANSLATIONS, forkThreadCopy, registerForkLocaleOverlay } from './overlay'

afterEach(() => {
  resetAppLocaleRegistry()
})

describe('fork locale overlay', () => {
  it('resolves the localized fork string for every bundled locale once registered', () => {
    registerForkLocaleOverlay()

    for (const locale of BUNDLED_LOCALES) {
      expect(forkThreadCopy(resolveTranslations(locale).assistant.thread).copyMessage).toBe(
        FORK_TRANSLATIONS[locale].assistant.thread.copyMessage
      )
    }

    expect(forkThreadCopy(resolveTranslations('zh').assistant.thread).copyMessage).toBe('复制消息')
    expect(translateNow('assistant.thread.copyMessage')).toBe('Copy message')
  })

  it('only adds keys: the bundled catalog and the language picker are unchanged', () => {
    const before = languageOptions().map(option => option.id)

    registerForkLocaleOverlay()

    const de = resolveTranslations('de')

    expect(de.assistant.thread.copy).toBe(TRANSLATIONS.de.assistant.thread.copy)
    expect(de.common.save).toBe(TRANSLATIONS.de.common.save)
    expect(languageOptions().map(option => option.id)).toEqual(before)
  })

  it('falls back to English when the overlay is not registered, and after disposal', () => {
    expect(forkThreadCopy(resolveTranslations('ja').assistant.thread).copyMessage).toBe('Copy message')

    const dispose = registerForkLocaleOverlay()

    expect(forkThreadCopy(resolveTranslations('ja').assistant.thread).copyMessage).toBe('メッセージをコピー')

    dispose()

    expect(forkThreadCopy(resolveTranslations('ja').assistant.thread).copyMessage).toBe('Copy message')
  })

  it('lets a later language pack override the fork key and survives that pack being replaced', () => {
    registerForkLocaleOverlay()

    const dropPack = registerAppLocale(
      'de',
      { translations: { 'assistant.thread.copyMessage': 'Kopieren' } },
      'backend'
    )

    expect(forkThreadCopy(resolveTranslations('de').assistant.thread).copyMessage).toBe('Kopieren')

    dropPack()

    expect(forkThreadCopy(resolveTranslations('de').assistant.thread).copyMessage).toBe('Nachricht kopieren')
  })

  it('lets a pack-only language translate the fork key', () => {
    registerAppLocale('pl', { translations: { 'assistant.thread.copyMessage': 'Kopiuj wiadomość' } }, 'backend')

    expect(forkThreadCopy(resolveTranslations('pl').assistant.thread).copyMessage).toBe('Kopiuj wiadomość')
  })
})
