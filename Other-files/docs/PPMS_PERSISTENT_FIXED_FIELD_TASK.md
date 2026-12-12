# PPMS: Persistent while the field is held fixed during a measurement

Status: plan for implementation.
User decision (2026-12-12): when a measurement holds the magnetic field fixed for an extended period, the magnet should be Persistent rather than Driven, to save helium. No new UI option: the policy is decided from the actual scan structure (delegated to the AI by the user) and recorded below.

## Current behavior (audited at base 92333d9)

| Scan mode | Field during measurement | Magnet now |
| --- | --- | --- |
| Angle, Temperature, Angle+Temperature, Current, Current+Temperature, Frequency, Frequency+Current | not commanded by the scan | whatever the user set manually (manual Set H defaults to Persistent) |
| Field | swept point by point | Driven (required) |
| Field+Temperature | temperature outer loop, field sweep inner | Driven, including the whole temperature ramp/stabilise wait between sweeps |
| Angle+Field | field outer loop, full angle sweep inner at each fixed field | Driven for the whole angle sweep (`set_outer_field`, `remote.set_field(..., 1)`; per-point check `ppms_field_is_ready(..., driven=True)` rejects Persistent) |

## Required behavior

1. **Angle+Field:** each outer field step is commanded with the Persistent end mode. The angle sweep at that field starts only after the field is confirmed Persistent at the target within the existing tolerance (`is_ppms_field_persistent` + existing tolerance). Per-point readiness/drift checks for Angle+Field verify the field is stable at the target using the normal non-Driven-only readiness (`ppms_field_is_ready(result, target)`, i.e. any stable/holding/persistent status within tolerance); an unstable, fault, or drifted readback is a field error handled by the existing field-error path. The next outer field step re-commands the field normally (the instrument leaves Persistent itself; `set_outer_field` uses `max(3600.0, distance / rate + 180.0)`). `field_step` recorder event reports the actual mode.
2. **Unchanged (including Field+Temperature):** Field-only sweeps and Field+Temperature (user decision 2026-12-12: stays Driven throughout, including temperature waits) stay Driven; scans that do not command the field never send a field command; manual Set H default, macro FIELD default end mode (explicit macro language contract), end-of-scan release, Stop/error/close zeroing policies, rates, tolerances, data columns/formats and the "0 Oe + 300 K after scan" workflow. Do not cycle Persistent per point or per harmonic pass beyond the Angle+Field outer-field boundary above. End-of-scan release must recognise an already-Persistent field and send no redundant command.
3. **Preview mock** must stay usable: if Preview can run these modes, its mock field status must reflect the requested end mode so the new readiness checks pass; otherwise document that Preview does not exercise this path.

Keep the change inside the existing engine (`transport/ppms/engine/runner.py`, shared helpers in `field_lifecycle.py`); no UI controls, no new authority for field state.

## Acceptance

- GitHub Actions suite green for the exact PR HEAD (no local test execution, per AGENTS.md).
- New/updated regression tests with a fake environment controller demonstrate: Angle+Field commands each outer field with mode 0 and starts rotating only after confirmed Persistent; per-point checks accept any stable/holding/persistent status within tolerance while an unstable, fault, or drifted field during an Angle+Field point raises the field error; Field+Temperature, Field-only, and non-field modes send exactly the same field commands as before (Driven / unchanged).
- Preview handoff per AGENTS.md if Preview exercises the changed behavior; otherwise state why not.
- Limitation to report: real-hardware switch-heater timing and field accuracy after entering Persistent are not verified by CI; the user should watch the first real Angle+Field run.
