/**
 * web-bridge-shim.ts — browser stand-in for the Electron preload bridge.
 *
 * Loaded by index-web.html BEFORE /src/main.tsx so window.hermesDesktop exists
 * when the renderer's module graph evaluates.
 *
 * SUPPORT LEVEL: this is production code. It began as a spike ("only the
 * members the boot path + first paint require") and its header still said
 * "UNTRACKED SPIKE FILE — not part of the app" long after it became the
 * bridge every web-served Desktop user actually runs. Treat it as shipped:
 * typed, tested, reviewed like any other renderer module.
 *
 * WHY OMISSIONS ARE NOT SELF-JUSTIFYING: the original omissions were judged
 * against one question — does the app boot and paint? — so a missing member
 * is NOT evidence that the feature shouldn't exist on web; it usually means
 * nobody evaluated it. Because nearly every call site is optional-chained,
 * the failure mode is silent: a dead control or a permanently-empty list,
 * never a crash. A 2026-09 audit found the Electron preload exposing 134
 * members against 46 here, and several user-visible features dead purely for
 * that reason while their backend routes returned 200.
 *
 * BEFORE ADDING A MEMBER: the shim reports `mode: 'remote'`, so
 * `isDesktopFsRemoteMode()` is true and the fs/git surface already routes to
 * the gateway's REST API (see desktop-fs.ts / desktop-git.ts). Check for an
 * existing `/api/*` route before designing anything; most gaps are a thin
 * wrapper over one, using the `api()` helper below for token + timeout parity.
 *
 * DELIBERATELY ABSENT (verified 2026-09; do not "fix" these): native window
 * management and pop-outs, tray/dock, HUD, pet overlay, wake indicator, zoom,
 * quick entry, keep-awake, deep links, battery, native context menus and
 * spellcheck, find-in-page, installer/bootstrap, relaunch/uninstall, and
 * recycleBackend. A browser has no equivalent, and their call sites are
 * capability-gated so the affordance is hidden rather than broken. Gateway
 * settings, rename/delete/reveal, and clipboard were likewise verified to
 * degrade correctly and need no work here.
 *
 * Omitting a member is a legitimate choice — but make it an explicit one, and
 * make sure the UI hides the affordance instead of offering something that
 * silently fails. See ROADMAP.md "Phase 2.17 — Web-served Desktop bridge
 * parity" for the audit and the outstanding gaps.
 */

import { getApiRequestProfile } from '@/api/client'

// >>> FORK ANCHOR: web-desktop-plugin-removal <<<
import { createWebDesktopPluginRemoval } from './fork/web-desktop-plugin-removal'
// <<< FORK ANCHOR >>>
import type { DesktopBootstrapState, DesktopMarketplaceThemeResult } from './global'
import { extractVsixThemes } from './lib/vsix-archive'

// Self-contained minimal types (structural subsets of src/global.d.ts shapes;
// kept local so the shim never affects the app's module graph).
interface SpikeApiRequest {
  path: string
  method?: string
  body?: unknown
  profile?: string
  timeoutMs?: number
  upload?: { bytes: ArrayBuffer | Uint8Array; contentType?: string; filename: string }
}

interface SpikeReadDirEntry {
  isDirectory: boolean
  name: string
  path: string
}

interface SpikeReadDirResult {
  entries: SpikeReadDirEntry[]
  error?: string
}

interface SpikeReadFileTextResult {
  binary?: boolean
  byteSize?: number
  language?: string
  mimeType?: string
  path: string
  text: string
  truncated?: boolean
}

// Wire shapes of the fork-web-desktop-bridge plugin's probe and desktop-install
// routes. Deliberately identical to
// PluginProbeResult / DesktopPluginInstallResult in global.d.ts (and to what
// electron/desktop-plugin-install.ts returns) so the backend response is
// handed to the renderer verbatim with no translation layer to drift.
interface SpikePluginProbeResult {
  ok: boolean
  agent: boolean
  desktop: boolean
  agentName?: null | string
  desktopName?: null | string
  warnings?: string[]
  insecure?: boolean
  error?: string
}

interface SpikeDesktopPluginInstallResult {
  ok: boolean
  pluginName?: string
  path?: string
  error?: string
}

// Structural subset of HermesSelectPathsOptions (src/global.d.ts).
interface SpikeSelectPathsOptions {
  title?: string
  defaultPath?: string
  directories?: boolean
  multiple?: boolean
  profile?: string
  filters?: Array<{ name: string; extensions: string[] }>
}

// Injected at serve time by vite.config.web.ts `define` — real git provenance
// of the checkout being served (branch/commit/dirty).
declare const __HERMES_WEB_BUILD_INFO__: { branch: string; commit: string; dirty: boolean } | undefined

// ── Server wiring ──────────────────────────────────────────────────────────
// Same-origin: vite dev proxies /api (HTTP + WS) to the private loopback
// `hermes serve`. Token arrives via ?token= (scraped from the ungated serve's
// HTML by the launcher) and is stashed in sessionStorage so in-app navigation
// keeps it.
const BASE_URL = window.location.origin
// Token delivery: ?token= on first visit, then persisted in localStorage so
// later visits (any tab, after browser restart) need no query param. Scrub it
// from the address bar/history once stored. Spike-grade; behind Authelia.
const tokenFromUrl = new URLSearchParams(window.location.search).get('token')

if (tokenFromUrl) {
  localStorage.setItem('hermes-web-spike-token', tokenFromUrl)
  const scrubbed = new URL(window.location.href)
  scrubbed.searchParams.delete('token')
  window.history.replaceState(null, '', scrubbed)
}

const TOKEN =
  tokenFromUrl ??
  localStorage.getItem('hermes-web-spike-token') ??
  sessionStorage.getItem('hermes-web-spike-token') ??
  ''

const WS_URL = `${BASE_URL.replace(/^http/, 'ws')}/api/ws${TOKEN ? `?token=${encodeURIComponent(TOKEN)}` : ''}`

const unsub = () => () => {}

// Composer images: the renderer hands the bridge raw bytes and expects a
// gateway-visible PATH back (attachments travel to the model as paths, not
// blobs). A browser can't write to disk, so the honest equivalent is to POST
// the bytes to the backend's existing chat image-upload route, which stores
// them under HERMES_HOME/images/ — the same directory clipboard.paste and
// image.attach already use — and returns the absolute path.
const IMAGE_MIME_BY_EXT: Record<string, string> = {
  '.bmp': 'image/bmp',
  '.gif': 'image/gif',
  '.jpeg': 'image/jpeg',
  '.jpg': 'image/jpeg',
  '.png': 'image/png',
  '.webp': 'image/webp'
}

// btoa() needs a binary string; String.fromCharCode(...bytes) blows the call
// stack on multi-MB screenshots, so fold in fixed-size chunks.
function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  const CHUNK = 0x8000

  for (let offset = 0; offset < bytes.length; offset += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + CHUNK))
  }

  return btoa(binary)
}

