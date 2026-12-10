"""Upstream tests that assert the opposite of a fork policy are marked strict-xfail. They are not deleted.

Each entry names a policy, the fork-owned test that pins the replacement behaviour, and the upstream
test node ids it supersedes. ``strict=True`` matters: if the fork policy is reverted (for example by a
sync that drops an anchor), the upstream test passes again and the strict xfail reports that as a
failure. Upstream test bodies stay byte-identical, so syncs merge cleanly.

``tests/conftest.py`` imports :func:`pytest_itemcollected` at the ``superseded-upstream-tests`` FORK
ANCHOR. The name is a pytest hook that upstream's conftest does not define, so the import registers it.
"""

from __future__ import annotations



_LIFECYCLE = ("t_3c25b726 lifecycle consent (hermes_fork/lifecycle_consent.py): reboot/shutdown ASK instead "
              "of hardline-deny, and lifecycle commands are never auto-approved by any mode. Replacement "
              "assertions: tests/hermes_fork/test_lifecycle_consent.py")

_ANTHROPIC_PERCENT = ("anthropic-utilization-percent (hermes_fork/anthropic_usage_percent.py): Anthropic oauth/usage "
                      "`utilization` is already a percent, so 1.0 is 1%, not 100%. Replacement assertions: "
                      "tests/hermes_fork/test_anthropic_usage_percent.py")

_PR_MERGED_AT_HEAD = ("worktree-pr-merged-at-head (hermes_fork/worktree_pr_merged.py, t_559a2239/t_b443b145): a "
                      "merged PR proves only the head GitHub recorded, so gh output without a matching "
                      "headRefOid is not merged. Replacement assertions: "
                      "tests/hermes_fork/test_worktree_pr_merged.py")

_PRUNE_OWNERSHIP = ("worktree-prune-ownership (hermes_fork/worktree_prune_ownership.py): the startup pruner reaps "
                    "only trees Hermes marked at creation, never archives-then-removes a dirty tree, and never "
                    "deletes orphan branches (no marker survives a removed checkout). Upstream's snapshot-archive "
                    "and session-owned orphan reaping therefore do not run. Replacement assertions: "
                    "tests/hermes_fork/test_worktree_prune_ownership.py")

_ARCHIVE_OWNED_WORK = ("session-archive owned-work guard (hermes_fork/session_archive): a held compression lock is "
                       "live owned work, so the upstream cases that publish while keeping the lock are refused / "
                       "skipped. The same upstream bodies with the lock released pass in "
                       "tests/hermes_fork/test_session_archive_lineage_provenance.py")

