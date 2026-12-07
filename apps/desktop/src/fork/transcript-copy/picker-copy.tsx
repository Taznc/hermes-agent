/**
 * Fork (D5): "Copy message" in the user bubble's reaction picker.
 *
 * The bubble's right-click opens the reaction picker instead of the app menu,
 * so Copy message rides the picker there. The bubble that owns the open picker
 * registers its copy text (`usePickerCopy`, from user-bubble.ts); the button is
 * rendered at the `transcript-copy` anchor in thread/message-reactions.tsx and
 * shows only while a registration exists, so assistant pickers stay upstream.
 */
import { useStore } from '@nanostores/react'
import { atom } from 'nanostores'
import { useEffect } from 'react'

import { Button } from '@/components/ui/button'
import { useI18n } from '@/i18n'
import { forkThreadCopy } from '@/i18n/fork/overlay'
import { writeClipboardText } from '@/lib/clipboard'
import { triggerHaptic } from '@/lib/haptics'
import { Copy } from '@/lib/icons'

interface PickerCopy {
  close: () => void
  text: string
}

/** The open user-bubble picker's copy action. At most one picker is open. */
const $pickerCopy = atom<null | PickerCopy>(null)

/** Registers `text` for the open picker; `null` while it is closed. */
export function usePickerCopy(text: null | string, setPickerOpen: (open: boolean) => void): void {
  useEffect(() => {
    if (text === null) {
      return
    }

    const entry: PickerCopy = { close: () => setPickerOpen(false), text }

    $pickerCopy.set(entry)

    return () => {
      // Another bubble's picker may already have registered.
      if ($pickerCopy.get() === entry) {
        $pickerCopy.set(null)
      }
    }
  }, [setPickerOpen, text])
}

/** The quick row's Copy message button. */
export function ForkPickerCopy() {
  const entry = useStore($pickerCopy)
  const { t } = useI18n()

  if (!entry) {
    return null
  }

  const label = forkThreadCopy(t.assistant.thread).copyMessage

  return (
    <Button
      aria-label={label}
      onClick={() => {
        triggerHaptic('selection')
        entry.close()
        void writeClipboardText(entry.text).catch(() => {})
      }}
      size="icon-sm"
      title={label}
      variant="ghost"
    >
      <Copy />
    </Button>
  )
}
