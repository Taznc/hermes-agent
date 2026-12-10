// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import type * as ApiClient from '@/api/client'
import { $connection } from '@/store/session'

import { readServerImageDataUrl } from './server-image-read'

const GATEWAY_BYTES = 'data:image/png;base64,R0FURVdBWQ=='

vi.mock('@/api/client', async importOriginal => ({
  ...(await importOriginal<typeof ApiClient>()),
  hermesApi: vi.fn(async () => ({ dataUrl: GATEWAY_BYTES }))
}))

type Bridge = Record<string, unknown>

function setBridge(bridge: Bridge | undefined) {
  ;(window as unknown as { hermesDesktop?: Bridge }).hermesDesktop = bridge
}

afterEach(() => {
  setBridge(undefined)
  $connection.set(null as never)
})

describe('readServerImageDataUrl (web-image-read anchor)', () => {
  it('reads over the gateway instead of throwing when the bridge lacks the native reader (web shim)', async () => {
    // The web shim is always remote mode and omits the native byte reader.
    setBridge({})
    $connection.set({ mode: 'remote' } as never)

    await expect(readServerImageDataUrl('/srv/img.png')).resolves.toBe(GATEWAY_BYTES)
  })

  it('uses the native bridge bytes when the reader exists (Electron)', async () => {
    const readFileDataUrl = vi.fn(async () => 'data:image/png;base64,TkFUSVZF')
    setBridge({ readFileDataUrl })

    await expect(readServerImageDataUrl('/home/u/img.png')).resolves.toBe('data:image/png;base64,TkFUSVZF')
    expect(readFileDataUrl).toHaveBeenCalledWith('/home/u/img.png')
  })
})
