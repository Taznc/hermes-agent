import { useStore } from '@nanostores/react'
import { useMemo } from 'react'

import { $apiRequestScope } from '@/api/client'
import type { ProfileGroupRoute } from '@/app/routes'
import type { SessionInfo } from '@/hermes'
import { agentSidebarKey } from '@/store/agent-sidebar-preferences'
import { $connectionsRegistry } from '@/store/connection-registry-state'
import { $activeConnectionId } from '@/store/connections'
import { $fleetRoster } from '@/store/fleet-roster'
import { normalizeProfileKey } from '@/store/profile'
import { $sessions } from '@/store/session'
import { $removedSessionIds } from '@/store/session-removal'
import { $portalShell } from '@/store/shell-variant'
import { secondaryWindowOwnerRoute } from '@/store/windows'

/**
 * X03 group membership for upstream's `sidebar.profileGroup.header` area.
 *
 * The header slot hands a contribution only `{ connectionId, profile }`, so a
 * group action (the `fork-sidebar-archive` plugin's "archive this group")
 * resolves the group's loaded sessions here. Both shells mount that slot but
 * speak different owner vocabularies:
 *
 * - classic `GatewayProfileGroup`: the exact row tag, `[connection_id || null,
 *   profile]` (`buildGatewaySessionGroups`), so an untagged row is `null`'s.
 * - Portal agent card: `sessionAgentKey(row, owner)`, where an untagged row
 *   belongs to the ambient owner connection and `null`/`'local'` are one machine.
 *
 * Membership is the loaded `$sessions` rows (not messaging/cron sections),
 * minus hidden, archived, tombstoned and delegated-subagent rows.
 */

/** Non-hook twin of upstream `useSimplifiedOwner` (use-simplified-agents.ts). Kept
 *  local: importing that module from the SDK boot chain closes a cycle through
 *  the Bots plugin's `@hermes/plugin-sdk` import. */
function useAmbientOwner(): null | string {
  const apiScope = useStore($apiRequestScope)
  const activeConnection = useStore($activeConnectionId)
  const roster = useStore($fleetRoster)
  const registry = useStore($connectionsRegistry)
  const pinned = secondaryWindowOwnerRoute()?.connectionId ?? null

  return pinned ?? apiScope.connectionId ?? activeConnection ?? roster?.primaryConnectionId ?? registry?.primary ?? null
}

function listedRow(row: SessionInfo, removed: ReadonlySet<string>): boolean {
  return (
    !row.hidden && !row.archived && row.source !== 'subagent' && row.is_internal_child !== true && !removed.has(row.id)
  )
}

const classicKey = (connectionId: null | string | undefined, profile: null | string | undefined) =>
  JSON.stringify([connectionId?.trim() || null, normalizeProfileKey(profile)])

/** Pure membership rule; exported for tests. */
export function profileGroupSessionIds(
  sessions: readonly SessionInfo[],
  route: ProfileGroupRoute,
  { owner, portal, removed }: { owner: null | string; portal: boolean; removed: ReadonlySet<string> }
): string[] {
  const rowKey = (row: SessionInfo) =>
    portal
      ? agentSidebarKey({ connectionId: row.connection_id || owner, profile: row.profile || 'default' })
      : classicKey(row.connection_id, row.profile)

  const want = portal ? agentSidebarKey(route) : classicKey(route.connectionId, route.profile)
  const ids: string[] = []
  const seen = new Set<string>()

  for (const row of sessions) {
    if (!seen.has(row.id) && listedRow(row, removed) && rowKey(row) === want) {
      seen.add(row.id)
      ids.push(row.id)
    }
  }

  return ids
}

/** Live ids of the loaded sessions one `sidebar.profileGroup.header` group holds,
 *  in list order. Reactive; call it inside the contribution's component. */
export function useProfileGroupSessionIds(route: ProfileGroupRoute): string[] {
  const sessions = useStore($sessions)
  const removed = useStore($removedSessionIds)
  const portal = useStore($portalShell)
  const owner = useAmbientOwner()
  const { connectionId, profile } = route

  return useMemo(
    () => profileGroupSessionIds(sessions, { connectionId, profile }, { owner, portal, removed }),
    [connectionId, owner, portal, profile, removed, sessions]
  )
}
