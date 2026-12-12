# FORK.md — Taznc/hermes-agent `dev` branch rules

This file is fork-owned (does not exist upstream; zero merge cost). It is the
project-level contract for every agent and human working on this branch.
Read it before editing. `AGENTS.md` (upstream's) still applies for code shape,
testing, and area routing — this file adds the fork's constraints on top.

Control-plane docs with the full rationale: `~/projects/hermes/docs/fork-branch-policy.md`
and `~/projects/hermes/docs/feature-ledger.md`.

## Branch model

| Branch | Role |
|---|---|
| `main` | Pure mirror of `upstream/main`. Never receives fork commits. |
| `dev` | The sole fork branch. Merge-based (never rebased). Weekly `upstream/main` merge. |

Landing: feature branch → review → merge into `dev`. Direct pushes to
`dev` are for the automated sync and verified merges only.

## Tiers — declare one per card; never exceed it

| Tier | Where the change lives | Confirmation |
|---|---|---|
| **T0 Customization** | `~/projects/hermes/hermes-customizations/` — skills, MCP, Python plugins, desktop plugins. Nothing in this repo. | none |
| **T1 Fork-owned** | `hermes_fork/`, `apps/desktop/electron/fork/`, `apps/desktop/src/fork/`, `apps/desktop/src/i18n/fork/`, `tests/hermes_fork/`, any **new** file. | none |
| **T2 Anchor** | ≤ 5 lines in an upstream file: exactly one call-site into a T1 module, wrapped in `# >>> FORK ANCHOR: <name> <<<` … `# <<< FORK ANCHOR >>>` (or `//` in TS). | operator, at card creation |
| **T3 Inline** | Editing upstream code bodies. | operator, with a written reason T0–T2 cannot work |

A worker that discovers mid-card it must exceed its tier **blocks with
`needs_input`** stating what it found. It does not proceed at a higher tier.

Decision order for any request: current upstream built-in/config → skill,
MCP, Python plugin hook or Desktop SDK contribution point (T0) → upstream-free
T1 module → narrow T2 anchor into that module. **When no T0 seam exists,
T1 implementation plus T2 anchors is the default**, not inline edits. Mark
the card T2 if it needs any anchor. Inventory every upstream call site before
setting the tier; each upstream file gets at most 5 anchor lines with a named
marker, while tests should live in fork-owned files where practical. A small
one-off or quiet upstream file does not justify T3. Inline edits require a
concrete reason extraction cannot preserve the contract, the closest T1/T2
alternative, and operator confirmation before coding. If the necessary seam
exceeds the T2 budget, split the design or block for a tier decision.

If it's *almost* a plugin but the plugin system can't do one part, consider a
**fork extension point**: a generic, additive capability under `ctx.fork.*` /
`host.fork.*` (T1 module + T2 anchor), with the feature shipped as a plugin on
top. Use one when a second feature would likely use it or inlining would touch
busy upstream files. Existing hooks and SDK methods never change, so public
plugins keep working on `dev`. Register it as an X-row in the ledger's Part C.
Full rules: `fork-branch-policy.md` § Fork extension points.

## Hard rules

- **Never** edit i18n catalogs (`apps/desktop/src/i18n/*.json`) directly — use the overlay in `src/i18n/fork/`.
- **Never** bump `_config_version` or edit `hermes_cli/config_defaults.py` / `config_migrations.py`. Fork config keys live in `hermes_fork/config.py` with their own defaults.
- **Never** commit `dist/`, built bundles, design mockups, audit evidence, or screenshots. Those belong in the control plane (`~/projects/hermes/docs/`).
- **Never** open, draft, or reference NousResearch upstream PRs.
- **Generated files** (lockfiles, catalogs, snapshots) go in their **own commit** so a sync conflict is "re-run the generator", not a manual merge.
- Editing an upstream file that already carries fork lines? Reduce the delta or keep it flat. `scripts/fork-budget.sh` (control plane) fails the pre-review gate if it grows.

## Fork-owned public contracts (other repos import these; a sync must keep them)

Upstream has no such symbol, so a sync or cutover that takes upstream's side of
the host file drops the contract without an error. Before landing a sync, run
each contract's test:

| Contract | Implementation · anchors | Consumer | Test |
|---|---|---|---|
| `hermes_cli.kanban_db.board_inventory_lock(timeout)` + `BoardInventoryLockTimeout` | `hermes_fork/kanban/board_inventory.py` · `board-inventory-lock` in `kanban_db.py`, `kanban_db_boards.py`, `kanban_transfer.py` | hermes-dev-infrastructure `kanban-worktree-gc.py`, which refuses to reap without it | `tests/hermes_fork/kanban/test_board_inventory.py` |

## Before building OR recommending any command, mechanism or procedure — the prior-art gate

Reinventing something upstream already ships, is reviewing, or has rejected is
the most expensive mistake on this fork: it costs the build, the review, AND a
permanent merge conflict. So this is a **gate, not a suggestion**: it runs for
every build or recommendation — from a card or from chat — before suggesting
a command, mechanism or procedure, or designing or coding,
and its result is reported to the user before proceeding.

0. **Built-ins/config first, verified on the target code.** Run `hermes --help`
   and `hermes <cmd> --help` where relevant; inspect current config and docs.
   Never recommend from memory. A fork-only `kanban dispatch --pause` was
   recommended while upstream `hermes pause` already existed: verify the
   supported built-in before proposing a fork mechanism.
1. **Ledger.** `~/projects/hermes/docs/feature-ledger.md`. If listed, follow its
   Decision (PORT / WAIT / DROP) and tier.
2. **Upstream shipped?** `git log upstream/main --grep="<keyword>" --oneline`,
   `git log upstream/main -- <likely path>`, and grep the tree. Also check
   upstream docs (`website/docs/`) and the plugin/skill catalogs.
3. **Upstream in flight?** `GH_CONFIG_DIR=/home/hermes/.config/gh gh search prs
   --repo NousResearch/hermes-agent "<keyword>" --state all --limit 20` and
   `gh search issues` likewise. Open PR = **WAIT** (default) or build a thin
   T0/T1 shim that is deleted when it lands. Closed/rejected PR = read the
   reason before proposing the same thing.
4. **`dev` prior art.** `git log origin/dev --oneline -- <path>`,
   `git show origin/dev:<path>`. Ports re-implement at the lowest tier;
   cherry-pick only when the source commit is entirely in T1 dirs.
5. **Extension seam?** Can it be a plugin / skill / MCP / desktop-plugin
   (T0)? Check `plugins/AGENTS.md`, `HERMES_PLUGIN_HOOKS`, the desktop
   contribution areas (`ROUTES_AREA`, `SIDEBAR_NAV_AREA`, `STATUSBAR_AREA`).
6. **Codebase-memory:** use `list_projects` to select the current base-checkout
   index for architecture/callers before broad reading. Verify its root and
   branch; never `index_repository` from an agent worktree.

**Report-back format** (in chat, or as the first comment on a card):

```
Prior art — <feature>
  built-ins: <target revision + help/config/docs checked; supported command | no built-in>
  ledger:    <id + decision | not listed>
  upstream:  <shipped in <sha/PR> | open PR #N (<title>, <age>) | rejected PR #N: <reason> | none found (queries: ...)>
  dev:       <commits/paths | none>
  seam:      <T0 plugin via <hook> | T0 plugin + fork extension point X<nn> (new/existing) | T1 | needs T2 anchor at <file> | T3 because ...>
  proposal:  <use upstream's | wait for PR #N | build at T<n>: ...>
```

"none found" must list the queries actually run. A card without this block in
its body or first comment is not ready to work.

## Verification (what "done" means)

- Python: `scripts/run_tests.sh <paths derived from the diff>` — never bare `pytest`. Judge against the `dev` baseline, not zero.
- Desktop: `cd apps/desktop && npm run typecheck && npm run lint && npx vitest run <paths>`. Fresh worktrees have no `node_modules` — `npm install` first.
- Budget: `~/projects/hermes/scripts/fork-budget.sh` must not report growth for the touched files.
- The completion summary quotes the **command and its output**, not "tests pass".

## Environment

- Checkout: `~/projects/hermes/hermes-agent-dev` (branch `dev`, `HERMES_HOME=~/.hermes`). Services run from immutable releases (`~/.hermes-releases/current` via `hermes-deploy`), renderer :5177 / backend :9220, not the checkout. Protected by `git-tree-guard`: work in `.worktrees/<task>` or a Kanban workspace, land by merge.
- Runtime python: `~/.hermes-runtime/venv/bin/python`.
- Kanban board: `hermes-dev`. Profiles: `coder` (Opus, judgment/T2+/keystones), `coder-lite` (Sonnet, bounded T0/T1 with explicit criteria), `reviewer` + `debugger` (Codex Sol), `orchestrator` (Sonnet).
- Remotes: `origin` = Taznc/hermes-agent (yours), `upstream` = NousResearch/hermes-agent (read-only). Always name the remote when reporting branch actions.
