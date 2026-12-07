import { readDesktopFileDataUrlLocalFirst } from '@/lib/desktop-fs'

/**
 * Byte read for upstream's server-owned image upload (upload-server-image.ts,
 * FORK ANCHOR: web-image-read).
 *
 * Upstream called the bridge's native data-URL reader with no method-level
 * guard. The web bridge shim deliberately omits that member (defining it
 * shadows /api/fs/read-data-url and kills composer thumbnails), so in the web
 * build the upload threw "... is not a function".
 * The local-first reader tries the native bridge when it exists (Electron:
 * same bytes as before) and otherwise falls back to the active gateway.
 */
export function readServerImageDataUrl(path: string): Promise<string> {
  return readDesktopFileDataUrlLocalFirst(path)
}
