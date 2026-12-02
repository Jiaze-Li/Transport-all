# PPMS ramp-rate limits and single source of truth

Status: task brief for draft PR; implementation and acceptance pending.
User-approved scope (2026-12-02): open the normal temperature rate up to 20 K/min, retain the existing magnetic-field guardrail at strictly below 150 Oe/s, and do not change defaults. Consolidate duplicated ramp-rate constants. Fork only; no merge, upstream sync or release without separate authorization.

## Required behavior

| Policy | Current | Required |
| --- | --- | --- |
| Normal temperature default | 10 K/min | unchanged |
| Normal temperature maximum | 10 K/min | 20 K/min (inclusive, wholly above 9 K) |
| Low-temperature protection | 1 K/min | unchanged |
| Field default | 100 Oe/s | unchanged |
| Field maximum | strictly below 150 Oe/s | unchanged (150 itself still rejected) |
| Explicit Stop field zeroing rate | 100 Oe/s | unchanged |
| Shutdown zeroing fallback when no rate callback is supplied | 100 Oe/s | unchanged |

Preserve the existing 5–380 K target range, low-temperature boundary at 9 K, UI's existing target <10 K automatic behavior, ±89,900 Oe field range, scan temperature segmentation, live readback checks, invalid/nonfinite input rejection, and all other safety and instrument behavior. Do not change the low-temperature protection or broaden field limits.

## Implementation scope

- `transport/ppms/protocol.py`: single authoritative definition of ramp-rate defaults, limits and distinct safety-policy constants; change only the normal-temperature ceiling to 20. Keep independent constants for semantically independent policies even when their numerical values match. Keep existing public symbols compatible.
- `transport/ppms/ui/panel.py`: reference the shared defaults instead of repeated numeric strings; preserve target-change reset semantics, low-temperature clamping, manual Set and Scan validation. Avoid conflating the default with the ceiling.
- `transport/ppms/engine/macro.py`: omitted-rate TEMP selects the existing 10/1 K/min defaults, not the new maximum. Explicit rates are validated under the new ceiling; preserve current Macro parsing and target synchronization.
- `transport/ppms/engine/runner.py` and `transport/ppms/state.py`: reuse shared constants for the field default, explicit Stop zeroing, and no-callback shutdown fallback without changing their numerical values or control flow. Check the existing runner constant export and callers for compatibility. Do not alter shutdown/abort behavior or force a higher rate.
- Check scan planning, controller validation, preview mocks, other relevant consumers and documentation for stale duplicated defaults or old maximum assumptions. Update only affected code/tests/docs; preserve unrelated example values and behavior.

## Acceptance

- Normal temperature rates 10, 15 and 20 K/min accepted when current and target are above 9 K; rates materially above 20 rejected. Nonpositive and nonfinite inputs still rejected.
- A command entering or leaving the protected low-temperature range still obeys the existing 1 K/min policy; scan segmentation and restoring an explicitly typed rate above 9 K still work, including an allowed 20 K/min rate and a typed rate below 1 K/min.
- Field: default 100 Oe/s, a rate just below 150 accepted, 150 and above rejected; field magnitude limits unchanged.
- UI initial defaults and target-edit behavior remain 10/1 K/min and 100 Oe/s. Macro TEMP without a rate remains 10/1 K/min; explicit 20 is permitted only under existing high-temperature guardrails.
- Manual and scan command paths and both MultiPyVu/QDInstrument backends use shared validation. Stop zeroing, shutdown fallback and failure paths retain existing behavior.
- Add/update focused regressions, including boundary cases and default-vs-ceiling separation. Do not weaken existing regression coverage. Run formal tests only in GitHub Actions per AGENTS.md; report exact tested HEAD, failures or incomplete checks.
- Document 20 K/min as a software-request limit, not proof of device capability. Confirm actual PPMS model/configuration, manufacturer and lab operating limits before real hardware use at the expanded rate. No instrument commands, hardware testing, local app launch or release in this task without explicit authorization.

## Non-goals

No other scan behavior, measurement algorithms, UI redesign, data format, other Transport branches, release version or upstream changes. Remove this temporary task brief before final delivery once its acceptance criteria and evidence are recorded in the PR.
