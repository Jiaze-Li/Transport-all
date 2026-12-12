# PPMS: remove the Macro feature

Status: plan; implement only after PR #23 (Persistent while field is held fixed) has merged, then rebase/merge that baseline first (both touch `engine/runner.py`).
User decision (2026-12-12): the user works only from **PPMS settings** and **PPMS scan**; remove Macro entirely. Audit finding accepted by the user: the only capability Macro offers that the scan UI lacks is thermal-history sequencing (e.g. field-cooled / zero-field-cooled before a scan). If needed later it will be added as an explicit PPMS scan option, not by keeping Macro.

## Scope

- Remove the Macro button and dialog (`open_ppms_macro`, macro sink callbacks, `Stop Macro`) from `transport/ppms/ui/panel.py`; keep the SR830 TC control in that row and the layout otherwise unchanged.
- Remove `transport/ppms/engine/macro.py`, `parse_ppms_macro`, macro-only constants (e.g. `PPMS_FIELD_MACRO_DEFAULT_END_MODE`) and exports.
- Simplify field ownership: drop the `"macro"` owner and every macro-specific branch (e.g. `macro_keeps_ownership` in `runner.py`, macro handling in `state.py` / `field_lifecycle.py` / app shell close paths). A standalone scan must keep exactly today's release, Stop/error/close zeroing and Persistent behavior.
- Remove macro tests (`Other-files/test_ppms_macro.py`) and macro cases in other test files; keep or adapt every non-macro assertion those files contain. Do not weaken regression coverage of scan/close/Persistent behavior.
- Update docs/architecture contracts that reference Macro.
- No change to scan algorithms, data formats, rates, safety policies or other Transport branches.

## Acceptance

- GitHub Actions suite green for the exact HEAD (no local tests, per AGENTS.md).
- `grep -ri macro transport/` returns nothing user-facing or functional (historical docs may mention it).
- Preview handoff per AGENTS.md: Macro button gone, rest of the PPMS settings/scan layout intact.
