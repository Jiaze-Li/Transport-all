# Transport-PPMS project rules

## Scope
This branch is the authoritative standalone PPMS application. Preserve its measurement behavior, instrument safety, resource ownership and data formats. Do not edit other Transport branches as part of a PPMS task. Keep changes proportional to the requested task.

## Test execution (mandatory, applies to every agent and worktree)
- All formal test execution, including individual/targeted unit tests, the full suite, GUI/layout checks, and package/EXE verification, belongs on GitHub Actions runners. Do not execute tests on the user's local Mac or other local machine unless the user explicitly authorizes that specific local execution.
- This rule applies whether or not the user invokes Deliver. Do not run pytest, unittest, test scripts, `Other-files/ci/run_suite.py` (including `--no-gui`), GUI acceptance scripts, or equivalent commands locally. Do not register them as local Deliver checks. A default request to implement, fix, review, or verify a PR is not authorization for a local test.
- Local read-only source/Git inspection and static checks such as `git diff --check` and `python3 -m compileall -q transport` are allowed. Do not launch the application, connect to instruments, or use real experimental data to validate a code change without explicit permission.
- If a check needs test execution, commit and push the authorized change to the task branch and use the existing GitHub Actions workflow. Verify evidence for the exact tested HEAD; report incomplete/failed checks rather than silently substituting local runs or skipping assertions.
- Do not bypass a test-entry guard, forge CI environment variables, or set any local-test override without explicit user authorization. Do not weaken regression coverage to obtain a green result.

## Delivery
Keep implementation within the authorized PR, preserve Draft until human acceptance, and do not merge or publish releases without explicit authorization. Report concrete verification evidence and remaining limitations.