// ── Click-to-upload / drop staging for non-image files ──────────────────────
// The '+' menu's Files action and OS drag/drop both need a way to turn browser
// File bytes into a gateway-visible path — Electron's equivalents (native
// dialog + webUtils.getPathForFile) have no browser counterpart. Stage the
// bytes through upstream's multipart chat file-upload route
// (hermes_cli/web_routers/uploads.py, stores under HERMES_HOME/uploads/) and
// hand back the absolute path; file.attach reads it back from there like any
// other remote pick. Upstream mounts that route only on the gateway Webapp
// surface (`browser_files`): behind `hermes serve` it answers 404.
//
// The staged path's basename is an internal name (`web-<hex>-<name>`, see
// hermes_cli/staged_uploads.py), not the name the user picked or dropped.
// Remember that original name here, keyed by the staged path, so the composer
// chip — and file.attach's `name`, which names the agent's copy — use it
// instead (getStagedFileDisplayName below). Electron never populates this
// map — it always attaches a real local path and derives the label from it.
const stagedFileDisplayNames = new Map<string, string>()

async function uploadFileBuffer(bytes: Uint8Array, filename: string, mimeType?: string): Promise<string> {
  const result = await api<{ path?: string }>({
    path: '/api/chat/file-upload',
    method: 'POST',
    upload: { bytes, contentType: mimeType || 'application/octet-stream', filename: filename || 'upload' }
  })

  const path = result?.path ?? ''

  if (path && filename) {
    stagedFileDisplayNames.set(path, filename)
  }

  return path
}

async function uploadPickedFile(file: File): Promise<string> {
  const buffer = await file.arrayBuffer()

  return uploadFileBuffer(new Uint8Array(buffer), file.name, file.type)
}

function acceptAttrFromFilters(filters?: Array<{ name: string; extensions: string[] }>): string {
  if (!filters?.length) {
    return ''
  }

  return filters
    .flatMap(filter => filter.extensions)
    .filter(Boolean)
    .map(ext => `.${ext.replace(/^\./, '')}`)
    .join(',')
}

// Drives a throwaway <input type=file> to get real File handles out of the
// browser (the only picker surface a web page has). There is no 'cancel'
// event on <input type=file>; the standard workaround is to treat the
// window regaining focus after the native dialog closes as "done" — the
// 'change' event (when files WERE picked) fires before that focus event in
// every evergreen browser, and the settled guard makes the race harmless
// either way.
function pickBrowserFiles(options?: { multiple?: boolean; filters?: Array<{ extensions: string[]; name: string }> }): Promise<File[]> {
  return new Promise(resolve => {
    const input = document.createElement('input')

    input.type = 'file'
    input.style.position = 'fixed'
    input.style.top = '-1000px'
    input.style.left = '-1000px'

    if (options?.multiple !== false) {
      input.multiple = true
    }

    const accept = acceptAttrFromFilters(options?.filters)

    if (accept) {
      input.accept = accept
    }

    let settled = false

    const finish = (files: File[]) => {
      if (settled) {
        return
      }

      settled = true
      window.removeEventListener('focus', onWindowFocus)
      input.remove()
      resolve(files)
    }

    const onWindowFocus = () => {
      // The native picker's own focus-return races the 'change' event in a
      // few browsers; give 'change' a beat to win before treating this as a
      // cancel.
      setTimeout(() => finish(input.files ? Array.from(input.files) : []), 300)
    }

    input.addEventListener('change', () => finish(input.files ? Array.from(input.files) : []))
    window.addEventListener('focus', onWindowFocus)
    document.body.appendChild(input)
    input.click()
  })
}

function connection(profile?: string | null) {
  return {
    baseUrl: BASE_URL,
    // 'remote' routes fs/git/media through the gateway REST API
    // (src/lib/desktop-fs.ts) instead of the missing Electron bridge.
    mode: 'remote' as const,
    remoteKind: 'url' as const,
    authMode: 'token' as const,
    isFullscreen: false,
    nativeOverlayWidth: 0,
    windowButtonPosition: null,
    token: TOKEN,
    wsUrl: WS_URL,
    logs: [] as string[],
    ...(profile ? { profile } : {})
  }
}

const READY_BOOT = {
  error: null,
  fakeMode: false,
  message: 'Backend ready',
  phase: 'ready',
  progress: 100,
  running: false,
  timestamp: Date.now()
}

// The active API request profile, as a spreadable `api()` fragment.
//
// A named profile is a DIFFERENT HERMES_HOME on the same backend, so every
// profile-scoped route below must carry it or the call silently targets the
// serving process's own home. store/profile pushes $activeGatewayProfile into
// api/client's request-profile state on every (connection, profile) change,
// and this reads that same single source rather than importing the store —
// the shim evaluates before the app's module graph, and a store import here
// would pull the whole app in at bridge-install time.
//
// normalizeProfileKey turns "no profile" into the literal 'default'; the
// backend's _is_current_profile() treats only ''/null/'current' as "my own
// home", so 'default' is dropped here rather than sent, keeping a
// single-profile install byte-identical to before.
function activeProfileScope(): { profile?: string } {
  const profile = getApiRequestProfile()

  return profile && profile !== 'default' ? { profile } : {}
}

// Electron's counterpart (electron/vscode-marketplace.ts) runs this same
// query from the MAIN process; the gallery API sends
// `Access-Control-Allow-Origin: *` (verified live), so the browser can call
// it directly with no backend proxy and no new /api/* route. Mirrors
// searchMarketplaceThemes()'s filters/flags/icon-theme exclusion exactly so
// results match the Electron build byte-for-byte.
//
// themes.fetchMarketplace (theme INSTALL) is implemented below: the `.vsix`
// CDN asset host (`<publisher>.gallerycdn.vsassets.io`) was verified to send
// `Access-Control-Allow-Origin: *` independently of the gallery query host —
// a separate origin, so it could not be assumed — and to expose
// `Content-Length`, which lets the size cap be enforced before the body is
// read. Zip parsing lives in lib/vsix-archive.ts.
interface MarketplaceSearchItem {
  extensionId: string
  displayName: string
  publisher: string
  description: string
  installs: number
}

const GALLERY_QUERY_URL = 'https://marketplace.visualstudio.com/_apis/public/gallery/extensionquery'

/** POST an ExtensionQuery payload and return the parsed gallery response. */
async function queryGallery(payload: unknown): Promise<Record<string, unknown>> {
  const res = await fetch(GALLERY_QUERY_URL, {
    body: JSON.stringify(payload),
    headers: {
      Accept: 'application/json;api-version=3.0-preview.1',
      'Content-Type': 'application/json'
    },
    method: 'POST'
  })

  if (!res.ok) {
    throw new Error(`VS Code Marketplace request failed: ${res.status}`)
  }

  const responseText = await res.text()

  return responseText ? JSON.parse(responseText) : {}
}

function looksLikeIconTheme(extension: {
  tags?: unknown
  displayName?: unknown
  shortDescription?: unknown
}): boolean {
  const tags = (Array.isArray(extension.tags) ? extension.tags : []).map(tag => String(tag).toLowerCase())

  if (tags.includes('icon-theme') || tags.includes('product-icon-theme')) {
    return true
  }

  const text = `${extension.displayName ?? ''} ${extension.shortDescription ?? ''}`.toLowerCase()

  return /\b(icon theme|file icons?|product icons?|icon pack|fileicons)\b/.test(text)
}

