import { act, cleanup, render, screen } from '@testing-library/react'
import { atom, type WritableAtom } from 'nanostores'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ProfileGroupHeaderSlot } from '@/app/chat/sidebar/gateway-groups'
import { type ProfileGroupRoute, SIDEBAR_PROFILE_GROUP_HEADER_AREA } from '@/app/routes'
import { registry } from '@/contrib/registry'
import type { SessionInfo } from '@/hermes'
import type * as ProjectsModule from '@/store/projects'
import { $sessions } from '@/store/session'
import { $removedSessionIds, tombstoneSessions, untombstoneSessions } from '@/store/session-removal'
import { type SessionTileDelegate, setSessionTileDelegate } from '@/store/session-states'
import { $portalShell } from '@/store/shell-variant'
import type * as ShellVariantModule from '@/store/shell-variant'
import { $archivedSessions } from '@/store/sidebar-archive'
import type * as SidebarArchiveModule from '@/store/sidebar-archive'

import { profileGroupSessionIds } from './profile-group-sessions'
import { forkHost } from './sdk-host'

vi.mock('@/store/shell-variant', async importOriginal => ({
  ...(await importOriginal<typeof ShellVariantModule>()),
  $portalShell: atom(false)
}))

vi.mock('@/i18n', () => ({
  useI18n: () => ({ t: { sidebar: { dateDivider: { today: 'Today', yesterday: 'Yesterday' } } } })
}))
vi.mock('@/store/projects', async importOriginal => {
  const { atom } = await import('nanostores')

  return {
    ...(await importOriginal<typeof ProjectsModule>()),
    $projectTree: atom([]),
    refreshProjectTree: vi.fn(() => Promise.resolve())
  }
})
vi.mock('@/store/sidebar-archive', async importOriginal => {
  const { atom } = await import('nanostores')

  return {
    ...(await importOriginal<typeof SidebarArchiveModule>()),
    $archivedSessions: atom([]),
    loadArchivedSessions: vi.fn(() => Promise.resolve())
  }
})

const session = (id: string, extra: Partial<SessionInfo> = {}): SessionInfo => ({ id, ...extra }) as SessionInfo
const portal = $portalShell as unknown as WritableAtom<boolean>

afterEach(() => {
  cleanup()
  portal.set(false)
  $sessions.set([])
  $removedSessionIds.set(new Set())
  $archivedSessions.set([])
})

const route = (connectionId: null | string, profile: string): ProfileGroupRoute => ({ connectionId, profile })
const none = new Set<string>()

const rows = [
  session('untagged-work', { profile: 'work' }),
  session('untagged-default'),
  session('local-work', { connection_id: 'local', profile: 'work' }),
  session('remote-work', { connection_id: 'mini', profile: 'work' }),
  session('hidden-work', { hidden: true, profile: 'work' }),
  session('archived-work', { archived: true, profile: 'work' }),
  session('subagent-work', { profile: 'work', source: 'subagent' }),
  session('child-work', { is_internal_child: true, profile: 'work' }),
  session('gone-work', { profile: 'work' })
]

describe('profileGroupSessionIds: classic shell (exact row tag, buildGatewaySessionGroups)', () => {
  const classic = (r: ProfileGroupRoute, owner: null | string = null) =>
    profileGroupSessionIds(rows, r, { owner, portal: false, removed: new Set(['gone-work']) })

  it('an untagged group holds only untagged rows of that profile, minus hidden/archived/subagent/removed', () => {
    expect(classic(route(null, 'work'))).toEqual(['untagged-work'])
    expect(classic(route(null, 'default'))).toEqual(['untagged-default'])
  })

  it('tagged groups hold only their tag, never the untagged pool, whatever the ambient owner', () => {
    expect(classic(route('local', 'work'), 'mini')).toEqual(['local-work'])
    expect(classic(route('mini', 'work'), 'mini')).toEqual(['remote-work'])
  })
})

