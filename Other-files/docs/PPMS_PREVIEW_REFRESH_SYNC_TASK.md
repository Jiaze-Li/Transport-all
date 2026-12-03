# PPMS Preview — show the latest merged version on Refresh

Status: task brief; implementation and acceptance pending.
User decision (2026-12-03): clicking Refresh Preview should allow the user to see the latest version. Open Preview remains local-only; Refresh may synchronize the designated clean baseline checkout, while development worktrees must remain untouched by automatic Git updates.

## Behavior contract

- Latest means the latest merged commit on **Jiaze-Li/Transport-all:Transport-PPMS**, not upstream nbb2026, main, an open PR, or a Windows release.
- Keep the existing permanent macOS launcher and its three buttons. Open uses the selected local checkout and existing source-fingerprint restart behavior; Stop is unchanged.
- On the user's explicit Refresh action, if the selected checkout is the intended baseline worktree on the local Transport-PPMS branch, verify that the worktree is clean (including relevant untracked files), not detached, not in a merge/rebase/cherry-pick or other in-progress Git operation, and that its sync source is the user's fork's Transport-PPMS branch. Do not infer the correct source solely from the remote name origin or upstream; verify the configured repository and branch. If the checkout is a development/PR worktree or a different branch, refresh the selected local code only; never switch the selected checkout behind the user's back.
- In eligible baseline checkout only: fetch the intended ref and update the current branch strictly by fast-forward. Never create a merge commit, rebase, reset, stash, force, auto-checkout another branch, discard edits, or push. If the local HEAD is ahead of or diverged from the fetched baseline, refuse automatic update; if already equal, restart normally. Do not execute an update if the remote identity or checkout eligibility cannot be verified. Avoid changing Git configuration or remotes as a side effect.
- If sync fails or is blocked (network, auth, dirty baseline, divergence, missing configuration, etc.), preserve local code and existing preview; report the reason visibly through the existing launcher error mechanism, rather than silently showing the old revision as latest. For a development checkout, local-only Refresh remains intentional; identify the revision and checkout clearly.
- After a successful sync, restart the isolated preview from the selected updated source. Ensure updated launch logic/build fingerprint is used even when the refresh script itself changed, without recursively refetching or launching twice. Keep existing source-fingerprint behavior, hardware isolation, mock controllers, loopback-only proxy, and build/rebuild policy. The existing revision banner must reflect the actual loaded commit, not just the remote tip. No browser/app auto-launch except the action the user explicitly requested.
- Network access is permitted only for the host-side explicit Refresh sync; the preview container must stay network-isolated. No production application, lab PC, instrument, upstream repository, release, or other Transport branch changes.

## Scope and policy

Modify preview.sh (or small testable helper), preview documentation, and regression tests as needed. Amend AGENTS.md narrowly: retain the prohibition on agent-initiated automatic git pull/checkout, background watchers and app launches, with an explicit exception for the user-triggered, verified, fast-forward-only Preview Refresh behavior above. No launcher reinstall or re-sign required for routine updates; the installed launcher already invokes the checkout's refresh command. If a code change to the launcher is necessary, explain why and preserve existing UI.

## Acceptance

1. Baseline clean and behind: Refresh fetches the fork's branch, fast-forwards, restarts with the new revision; demonstrate a case where an old source file changes (e.g. 10 to 20 K/min). Already-current baseline refreshes normally.
2. Open, Start, Stop and Rebuild do not perform remote sync. Development worktree / detached HEAD Refresh does not mutate Git or change selected checkout.
3. Dirty baseline (tracked and untracked), ahead/diverged baseline, wrong/unverified remote, fetch failure and in-progress Git operations fail safely with actionable feedback; no changes discarded, no accidental push, no misleading latest claim, no premature stop of current preview.
4. Test remote-selection and fast-forward logic with temporary Git repositories and controlled fixtures, including multi-worktree behavior. Test the actual Refresh entrypoint/orchestration with stubbed Docker/browser commands, not just a helper. Keep tests on GitHub Actions per AGENTS.md; no local test execution or automatic app launch.
5. Verify existing Preview isolation and PPMS tests remain green on exact HEAD. Report unverified macOS desktop manual acceptance separately.
6. Delivery/bootstrap: the old installed checkout cannot acquire this new behavior merely by clicking its old Refresh. After separately authorized merge, arrange a one-time safe sync of the intended baseline checkout and verify the launcher still points to it (do not overwrite dirty worktrees or steal active development preview). User manually opens/refreshes and checks the revision banner and 20 K/min software limit. Do not claim the user's local preview has updated without evidence.

Remove this temporary task brief before final delivery after preserving requirements and verification in the PR. Keep Draft pending implementation and human acceptance; no merge or release without authorization.