async function searchMarketplaceThemes(query: string): Promise<MarketplaceSearchItem[]> {
  const trimmedQuery = String(query || '').trim()
  const pageSize = 20

  // FilterType: 8=Target, 5=Category, 10=SearchText, 12=ExcludeWithFlags.
  const criteria: Array<{ filterType: number; value: string }> = [
    { filterType: 8, value: 'Microsoft.VisualStudio.Code' },
    { filterType: 5, value: 'Themes' },
    { filterType: 12, value: '4096' } // Exclude unpublished (Unpublished = 0x1000).
  ]

  if (trimmedQuery) {
    criteria.push({ filterType: 10, value: trimmedQuery })
  }

  const json = await queryGallery({
    // Over-fetch so the icon-theme filter below still leaves a full page.
    filters: [{ criteria, pageNumber: 1, pageSize: Math.min(pageSize * 2, 50), sortBy: 4, sortOrder: 0 }],
    // IncludeStatistics (0x100) | IncludeLatestVersionOnly (0x200) | IncludeCategoryAndTags (0x4).
    flags: 772
  })

  const results = (json as { results?: Array<{ extensions?: Array<Record<string, unknown>> }> }).results
  const extensions: Array<Record<string, unknown>> = results?.[0]?.extensions ?? []

  return extensions
    .filter(extension => !looksLikeIconTheme(extension))
    .slice(0, pageSize)
    .map(extension => {
      const publisher = (extension.publisher ?? {}) as { publisherName?: string; displayName?: string }
      const publisherName = publisher.publisherName ?? ''
      const stats = Array.isArray(extension.statistics) ? extension.statistics : []

      const installStat = stats.find(
        (stat): stat is { statisticName?: string; value?: number } =>
          Boolean(stat) && typeof stat === 'object' && (stat as { statisticName?: string }).statisticName === 'install'
      )

      return {
        extensionId: `${publisherName}.${extension.extensionName as string}`,
        displayName: (extension.displayName as string) || (extension.extensionName as string),
        publisher: publisher.displayName || publisherName,
        description: (extension.shortDescription as string) || '',
        installs: Math.round(installStat?.value ?? 0)
      }
    })
}

// ── VS Code Marketplace theme install (themes.fetchMarketplace) ────────────
// Mirrors electron/vscode-marketplace.ts's fetchMarketplaceThemes(): resolve
// the latest version's `.vsix` URL through the same gallery query API, GET
// the archive, and read out `extension/package.json` plus the color-theme
// JSON files it names. Nothing from the archive is executed; see
// lib/vsix-archive.ts for the security posture.
//
// The one Electron-vs-browser difference is the decompressor: `zlib
// .inflateRawSync` becomes `DecompressionStream('deflate-raw')` (Chrome/Edge
// 100+, Firefox 113+, Safari 16.4+). An older browser gets a clear thrown
// error, which src/themes/install.ts already surfaces to the user — the same
// honest-failure posture the absent member had, never a silent empty result.

const VSIX_ASSET_TYPE = 'Microsoft.VisualStudio.Services.VSIXPackage'
// Same ceiling as Electron's MAX_VSIX_BYTES. Themes are tiny; this is paranoia.
const MAX_VSIX_BYTES = 40 * 1024 * 1024
const MARKETPLACE_ID_RE = /^[\w-]+\.[\w-]+$/

/** Resolve `{ displayName, vsixUrl }` for the latest version of `id`. */
async function resolveMarketplaceExtension(id: string): Promise<{ displayName: string; vsixUrl: string }> {
  const json = await queryGallery({
    // FilterType 7 = ExtensionName (the full publisher.extension id).
    filters: [{ criteria: [{ filterType: 7, value: id }], pageNumber: 1, pageSize: 1 }],
    // IncludeFiles | IncludeVersionProperties | IncludeAssetUri |
    // IncludeCategoryAndTags | IncludeLatestVersionOnly = 914.
    flags: 914
  })

  const results = (json as { results?: Array<{ extensions?: Array<Record<string, unknown>> }> }).results
  const extension = results?.[0]?.extensions?.[0]

  if (!extension) {
    throw new Error(`Extension "${id}" was not found on the Marketplace.`)
  }

  const versions = extension.versions as Array<{ files?: Array<{ assetType?: string; source?: string }> }> | undefined
  const version = versions?.[0]

  if (!version) {
    throw new Error(`Extension "${id}" has no published versions.`)
  }

  const asset = (version.files ?? []).find(file => file.assetType === VSIX_ASSET_TYPE)

  if (!asset?.source) {
    throw new Error(`Could not find a downloadable package for "${id}".`)
  }

  return { displayName: (extension.displayName as string) || id, vsixUrl: asset.source }
}

/**
 * Download a `.vsix`, refusing anything past MAX_VSIX_BYTES. The declared
 * Content-Length is checked first (the CDN exposes it cross-origin, verified),
 * but it is advisory on a cross-origin response, so the streamed body is
 * counted as well and the read is aborted the moment it passes the cap.
 */
async function downloadVsix(url: string): Promise<Uint8Array> {
  const res = await fetch(url, { method: 'GET' })

  if (!res.ok) {
    throw new Error(`Marketplace download failed (${res.status}).`)
  }

  const declared = Number(res.headers.get('content-length') ?? Number.NaN)

  if (Number.isFinite(declared) && declared > MAX_VSIX_BYTES) {
    throw new Error('Extension package exceeded the size limit.')
  }

  const reader = res.body?.getReader()

  if (!reader) {
    throw new Error('Marketplace download returned an unreadable response.')
  }

  const chunks: Uint8Array[] = []
  let total = 0

  for (;;) {
    const { done, value } = await reader.read()

    if (done) {
      break
    }

    total += value.length

    if (total > MAX_VSIX_BYTES) {
      await reader.cancel()

      throw new Error('Extension package exceeded the size limit.')
    }

    chunks.push(value)
  }

  const out = new Uint8Array(total)
  let cursor = 0

  for (const chunk of chunks) {
    out.set(chunk, cursor)
    cursor += chunk.length
  }

  return out
}

async function fetchMarketplaceThemes(id: string): Promise<DesktopMarketplaceThemeResult> {
  const trimmed = String(id || '').trim()

  if (!MARKETPLACE_ID_RE.test(trimmed)) {
    throw new Error('Expected a Marketplace id like "publisher.extension".')
  }

  const { displayName, vsixUrl } = await resolveMarketplaceExtension(trimmed)
  const themes = await extractVsixThemes(await downloadVsix(vsixUrl))

  return { displayName, extensionId: trimmed, themes }
}

// ── Local Models plumbing (localModelsEnabled) ──────────────────────────────
// Electron's member is a LAUNCH-FLAG fact (--local), deliberately decoupled
// from whether the backend actually has local models configured — see the
// doc comment on $localModelsEnabled in store/local-models-flag.ts. The web
// build has no launch-flag equivalent (no separate opt-in build a user
// starts), so the only honest signal here is the backend route itself:
// GET /api/local-models/status -> { enabled: boolean, ... }.
//
// $localModelsEnabled reads window.hermesDesktop?.localModelsEnabled exactly
// ONCE at its own module-import time (matching Electron's "can't change
// mid-session" contract), so mutating this bridge field after the fact does
// nothing on its own — the correction below updates the store directly, the
// same thing a real launch-flag reader would have produced had it been true
// from the start. Safe default (false) until the async read resolves; a
// rejecting fetch leaves the store at that safe default rather than throwing
// unhandled.
async function correctLocalModelsEnabledFlag(): Promise<void> {
  try {
    const status = await api<{ enabled?: boolean }>({ path: '/api/local-models/status' })

    if (status?.enabled) {
      const { $localModelsEnabled } = await import('@/store/local-models-flag')

      $localModelsEnabled.set(true)
    }
  } catch (err) {
    console.warn('[web-bridge-shim] could not read /api/local-models/status; local models stay hidden', err)
  }
}

