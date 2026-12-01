# PPMS scan layout and icon update — implementation task

Baseline: `Transport-PPMS@e60d3f81ff0b064f61e4dadeccc7dbdb8482439b`. Scope: first bounded UI task after the local preview infrastructure was merged. Use a separate feature worktree and the permanent Preview launcher.

## A. Fix the actual grid collisions

In `transport/ppms/ui/panel.py` at the baseline:
- At lines 532–545, Start scan, Stop and Save CSV are parented directly to the Scan LabelFrame. At lines 983–1014, `actions = self.ppms_field_scan_start_button.master` treats that same LabelFrame as a separate actions row, and places the action controls in row 0, colliding with Mode and other parameter fields. Make a real child frame for the action row (or an equivalently simple non-overlapping layout). Preserve the four actions, callbacks and disabled/enabled behavior.
- At lines 1183–1240, `_ppms_arrange_by_width` moves Scan and Live readings between wide/narrow layouts, retaining conflicting row/column spans and allowing panel overlap. Give each visible panel an unambiguous grid allocation in both layouts. Check Settings, Scan, Live readings and plots together, including resize and combined scan modes.
- Fix production Tkinter layout, not a preview-only overlay. Preserve scan modes, all existing parameter values/defaults, units, callbacks, measurement logic, instrument commands, safety and recording formats. No broad redesign or speculative abstractions.

## B. Update the PPMS icon

Use the user-selected new PPMS icon artwork as the source, then regenerate the existing PNG, 64 px PNG, and multi-resolution Windows ICO at their existing asset locations in `Other-files/assets/`. Retain one canonical artwork; avoid unused copies in the final tree. Check the existing Windows packaging references and the macOS Preview launcher icon generation. Do not require repeated launcher reinstallation for ordinary source changes; any one-time icon refresh remains explicitly authorized. Do not touch RT, MOKE, FMR or upstream. The selected PNG is supplied in the conversation; if it is not available in the branch, obtain the original from the user rather than substituting different artwork. This task brief is not a claim that the binary artwork has been uploaded.

## C. Acceptance

- Select the new development worktree using `./Other-files/preview/preview.sh use` under AGENTS.md; do not launch/stop containers or run formal tests on the user's Mac without authorization. The user can open the permanent desktop shortcut and see the current edited code.
- In GitHub Actions, add a focused geometry regression that would catch the existing overlapping sibling widgets/panels, rather than only testing source strings or screenshot capture. Exercise Field and combined modes (especially Current+Temperature), representative wide/narrow sizes and connected/confirmed control states. Keep existing layout, scan, Linux/Windows and Windows EXE checks. Inspect screenshots; preserve controls and functionality.
- User manual Preview acceptance: action row fully visible and usable, Mode/Start/End/Step and outer temperature fields do not overlap; Live readings separate from Scan at supported window sizes; approved icon consistent in relevant surfaces.
- Keep Draft until user acceptance, no merge or release. Remove or consolidate this temporary task brief before merging if it has no durable documentation value.