describe('profileGroupSessionIds: Portal shell (sessionAgentKey owner rule)', () => {
  const card = (r: ProfileGroupRoute, owner: null | string) =>
    profileGroupSessionIds(rows, r, { owner, portal: true, removed: none })

  it('untagged rows belong to the ambient owner; null and local are one machine', () => {
    expect(card(route('local', 'work'), null)).toEqual(['untagged-work', 'local-work', 'gone-work'])
    expect(card(route(null, 'work'), 'local')).toEqual(['untagged-work', 'local-work', 'gone-work'])
  })

  it('on a remote owner the untagged pool is that remote agent, not this device', () => {
    expect(card(route('mini', 'work'), 'mini')).toEqual(['untagged-work', 'remote-work', 'gone-work'])
    expect(card(route('local', 'work'), 'mini')).toEqual(['local-work'])
  })
})

describe('sidebar.profileGroup.header contribution (both shells mount this slot)', () => {
  let unregister: () => void

  beforeEach(() => {
    unregister = registry.register({
      area: SIDEBAR_PROFILE_GROUP_HEADER_AREA,
      data: {
        render: (r: ProfileGroupRoute) => <Members route={r} />
      },
      id: 'probe',
      source: 'test'
    })
  })

  afterEach(() => unregister())

  function Members({ route: r }: { route: ProfileGroupRoute }) {
    const ids = forkHost.sidebar.useProfileGroupSessionIds(r)

    return <span data-testid={`members-${r.connectionId}-${r.profile}`}>{ids.join(',')}</span>
  }

  it('resolves the group members reactively from the loaded list and tombstones', () => {
    $sessions.set(rows)
    render(<ProfileGroupHeaderSlot connectionId={null} profile="work" />)

    expect(screen.getByTestId('members-null-work').textContent).toBe('untagged-work,gone-work')
    act(() => $removedSessionIds.set(new Set(['gone-work'])))
    expect(screen.getByTestId('members-null-work').textContent).toBe('untagged-work')
  })

  it('switches to the Portal owner rule when the Portal shell renders the slot', () => {
    $sessions.set(rows)
    portal.set(true)
    render(<ProfileGroupHeaderSlot connectionId="local" profile="work" />)

    expect(screen.getByTestId('members-local-work').textContent).toBe('untagged-work,local-work,gone-work')
  })
})