// ── Gateway file download (file-tree "Download") ────────────────────────────
// Electron's saveGatewayFile (electron/main.ts) fetches /api/fs/download from
// the main process, prompts a native save dialog, and streams the bytes to the
// chosen destination — returning the chosen path. A browser tab has no save
// dialog and no filesystem access, so the honest equivalent is a REAL browser
// download: fetch the bytes with this shim's own token/credentials contract
// and trigger them through an object URL + `<a download>`, exactly like
// hooks/use-image-download.ts's startBrowserDownload does for generated
// images. `path` cannot be reported back (no browser API exposes where the
// browser saved it), so the resolved shape omits it — see the `Interpretation:`
// note on t_a017ac79. No caller reads `path`; store/file-actions.ts's
// downloadRemoteFile only checks `canceled`/`saved`.
interface GatewayFileSavePayload {
  connectionId?: null | string
  path: string
  profile?: null | string
  sessionId?: string
  suggestedName?: string
}

// Basename without node's `path` module (this file ships to the browser).
function basenameOf(rawPath: string): string {
  return rawPath.split(/[\\/]/).filter(Boolean).pop() || ''
}

// Browser-safe port of electron/gateway-file-download.ts's
// filenameFromContentDisposition: same RFC 5987 `filename*` preference, same
// reduction to a basename (a hostile header can't redirect the save), no
// node:path dependency.
function filenameFromContentDisposition(value: null | string): string {
  const text = String(value || '')
  const encoded = text.match(/filename\*=(?:UTF-8'')?([^;]+)/i)?.[1]
  const plain = text.match(/filename="?([^";]+)"?/i)?.[1]
  const raw = (encoded || plain || '').trim()

  if (!raw) {
    return ''
  }

  try {
    return basenameOf(decodeURIComponent(raw))
  } catch {
    return basenameOf(raw)
  }
}

// Fetches the response headers through api() under its 30s ceiling. api()
// clears the timer as soon as it returns the raw Response, matching Electron's
// downloadViaTokenToFile behavior: a large body transfer must not trip the
// connection timeout after the server has already answered.
async function fetchGatewayFileBlob(url: URL): Promise<{ blob: Blob; contentDisposition: null | string }> {
  const res = await api<Response>({ path: `${url.pathname}${url.search}` }, 'response')

  return { blob: await res.blob(), contentDisposition: res.headers.get('content-disposition') }
}

async function saveGatewayFile(
  payload: GatewayFileSavePayload
): Promise<{ canceled?: boolean; path?: string; saved: boolean }> {
  const filePath = String(payload.path || '').trim()

  if (!filePath) {
    throw new Error('Missing gateway file path')
  }

  const url = new URL('/api/fs/download', BASE_URL)

  url.searchParams.set('path', filePath)

  if (payload.sessionId) {
    url.searchParams.set('session_id', payload.sessionId)
  }

  const profile = String(payload.profile ?? '').trim()

  // Same 'default' == "my own home" normalization as activeProfileScope, but
  // sourced from the caller's payload rather than the store: this call
  // travels with an explicit profile (media.ts sends `origin?.profile ??
  // conn?.profile`) that can legitimately differ from the globally active
  // profile — e.g. a Bot session running under another profile.
  if (profile && profile !== 'default') {
    url.searchParams.set('profile', profile)
  }

  const { blob, contentDisposition } = await fetchGatewayFileBlob(url)
  const suggested = String(payload.suggestedName || '').trim()
  const filename = filenameFromContentDisposition(contentDisposition) || suggested || basenameOf(filePath) || 'download'

  const objectUrl = URL.createObjectURL(blob)
  const anchor = document.createElement('a')

  anchor.href = objectUrl
  anchor.download = filename
  anchor.rel = 'noopener noreferrer'
  document.body.appendChild(anchor)

  try {
    anchor.click()
  } finally {
    anchor.remove()
    // Delayed, not synchronous: some browsers read the anchor's href
    // asynchronously relative to click()'s return (same reasoning as
    // use-image-download.ts's startBrowserDownload).
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 30_000)
  }

  return { saved: true }
}

// A non-2xx answer from api(). Same message as the plain Error it replaces
// (callers and toasts see identical text); `status` lets bridge members tell
// "route not mounted" (404) apart from a real failure without parsing it.
class HermesApiStatusError extends Error {
  readonly status: number

  constructor(path: string, status: number) {
    super(`Hermes API ${path} failed: ${status}`)
    this.name = 'HermesApiStatusError'
    this.status = status
  }
}

function isApiStatus(error: unknown, status: number): boolean {
  return error instanceof HermesApiStatusError && error.status === status
}

async function api<T>(request: SpikeApiRequest, responseType: 'json' | 'response' = 'json'): Promise<T> {
  const url = new URL(request.path, BASE_URL)

  if (request.profile) {url.searchParams.set('profile', request.profile)}

  const headers: Record<string, string> = {}

  if (TOKEN) {headers['X-Hermes-Session-Token'] = TOKEN}

  let body: BodyInit | undefined

  if (request.upload) {
    const form = new FormData()
    const bytes = request.upload.bytes instanceof Uint8Array ? request.upload.bytes : new Uint8Array(request.upload.bytes)
    form.append(
      'file',
      new Blob([Uint8Array.from(bytes)], { type: request.upload.contentType ?? 'application/octet-stream' }),
      request.upload.filename
    )
    body = form
  } else if (request.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(request.body)
  }

  // Mirror electron/hardening.ts DEFAULT_FETCH_TIMEOUT_MS: Electron main
  // clamps every hermesApi call to a 30s fallback even when the caller sets
  // no timeoutMs. This shim used to only arm the abort timer when timeoutMs
  // was explicitly set, so on the web-served desktop the ~60 api/*.ts exports
  // with no timeoutMs had NO ceiling at all — a stalled socket never
  // rejected, so useQuery's isError never flipped and the panel spun forever
  // with no retry affordance. A per-call timeoutMs now only RAISES the
  // budget above this default, matching Electron semantics exactly.
  const DEFAULT_FETCH_TIMEOUT_MS = 30_000
  const timeoutMs = request.timeoutMs ?? DEFAULT_FETCH_TIMEOUT_MS
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), timeoutMs)

  try {
    const res = await fetch(url, {
      method: request.method ?? (body ? 'POST' : 'GET'),
      headers,
      body,
      signal: controller.signal,
      credentials: 'include'
    })

    if (!res.ok) {throw new HermesApiStatusError(request.path, res.status)}

    if (responseType === 'response') {
      return res as T
    }

    const text = await res.text()

    return (text ? JSON.parse(text) : undefined) as T
  } finally {
    clearTimeout(timer)
  }
}

