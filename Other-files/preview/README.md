# Local PPMS UI Preview (implementation brief)

Status: proposed first iteration; not yet implemented. Baseline: Transport-PPMS at 5eed1014.

## Purpose

Let the developer operate the real PPMS interface in a browser on their Mac while discussing feature requirements with a local AI coding agent (e.g. “in this scan mode, add this parameter”). The laboratory Windows PC is production only: it must not be accessed, configured, remotely controlled or used as a preview host. It may be running another person's experiment.

## Minimal first version

- Prefer an isolated Linux container on the developer's Mac running the current checkout's real Tkinter UI via Xvfb + a VNC/WebSocket bridge (e.g. x11vnc + noVNC). Bind browser access to host loopback only. Do not open a native Mac Tk window, require a cloud host or touch the laboratory PC.
- Inspect the actual composition root, PPMSAppState, controller creation, GUI startup and poll/callback paths before selecting the smallest explicit preview composition seam. Reuse the production UI rather than generating or maintaining a second UI. Preview must be opt-in and visually unmistakable; the normal application and packaged executable retain their existing behavior.
- First support browsing pages, choosing the existing scan modes, editing parameters and opening relevant dialogs. Add only the minimal simulated/disconnected instrument state needed to make those interactions usable, including safe mock connected states when controls otherwise cannot be inspected. No complete physics simulation, live measurement or exhaustive instrument emulator is required.
- Provide a documented, simple launch/stop/rebuild-or-restart workflow for the current development checkout. Identify the source revision in the preview. Store only disposable preview data in a dedicated scratch location. No management service, database, automated deploy system or second product.
- If cheap after basic preview works, export a small read-only UI context snapshot (e.g. preview_state.json) accessible to the local coding agent: current page, scan mode, open dialog if readily identifiable, and only relevant non-sensitive visible selections. Include freshness/source revision and use safe/atomic writes if a file is used. A manual “copy context” alternative is acceptable if it is simpler. Screenshots and text descriptions remain the primary fallback; no click tracking, automatic source mapping, continuous observation, MCP server or AI-chat integration. Ordinary web ChatGPT cannot automatically read this file.

## Non-negotiable isolation

- No actual instrument access or changes, including PPMS/MultiVu/QDInstrument, VISA/GPIB, Zurich/LabOne, serial, USB, or lab network endpoints. Do not depend on a simulation flag alone: substitute/disable all real hardware connection and command paths in preview and enforce network/device/filesystem isolation independently. Inspect indirect paths such as startup discovery, polling, connect buttons, macros, shutdown, vendor adapters and fallback code. Unknown/unsupported operations must fail closed, not fall back to a real controller.
- Restrict preview runtime network reachability to the minimum needed for browser display; explicitly verify that it cannot initiate connections to host/lab/external instrument endpoints. Loopback port binding alone is not an outbound network boundary. If a standard Docker network cannot satisfy this, use a separate isolated runtime/display bridge or stop and report the blocker. Never use host networking, privileged mode, device passthrough, Docker socket mounts, production configuration/credentials or real experimental data. Build-time dependency download is distinct from runtime isolation.
- Use a dedicated scratch output directory; do not expose writable host source or production directories to the running preview. Keep preview tooling/dependencies outside official EXE/update/release paths. Do not alter scientific algorithms, measurements, safety limits, production defaults or output formats to make preview work.

## Delivery and scope control

Start with a short feasibility check of the current code and the smallest safe implementation. If real UI requires a disproportionate refactor or complex simulator, stop expanding scope and report the concrete blocker/trade-off; a standalone source-informed HTML interaction prototype (clearly marked as approximate and with screenshots as feedback) is an acceptable fallback after choosing that route explicitly. Do not build both versions by default. No pixel-perfect Windows rendering requirement.

Acceptance target: a developer can open a browser preview on the Mac, inspect the real current UI, switch representative modes, edit parameters and open dialogs, stop/restart the preview against an updated checkout, and optionally share the current minimal context with a local agent. Explicitly list unsupported actions and mock states. If HTML fallback is selected, state that it is not real Tkinter or behavioral acceptance.

Follow root AGENTS.md: formal automated tests, GUI acceptance and packaging checks run on GitHub Actions only; add narrowly scoped CI coverage for changed seams and isolation where feasible and keep existing Linux/Windows PPMS and EXE checks. The user's voluntary manual interaction with the isolated preview is its intended use, not authorization for agents to launch it or run formal tests locally. Do not install software, change local settings, start preview on the user's machine or connect to devices without explicit permission for that action. If local manual validation is not performed, mark it unverified. No release, merge or ready-for-review transition without human acceptance.