# node id (relative to the repo root) -> reason
SUPERSEDED: dict[str, str] = {
    "tests/agent/test_account_usage_pool_fetch.py::"
    "test_anthropic_fetch_honors_explicit_api_key_and_marks_model_scoped_windows": _ANTHROPIC_PERCENT,
    "tests/hermes_cli/test_approvals_test.py::TestVerdicts::test_hardline_command_denies_with_rule_name": _LIFECYCLE,
    "tests/hermes_cli/test_approvals_test.py::TestVerdicts::test_mode_off_bypasses_dangerous_but_not_hardline":
        _LIFECYCLE,
    "tests/hermes_cli/test_approvals_test.py::TestOutputAndWiring::test_json_output_is_machine_readable": _LIFECYCLE,
    "tests/approval/test_hardline_blocklist.py::test_yolo_env_var_cannot_bypass_hardline": _LIFECYCLE,
    "tests/approval/test_approval.py::TestWebhookApprovalExclusion::test_webhook_dangerous_command_approves_when_opted_in":
        _LIFECYCLE,
    "tests/hermes_cli/test_worktree.py::TestPrMergedEscapeHatch::test_merged_pr_tree_is_reaped": _PR_MERGED_AT_HEAD,
    "tests/hermes_cli/test_worktree.py::TestPrMergedEscapeHatch::test_merged_verdict_memoized_by_branch_and_head":
        _PR_MERGED_AT_HEAD,
    "tests/approval/test_approval_grep_in_substitution.py::TestExecutableSubstitutionBodiesStayExecutable::test_public_guard_blocks_without_offering_approval":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_budget_prompt.py::test_a_hardline_verb_found_before_the_budget_ran_out_still_hard_refuses[reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_a_hardline_verb_after_budget_tripping_padding_still_hard_refuses[brace-reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_a_hardline_verb_after_budget_tripping_padding_still_hard_refuses[semicolon-reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_a_hardline_verb_after_budget_tripping_padding_still_hard_refuses[subshell-reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_a_hardline_verb_after_budget_tripping_padding_still_hard_refuses[sudo-reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_a_hardline_verb_after_budget_tripping_padding_still_hard_refuses[then-reboot]":
        _LIFECYCLE,
    "tests/approval/test_approval_scan_incomplete_human_only.py::test_approvals_test_matches_the_runtime":
        _LIFECYCLE,
    "tests/approval/test_approval_unattended_presence.py::test_webhook_resolves_from_unattended_mode_even_with_turn_runner_notifier[webhook-approve]":
        _LIFECYCLE,
    "tests/approval/test_approval_unattended_presence.py::test_webhook_resolves_from_unattended_mode_even_with_turn_runner_notifier[msgraph_webhook-approve]":
        _LIFECYCLE,
    "tests/approval/test_guard_invariants.py::test_t1_hardline_never_runs_outside_an_isolated_sandbox":
        _LIFECYCLE,
    "tests/approval/test_guard_invariants.py::test_t3_unattended_runs_never_prompt_or_park":
        _LIFECYCLE,
    "tests/approval/test_guard_invariants.py::test_t11_the_dry_run_predicts_the_interactive_verdict":
        _LIFECYCLE,
    "tests/approval/test_hardline_command_carriers.py::test_wrapped_verb_is_blocked_end_to_end_under_yolo[/sbin/shutdown -h now]":
        _LIFECYCLE,
    "tests/approval/test_hardline_command_carriers.py::test_wrapped_verb_is_blocked_end_to_end_under_yolo[nice reboot]":
        _LIFECYCLE,
    "tests/approval/test_hardline_command_carriers.py::test_wrapped_verb_is_blocked_end_to_end_under_yolo[su -c reboot]":
        _LIFECYCLE,
    "tests/hermes_cli/test_worktree_orphan_branch_reap.py::test_an_orphan_branch_holding_unpushed_commits_is_never_reaped":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_orphan_branch_reap.py::test_an_orphan_branch_lives_as_long_as_its_owning_session":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_a_tree_resumed_mid_sweep_is_never_removed":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_archive_dirty_false_keeps_the_classic_never_delete_dirty_pruner":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_sweep_archives_idle_work_and_never_touches_live_kanban_or_young_trees":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_the_pruner_removes_a_tree_only_when_everything_irreproducible_is_archived[ignored_repo-archive]":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_the_pruner_removes_a_tree_only_when_everything_irreproducible_is_archived[large-archive]":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_the_pruner_removes_a_tree_only_when_everything_irreproducible_is_archived[skip_worktree-archive]":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_the_pruner_removes_a_tree_only_when_everything_irreproducible_is_archived[untracked_hidden-archive]":
        _PRUNE_OWNERSHIP,
    "tests/hermes_cli/test_worktree_snapshot_prune.py::test_the_pruner_removes_a_tree_only_when_everything_irreproducible_is_archived[worktree_ref-archive]":
        _PRUNE_OWNERSHIP,
    "tests/persistence_sqlite/conversation_store/test_auto_archived_lineage_reactivation.py::test_compression_after_auto_archive_unhides_the_live_chat":
        _ARCHIVE_OWNED_WORK,
    "tests/persistence_sqlite/conversation_store/test_auto_archived_lineage_reactivation.py::test_compression_keeps_a_manually_archived_chat_hidden":
        _ARCHIVE_OWNED_WORK,
    "tests/persistence_sqlite/conversation_store/test_auto_archived_lineage_reactivation.py::test_manual_archive_overrides_sweep_provenance":
        _ARCHIVE_OWNED_WORK,
    "tests/persistence_sqlite/conversation_store/test_auto_archived_lineage_reactivation.py::test_sweep_does_not_relabel_a_manually_archived_ancestor":
        _ARCHIVE_OWNED_WORK,
}


def _relative_nodeid(item) -> str:
    """``item.nodeid`` is relative to the rootdir, so it already matches the keys when pytest runs from
    the repo root. Rebuild it from the file path anyway, so invocation from another directory also works."""
    try:
        rel = item.path.relative_to(item.config.rootpath).as_posix()
    except ValueError:
        return item.nodeid
    _, sep, rest = item.nodeid.partition("::")
    return f"{rel}{sep}{rest}"


def pytest_itemcollected(item) -> None:
    reason = SUPERSEDED.get(_relative_nodeid(item))
    if reason is not None:
        import pytest  # test-only dependency; never imported at runtime
        item.add_marker(pytest.mark.xfail(strict=True, reason=reason))