// ── Desktop-plugin door ─────────────────────────────────────────────────────
// Electron answers these five members from its main process (electron/fs-ipc.ts
// + electron/desktop-plugin-install.ts). A browser tab has no main process, so
// they proxy to the opt-in `fork-web-desktop-bridge` backend plugin:
//   GET  desktop-plugins-root / agent-plugins-root  -> { path }
//   GET  read-plugin-source?path=                    -> HermesReadFileTextResult
//   POST probe { identifier }                        -> PluginProbeResult
//   POST desktop-install { identifier, force }       -> DesktopPluginInstallResult
// all under /api/plugins/fork-web-desktop-bridge/, token-gated like every /api route
// (api() carries the session token and the 30s timeout ceiling).
//
// The plugin is opt-in, so every member must survive a backend that does not
// mount these routes (plugin disabled, or an older backend) — a 404 — without
// throwing into a caller that has no catch and without a request storm:
//  - desktopPluginsRoot/agentPluginsRoot resolve to '' — the "no root" value
//    contrib/runtime-loader.ts's diskRoots() and the onboarding runbook already
//    treat as absent. They never reject (onboarding/setup-profile.ts awaits
//    desktopPluginsRoot() with no catch). A 404 latches `bridgeAbsent` for the
//    page's lifetime so the loader's 5s poll stops re-requesting a route that
//    is not there; any later successful bridge call (e.g. a probe after the
//    user enabled the plugin) clears it.
//  - probePluginRepo/installDesktopPlugin resolve to `{ ok: false, error }`,
//    matching the IPC handlers: plugin-install-modal.tsx calls both with no
//    catch, so a rejection would strand the dialog in its probing state.
//  - readPluginSource DOES reject on any non-2xx (403 outside the plugin
//    roots, 404 missing, 413 over 16 MiB): the loader must see a real failure,
//    never a partial or empty source to evaluate.
//
// Profile: desktopPluginsRoot and installDesktopPlugin deliberately send NO
// profile. Electron's desktop-plugin root is app-level ("a desktop plugin
// extends this app, not an agent" — fs-ipc.ts), and the install target must
// be the very root the scan reads. agentPluginsRoot IS profile-scoped in
// Electron (<HERMES_HOME>/profiles/<p>/plugins), so it carries the active
// request profile like the shim's other profile-scoped calls.
const BRIDGE_API = '/api/plugins/fork-web-desktop-bridge'
const BRIDGE_NOT_ENABLED = 'The fork-web-desktop-bridge plugin is not enabled on this backend.'

// Git clone + validation server-side budgets ~60s; the 30s api() default would
// abort a legitimate slow clone first.
const BRIDGE_GIT_TIMEOUT_MS = 90_000

let bridgeAbsent = false
let bridgeRootWarned = false

interface SpikePathResult {
  path?: unknown
}

async function bridgePluginsRoot(route: string, scope: { profile?: string }): Promise<string> {
  if (bridgeAbsent) {
    return ''
  }

  try {
    const result = await api<SpikePathResult | undefined>({ path: `${BRIDGE_API}/${route}`, ...scope })
    bridgeAbsent = false

    return typeof result?.path === 'string' ? result.path : ''
  } catch (error) {
    if (isApiStatus(error, 404)) {
      bridgeAbsent = true
    } else if (!bridgeRootWarned) {
      // Transient (5xx, timeout, offline): '' this pass, the next poll retries.
      // Warn once, not on every 5s tick.
      bridgeRootWarned = true
      console.warn(`[web-bridge-shim] ${route} unavailable; on-disk desktop plugins skipped`, error)
    }

    return ''
  }
}

const desktopPluginsRoot = (): Promise<string> => bridgePluginsRoot('desktop-plugins-root', {})

const agentPluginsRoot = (): Promise<string> => bridgePluginsRoot('agent-plugins-root', activeProfileScope())

// Rejects on every non-2xx (see above): api() throws HermesApiStatusError, so
// a 413/403/404 reaches the loader as a real failure with `status` attached.
const readPluginSource = (filePath: string): Promise<SpikeReadFileTextResult> =>
  api<SpikeReadFileTextResult>({ path: `${BRIDGE_API}/read-plugin-source?path=${encodeURIComponent(filePath)}` })

function bridgeFailureMessage(error: unknown): string {
  if (isApiStatus(error, 404)) {
    return BRIDGE_NOT_ENABLED
  }

  return error instanceof Error ? error.message : String(error)
}

function pluginIdentifier(payload: { identifier?: string; repo?: string } | undefined): string {
  return String(payload?.identifier || payload?.repo || '').trim()
}

const probePluginRepo = async (payload: { identifier?: string; repo?: string }): Promise<SpikePluginProbeResult> => {
  try {
    const result = await api<SpikePluginProbeResult>({
      path: `${BRIDGE_API}/probe`,
      method: 'POST',
      body: { identifier: pluginIdentifier(payload) },
      timeoutMs: BRIDGE_GIT_TIMEOUT_MS
    })

    bridgeAbsent = false

    return { ...result, warnings: result.warnings ?? [] }
  } catch (error) {
    return { ok: false, agent: false, desktop: false, warnings: [], error: bridgeFailureMessage(error) }
  }
}

const installDesktopPlugin = async (payload: {
  identifier?: string
  repo?: string
  force?: boolean
}): Promise<SpikeDesktopPluginInstallResult> => {
  try {
    const result = await api<SpikeDesktopPluginInstallResult>({
      path: `${BRIDGE_API}/desktop-install`,
      method: 'POST',
      body: { identifier: pluginIdentifier(payload), force: Boolean(payload?.force) },
      timeoutMs: BRIDGE_GIT_TIMEOUT_MS
    })

    bridgeAbsent = false

    return result
  } catch (error) {
    return { ok: false, error: bridgeFailureMessage(error) }
  }
}

// >>> FORK ANCHOR: web-desktop-plugin-removal <<<
const removeDesktopPlugin = createWebDesktopPluginRemoval(api, BRIDGE_API, bridgeFailureMessage)
// <<< FORK ANCHOR >>>

// ── OS/browser notifications ────────────────────────────────────────────────
// Electron's real bridge shows notifications via `new Notification()` in the
// main process and wires click/action back over IPC (hermes:focus-session,
// hermes:notification-action, hermes:notification-activate). This is the
// browser-native equivalent:
//   - action buttons require a ServiceWorkerRegistration.showNotification()
//     (the plain `new Notification()` constructor silently ignores `actions`
//     in every browser), so a tiny SW (public/notification-sw.js) is
//     registered lazily and relays 'notificationclick' back via postMessage.
//   - without a SW (registration fails, or the browser lacks SW support at
//     all — e.g. Safari), degrade to a body-click-only Notification — still
//     useful, just without buttons.
//   - permission is asked for on first real (non-test) notify() attempt, not
//     eagerly at load: an unprompted permission popup on first paint is a
//     bad first impression and most browsers rate-limit/auto-deny silent
//     permission requests made outside a user gesture.
interface NotifyPayload {
  actions?: { id: string; text: string; activate?: string }[]
  activate?: string
  body?: string
  icon?: string
  kind?: string
  notifyId?: string
  sessionId?: string
  silent?: boolean
  tag?: string
  title?: string
}