describe('host.fork.sessions.archive', () => {
  const archiveSession = vi.fn<(id: string) => Promise<void>>()

  beforeEach(() => {
    archiveSession.mockReset()
    setSessionTileDelegate({ archiveSession } as unknown as SessionTileDelegate)
  })

  it('is versioned and namespaced under host.fork', () => {
    expect(forkHost.sessions.version).toBe(1)
    expect(forkHost.sidebar.version).toBe(2)
  })

  it('routes every id through the app archive verb, resolving durable ids to the live row id', async () => {
    $sessions.set([session('live-tip', { _lineage_root_id: 'root' })])
    // The real verb tombstones on success.
    archiveSession.mockImplementation(async id => tombstoneSessions([id]))

    const result = await forkHost.sessions.archive(['root', 'other', 'other', ' '])

    expect(archiveSession.mock.calls.map(([id]) => id).sort()).toEqual(['live-tip', 'other'])
    expect(result.archived.sort()).toEqual(['live-tip', 'other'])
    expect(result.failed).toEqual([])
  })

  it('reports a rolled-back archive (verb untombstones + toasts, never throws) as failed', async () => {
    archiveSession.mockImplementation(async id => {
      tombstoneSessions([id])
      untombstoneSessions([id])
    })

    const result = await forkHost.sessions.archive(['x'])

    expect(result).toEqual({ archived: [], failed: [{ error: 'archive rolled back', id: 'x' }] })
  })

  it('reports a thrown archive as failed and keeps going', async () => {
    archiveSession.mockImplementation(async id => {
      if (id === 'bad') {
        throw new Error('boom')
      }

      tombstoneSessions([id])
    })

    const result = await forkHost.sessions.archive(['ok1', 'bad', 'ok2'])

    expect(result.archived.sort()).toEqual(['ok1', 'ok2'])
    expect(result.failed).toEqual([{ error: 'boom', id: 'bad' }])
  })

  it('skips active members, retaining an accurate mixed-group result', async () => {
    const { $sessionStates } = await import('@/store/session-states')
    $sessionStates.set({ rt: { storedSessionId: 'busy', busy: true, messages: [] } } as never)
    archiveSession.mockImplementation(async id => tombstoneSessions([id]))

    try {
      const result = await forkHost.sessions.archive(['busy', 'idle'])
      expect(archiveSession.mock.calls.map(([id]) => id)).toEqual(['idle'])
      expect(result).toEqual({ archived: ['idle'], failed: [], skipped: [{ id: 'busy', reason: 'running' }] })
      expect(forkHost.sessions.canArchive('busy')).toBe(false)
      expect(forkHost.sessions.archiveBlockers.get().busy).toBe('running')
    } finally {
      $sessionStates.set({})
    }
  })

  it('reports work that starts during canonical owner resolution as skipped', async () => {
    const { $sessionStates } = await import('@/store/session-states')
    archiveSession.mockImplementation(async id => {
      $sessionStates.set({ rt: { storedSessionId: id, busy: true, messages: [] } } as never)
    })

    try {
      expect(await forkHost.sessions.archive(['race'])).toEqual({
        archived: [],
        failed: [],
        skipped: [{ id: 'race', reason: 'running' }]
      })
    } finally {
      $sessionStates.set({})
    }
  })

  it('projects-only compressed members use lineage blockers and dedupe aliases', async () => {
    const { $projectTree } = await import('@/store/projects')
    const { $sessionStates } = await import('@/store/session-states')
    $projectTree.set([
      { id: 'project', repos: [], previewSessions: [{ ...session('tip'), _lineage_root_id: 'root', profile: 'other' }] }
    ] as never)
    $sessionStates.set({ rt: { storedSessionId: 'root', busy: true, messages: [] } } as never)

    try {
      expect(forkHost.sessions.canArchive('tip')).toBe(false)
      $sessionStates.set({})
      archiveSession.mockImplementation(async id => tombstoneSessions([id]))
      const result = await forkHost.sessions.archive(['root', 'tip'])
      expect(archiveSession.mock.calls.map(([id]) => id)).toEqual(['tip'])
      expect(result.archived).toEqual(['tip'])
    } finally {
      $sessionStates.set({})
      $projectTree.set([])
    }
  })

  it('reports a backend-discovered active member as skipped, not rolled back', async () => {
    const gateway = await import('@/store/gateway')

    const probe = vi
      .spyOn(gateway, 'requestGatewayForProfile')
      .mockResolvedValue({ archivable: false, blockers: ['process'], session_key: 'remote' })

    const { guardForkSessionArchive } = await import('./archive-guard')
    archiveSession.mockImplementation(async id => {
      await guardForkSessionArchive(id, 'default')
    })

    try {
      expect(await forkHost.sessions.archive(['remote'])).toEqual({
        archived: [],
        failed: [],
        skipped: [{ id: 'remote', reason: 'backend-work' }]
      })
    } finally {
      probe.mockRestore()
    }
  })
  it('caps concurrency at 4', async () => {
    let inFlight = 0
    let peak = 0

    archiveSession.mockImplementation(async id => {
      inFlight++
      peak = Math.max(peak, inFlight)
      await new Promise(resolve => setTimeout(resolve, 1))
      inFlight--
      tombstoneSessions([id])
    })

    await forkHost.sessions.archive(Array.from({ length: 20 }, (_, i) => `s${i}`))

    expect(peak).toBe(4)
    expect(archiveSession).toHaveBeenCalledTimes(20)
  })

  it('archivedIds covers the Archived view, archived-flagged cache rows (with lineage), and tombstones', () => {
    $archivedSessions.set([session('arch')])
    $sessions.set([
      session('tip', { _lineage_ids: ['mid'], _lineage_root_id: 'root', archived: true }),
      session('live')
    ])
    tombstoneSessions(['gone'])

    const ids = forkHost.sessions.archivedIds.get()

    expect([...ids].sort()).toEqual(['arch', 'gone', 'mid', 'root', 'tip'])
    expect(ids.has('live')).toBe(false)
  })
})