interface NotificationActionPayload {
  actionId: string
  sessionId?: string
}

interface NotificationActivatePayload {
  actionId?: string
  activate?: string
  notifyId?: string
  tag?: string
}

type FocusSessionCallback = (sessionId: string) => void

const focusSessionCallbacks = new Set<FocusSessionCallback>()
const notificationActionCallbacks = new Set<(payload: NotificationActionPayload) => void>()
const notificationActivateCallbacks = new Set<(payload: NotificationActivatePayload) => void>()

function subscribe<T>(set: Set<T>, callback: T): () => void {
  set.add(callback)

  return () => set.delete(callback)
}

// Collapse duplicate kind+session/tag notifications the same way Electron's
// isDuplicateNotification() does for multiple full windows — here it guards
// against the renderer's own per-tab throttle racing a second browser tab
// open on the same origin.
const DEDUPE_WINDOW_MS = 4000
const recentlyShown = new Map<string, number>()

function isDuplicate(key: string): boolean {
  const now = Date.now()

  for (const [k, at] of recentlyShown) {
    if (now - at >= DEDUPE_WINDOW_MS) {
      recentlyShown.delete(k)
    }
  }

  if (recentlyShown.has(key)) {
    return true
  }

  recentlyShown.set(key, now)

  return false
}

let swRegistrationPromise: Promise<ServiceWorkerRegistration | null> | null = null

// Route relayed SW clicks into the same callback sets onFocusSession /
// onNotificationAction / onNotificationActivate feed from the Electron path,
// so use-desktop-integrations.ts needs no web-specific branch at all.
function handleServiceWorkerMessage(event: MessageEvent) {
  const message = event.data as { actionId?: string; data?: NotifyPayload; source?: string } | undefined

  if (!message || message.source !== 'hermes-notification-sw') {
    return
  }

  const payload = message.data ?? {}
  const actionId = message.actionId

  if (!actionId && payload.sessionId) {
    for (const cb of focusSessionCallbacks) {cb(payload.sessionId)}

    return
  }

  // Approvals keep the session-scoped action channel — mirrors main.ts's
  // 'action' handler: sessionId present, no notifyId/activate → approval.
  if (actionId && payload.sessionId && !payload.notifyId && !payload.activate) {
    for (const cb of notificationActionCallbacks) {cb({ actionId, sessionId: payload.sessionId })}

    return
  }

  const action = payload.actions?.find(a => a.id === actionId)

  for (const cb of notificationActivateCallbacks) {
    cb({
      actionId,
      activate: action?.activate ?? payload.activate,
      notifyId: payload.notifyId,
      tag: payload.tag
    })
  }

  if (payload.sessionId) {
    for (const cb of focusSessionCallbacks) {cb(payload.sessionId)}
  }
}

async function ensureNotificationServiceWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!('serviceWorker' in navigator)) {
    return null
  }

  if (!swRegistrationPromise) {
    swRegistrationPromise = navigator.serviceWorker
      .register('/notification-sw.js')
      .catch(err => {
        console.warn('[web-bridge-shim] notification service worker registration failed', err)

        return null
      })

    navigator.serviceWorker.addEventListener('message', handleServiceWorkerMessage)
  }

  return swRegistrationPromise
}

async function getNotificationPermission(): Promise<'granted' | 'denied' | 'default' | 'unsupported'> {
  if (typeof Notification === 'undefined') {
    return 'unsupported'
  }

  return Notification.permission
}

async function requestNotificationPermission(): Promise<'granted' | 'denied' | 'default' | 'unsupported'> {
  if (typeof Notification === 'undefined') {
    return 'unsupported'
  }

  if (Notification.permission !== 'default') {
    return Notification.permission
  }

  try {
    return await Notification.requestPermission()
  } catch {
    return Notification.permission
  }
}

async function notify(payload: NotifyPayload): Promise<boolean> {
  if (typeof Notification === 'undefined') {
    return false
  }

  if (isDuplicate(`${payload.kind ?? ''}:${payload.sessionId ?? payload.tag ?? ''}`)) {
    return true
  }

  const permission = await requestNotificationPermission()

  if (permission !== 'granted') {
    return false
  }

  const actions = Array.isArray(payload.actions) ? payload.actions : []
  const data: NotifyPayload = { ...payload }

  const registration = await ensureNotificationServiceWorker()

  if (registration && 'showNotification' in registration) {
    try {
      await registration.showNotification(payload.title || 'Hermes', {
        body: payload.body || '',
        silent: Boolean(payload.silent),
        ...(payload.icon ? { icon: payload.icon } : {}),
        tag: payload.tag || payload.sessionId || undefined,
        data,
        // Cast: TS DOM lib's NotificationOptions omits `actions` in some lib
        // targets even though every evergreen browser (and the spec) supports
        // it on SW-shown notifications.
        ...(actions.length ? { actions: actions.map(a => ({ action: a.id, title: a.text })) } : {})
      } as NotificationOptions)

      return true
    } catch (err) {
      console.warn('[web-bridge-shim] showNotification via service worker failed, falling back', err)
    }
  }

  // No SW (unsupported browser, or registration/show failed): plain
  // Notification still delivers title/body/click, just without buttons.
  try {
    const plain = new Notification(payload.title || 'Hermes', {
      body: payload.body || '',
      silent: Boolean(payload.silent),
      ...(payload.icon ? { icon: payload.icon } : {}),
      tag: payload.tag || payload.sessionId || undefined
    })

    plain.onclick = () => {
      window.focus()
      plain.close()

      if (payload.sessionId) {
        for (const cb of focusSessionCallbacks) {cb(payload.sessionId)}
      }

      if (payload.activate || payload.notifyId) {
        for (const cb of notificationActivateCallbacks) {
          cb({ activate: payload.activate, notifyId: payload.notifyId, tag: payload.tag })
        }
      }
    }

    return true
  } catch (err) {
    console.warn('[web-bridge-shim] Notification constructor failed', err)

    return false
  }
}

const shim = {
  // ── boot path ────────────────────────────────────────────────────────────
  getConnection: async (profile?: string | null) => connection(profile),
  getBootProgress: async () => READY_BOOT,
  onBootProgress: unsub, // never fires — server is already up
  onBackendExit: unsub, // no child process to exit
  onConnectionApplied: unsub,
  onPowerResume: unsub,
  onWindowStateChanged: unsub,
  revalidateConnection: async () => ({ ok: true, rebuilt: false }),
  // Token mode: resolveGatewayWsUrl falls back to conn.wsUrl; keep mint cheap.
  getGatewayWsUrl: async (_profile?: null | string) => WS_URL,
  profile: {
    get: async () => ({ profile: null }),
    set: async (name: string | null) => ({ profile: name })
  },

  // ── data layer ───────────────────────────────────────────────────────────
  api,

  // ── gateway file download (file-tree "Download" context-menu item) ──────
  saveGatewayFile,

  // ── on-disk file reads (proxied over /api/fs/*) ─────────────────────────
  readDir: async (dirPath: string) =>
    api<SpikeReadDirResult>({ path: `/api/fs/list?path=${encodeURIComponent(dirPath)}` }),
  readFileText: async (filePath: string) =>
    api<SpikeReadFileTextResult>({ path: `/api/fs/read-text?path=${encodeURIComponent(filePath)}` }),

  // ── desktop-plugin door (fork-web-desktop-bridge backend plugin) ─────────────
  // desktopPluginsRoot / agentPluginsRoot / readPluginSource and the
  // probePluginRepo / installDesktopPlugin install door. See the
  // "Desktop-plugin door" block above for the routes and how each member
  // degrades when the opt-in backend plugin is not enabled.
  desktopPluginsRoot,
  agentPluginsRoot,
  readPluginSource,
  probePluginRepo,
  installDesktopPlugin,
  // >>> FORK ANCHOR: web-desktop-plugin-removal <<<
  removeDesktopPlugin,
  // <<< FORK ANCHOR >>>

  // ── first-render adjacents ───────────────────────────────────────────────
  onPreviewFileChanged: unsub,
  notify,
  getNotificationPermission,
  requestNotificationPermission,
  onFocusSession: (callback: FocusSessionCallback) => subscribe(focusSessionCallbacks, callback),
  onNotificationAction: (callback: (payload: NotificationActionPayload) => void) =>
    subscribe(notificationActionCallbacks, callback),
  onNotificationActivate: (callback: (payload: NotificationActivatePayload) => void) =>
    subscribe(notificationActivateCallbacks, callback),

  // ── recovery/error surfaces ──────────────────────────────────────────────
  // The boot-failure overlay calls these with `window.hermesDesktop?.method()`
  // — optional-chained on the OBJECT, not the method — so with a shim object
  // present they must exist or the error boundary trips on the recovery
  // surface itself (observed on the dev branch behind Traefik).
  getRecentLogs: async () => ({ path: '(web spike: no desktop.log)', lines: [] as string[] }),
  revealLogs: async () => ({ ok: false, path: '', error: 'not available in the web spike' }),
  reportRendererError: (_report: unknown) => {},
  // Same shape of bug, two more members: boot-failure-overlay's bundled-install
  // probe (`?.getBootstrapState()`) and its Retry/sign-in paths
  // (`?.resetBootstrap()`). Both are OBJECT-chained, so once boot fails —
  // e.g. the WebSocket is refused because the tab has no session token yet —
  // the overlay meant to SHOW the failure threw "getBootstrapState is not a
  // function" into the error boundary instead. The install overlay stays
  // gated by `onBootstrapEvent`, which must remain omitted; these two do not
  // reopen it. An inert snapshot: no bootstrap ever ran in the web build.
  getBootstrapState: async (): Promise<DesktopBootstrapState> => ({
    active: false,
    manifest: null,
    stages: {},
    error: null,
    log: [],
    startedAt: null,
    completedAt: null,
    setupChoice: null,
    unsupportedPlatform: null,
    bundled: false
  }),
  resetBootstrap: async () => ({ ok: true }),

  // ── updates namespace ────────────────────────────────────────────────────
  // Present so startUpdatePoller() (store/updates.ts) runs: it's the only
  // caller of refreshDesktopVersion(), which populates $desktopVersion — the
  // input for About and the dev branch's fork-build statusbar marker.
  // supported:false is the designed "updates don't apply here" answer.
  updates: {
    check: async () => ({ supported: false, reason: 'web spike: updates are managed on the server' }),
    apply: async () => ({ ok: false, error: 'not available in the web spike' }),
    getBranch: async () => ({ branch: '' }),
    setBranch: async (_name: string) => ({ branch: '' }),
    onProgress: unsub
  },

  // ── cheap browser natives ────────────────────────────────────────────────
  openExternal: async (url: string) => {
    window.open(url, '_blank', 'noopener,noreferrer')
  },
  // Uninstall settings call this unguarded for a win32 managed install; a tab cannot open
  // ms-settings: on the server's host, so it is inert rather than a TypeError.
  openAppsSettings: async () => {},
  // writeClipboard deliberately OMITTED → installClipboardShim early-returns,
  // native navigator.clipboard stays in charge.
  readClipboard: async () => {
    try {
      return await navigator.clipboard.readText()
    } catch {
      return ''
    }
  },
  fetchLinkTitle: async (_url: string) => '',
  requestMicrophoneAccess: async () => {
    try {
      await navigator.mediaDevices.getUserMedia({ audio: true })

      return true
    } catch {
      return false
    }
  },
  claimAmbientCue: async (_key: string) => true,
  touchBackend: async () => ({ ok: true }),
  sanitizeWorkspaceCwd: async (cwd?: null | string) => ({ cwd: cwd ?? '', sanitized: false }),
  selectPaths: async (options?: SpikeSelectPathsOptions) => {
    if (options?.directories) {
      // No File System Access API fallback attempted here — the in-app
      // RemoteFolderPicker dialog (browsed over the gateway's REST fs API)
      // already handles directory selection for the web build instead of
      // calling this bridge method. See selectDesktopPaths in
      // lib/desktop-fs.ts, which only reaches this branch for a file pick.
      return [] as string[]
    }

    const files = await pickBrowserFiles({ filters: options?.filters, multiple: options?.multiple !== false })
    const paths: string[] = []

    for (const file of files) {
      try {
        paths.push(await uploadPickedFile(file))
      } catch (err) {
        console.warn('[web-bridge-shim] selectPaths: could not stage picked file', file.name, err)
      }
    }

    return paths.filter(Boolean)
  },
  saveImageFromUrl: async (_url: string) => false,
  getPathForFile: (_file: File) => '',

  // ── composer images ──────────────────────────────────────────────────────
  // Pasted/dropped image bytes → a real path on the gateway host. Called by
  // use-composer-actions.attachImageBlob with `?.` on the OBJECT, so a missing
  // method here throws "saveImageBuffer is not a function" and every paste
  // fails. Non-image extensions (the .html artifact-staging callers in
  // lib/local-preview.ts and preview-artifact.tsx) have no browser equivalent:
  // throw a clear error so their existing catch surfaces a real toast rather
  // than silently handing back a file:// URL this browser can never open.
  saveImageBuffer: async (data: ArrayBuffer | Uint8Array, ext: string) => {
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data)
    const raw = String(ext || '.png').trim().toLowerCase()
    const suffix = raw.startsWith('.') ? raw : `.${raw}`
    const mimeType = IMAGE_MIME_BY_EXT[suffix]

    if (!mimeType) {
      throw new Error(`Staging ${suffix} files to disk is not supported in the browser build`)
    }

    const result = await api<{ path?: string }>({
      path: '/api/chat/image-upload',
      method: 'POST',
      body: {
        data_url: `data:${mimeType};base64,${bytesToBase64(bytes)}`,
        filename: `pasted${suffix}`
      }
    })

    return result?.path ?? ''
  },

  // Web-build counterpart to Electron's real filesystem path: the '+' Files
  // action and OS drops for NON-image files have raw browser bytes and no
  // local path (see selectPaths/getPathForFile above). Optional on the
  // HermesDesktop type — Electron never defines it since it always has a
  // real path already — so use-composer-actions.attachFileBlob checks for
  // it explicitly rather than relying on `?.` (same partial-shim trap
  // saveImageBuffer exists to close for images).
  saveFileBuffer: async (data: ArrayBuffer | Uint8Array, filename: string) => {
    const bytes = data instanceof Uint8Array ? data : new Uint8Array(data)

    return uploadFileBuffer(bytes, filename || 'upload')
  },

  // Web build only: the composer chip label should show the name the user
  // picked/dropped, not the staged path's internal timestamp/hash basename.
  // saveFileBuffer/selectPaths record the mapping as they stage each file;
  // attachToMain (use-composer-actions.ts) reads it back here to label the
  // chip. Undefined on Electron — real local paths already carry their true
  // name in the basename, so pathLabel(path) is correct there.
  getStagedFileDisplayName: (path: string) => stagedFileDisplayNames.get(path),

  // The server-side clipboard is the HOST's, not the browser user's, so
  // reading it would attach the wrong machine's image. The DOM paste event
  // already delivers real clipboard bytes to attachImageBlob; this only runs
  // as the composer's empty-paste fallback, where '' means "nothing to
  // attach" and is passed `{ silent: true }`.
  saveClipboardImage: async () => '',

  // ── connection-config surfaces (reachable, unsupported) ─────────────────
  // The profile rail's remote-override dialog and the Settings → Connections
  // registry editor both mount in the web build and call these UNGUARDED on
  // the object (`window.hermesDesktop.applyConnectionConfig(...)`), so a
  // partial shim throws "... is not a function" at click time. Connection and
  // OAuth state live in the Electron main process's desktop config — a
  // browser tab has no equivalent, and faking a success shape would make the
  // dialogs report a save/sign-in that never happened. Throw a clear error
  // instead: every call site wraps these in try/catch and surfaces the
  // message honestly (inline dialog error / notifyError toast), the same
  // honest-failure pattern as saveImageBuffer's non-image branch.
  applyConnectionConfig: async (_payload: unknown): Promise<never> => {
    throw new Error('Connection settings are managed on the server in the web build')
  },
  oauthLoginConnectionConfig: async (_remoteUrl: string): Promise<never> => {
    throw new Error('OAuth sign-in is not available in the web build')
  },
  oauthLogoutConnectionConfig: async (_remoteUrl: string): Promise<never> => {
    throw new Error('OAuth sign-out is not available in the web build')
  },
  // The remote-setup form (use-remote-probe / use-remote-connection-test)
  // calls these on the object. Answer with the documented "not reachable"
  // shapes so the form shows an honest inline error instead of throwing
  // "... is not a function": a browser tab cannot dial or register a second
  // gateway — the one it talks to is fixed by the server that served it.
  probeConnectionConfig: async (remoteUrl: string) => ({
    baseUrl: remoteUrl,
    reachable: false,
    authMode: 'unknown' as const,
    providers: [] as never[],
    version: null,
    error: 'Connecting to another gateway is not available in the web build'
  }),
  testConnectionConfig: async (_payload: unknown) => ({
    ok: false,
    reachable: false,
    error: 'Connecting to another gateway is not available in the web build'
  }),

  getVersion: async () => {
    // Injected by vite.config.web.ts `define` (real git provenance of the
    // served checkout); absent if an older config serves this file.
    const info =
      typeof __HERMES_WEB_BUILD_INFO__ !== 'undefined'
        ? __HERMES_WEB_BUILD_INFO__
        : { branch: '', commit: '', dirty: false }

    return {
      appVersion: 'web-spike',
      electronVersion: '',
      nodeVersion: '',
      platform: 'web',
      hermesRoot: '',
      // Fork-build marker inputs (dev branch feature; harmless extras on main).
      buildSource: 'local',
      buildBranch: info.branch,
      buildCommit: info.commit,
      buildDirty: info.dirty
    }
  },

  // Module-init platform facts — force the browser answer, not the UA sniff.
  glassSupported: false,
  translucencySupported: false,

  // Build-identity signal — see ForkDesktopApi.isWebBuild's doc comment
  // (fork/desktop-api.d.ts). Distinguishes "this build has no mcpOauth
  // because it's the web shim" from "this is an OLD Electron preload that
  // predates the mcpOauth member" — the two need opposite fallback behavior
  // in completeMcpDesktopOAuth (lib/mcp-dashboard-oauth.ts).
  isWebBuild: true,

  // ── theme marketplace (search + install) ────────────────────────────────
  themes: {
    fetchMarketplace: fetchMarketplaceThemes,
    searchMarketplace: searchMarketplaceThemes
  },

  // ── local models: safe default, corrected async below (no launch flag) ──
  localModelsEnabled: false

  // OMITTED ON PURPOSE (consumers optional-chained/feature-gated): terminal,
  // git, petOverlay, hud, quickEntry, wakeIndicator, zoom, uninstall,
  // introReveal, minimizeToTray, getConnectionFor,
  // mcpOauth (browser popup fallback lives in lib/mcp-dashboard-oauth.ts
  // instead — no loopback listener possible from a tab), cloud, connections,
  // settings, findInPage*, onBootstrapEvent (the install overlay's sentinel —
  // getBootstrapState/resetBootstrap are present as inert stubs above because
  // the boot-FAILURE overlay object-chains them; the install overlay itself
  // still bails on the missing onBootstrapEvent), readFileDataUrl, openSessionWindow/openWindow,
  // writeClipboard, setActiveWork, setTranslucency, battery,
  // watchPreviewFile/watchDirectory/stopPreviewFileWatch, contextMenu*, and
  // the REMAINING oauth*/ssh*/connection-config surfaces (getConnectionConfig
  // stays omitted — it is the sentinel that gates Settings → Gateway and the
  // boot-failure overlay; applyConnectionConfig + oauthLoginConnectionConfig
  // above are the two reachable exceptions).
  //
  // readFileDataUrl in particular MUST stay omitted: desktop-fs's
  // readDesktopFileDataUrlLocalFirst tries the bridge before the gateway, so
  // defining it would shadow the remote /api/fs/read-data-url read that makes
  // composer thumbnails work here.
  //
  // watchPreviewFile/watchDirectory are optional on the loader's own contract
  // (`desktop.watchPreviewFile?.()`/`desktop.watchDirectory?.()`, wrapped in
  // try/catch) — omitting them costs live hot-reload of an edited plugin.js
  // and hands folder-churn detection to runtime-loader.ts's 5s poll fallback
  // instead of a push notification; disk plugins (account-limits included)
  // still discover and load correctly on the initial scan/poll via
  // desktopPluginsRoot/agentPluginsRoot + readDir/readPluginSource above —
  // when the fork-web-desktop-bridge backend plugin is enabled. Without it those
  // members answer '' / { ok: false } (see the "Desktop-plugin door" block)
  // and the disk door stays empty, as before. reconcileDesktopPlugins and
  // openDir remain omitted: the bridge plugin serves no route for them and
  // every caller optional-chains the method.
}

;(window as unknown as { hermesDesktop: unknown }).hermesDesktop = shim

// Fire-and-forget: corrects $localModelsEnabled once the backend answers.
// Must run AFTER window.hermesDesktop is assigned (the store import chain
// eventually reads it), and must never block first paint.
void correctLocalModelsEnabledFlag()

export {}
