# Desktop UI Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan inline, with test-driven-development and verification-before-completion.

**Goal:** Double-click native UI for configuration, QQ pairing, runtime control and archive browsing.

**Architecture:** Tkinter main thread owns widgets; a small controller owns an asyncio background thread and queues known state changes. Existing Store/ArchiveService/QQ classes are reused. JSON settings store only explicit public fields and optional Windows DPAPI-protected secrets.

**Tech Stack:** Python 3.11+, Tkinter/ttk, ctypes/DPAPI, existing QQ/SQLite stack, PyInstaller for an optional Windows bundle.

**Spec:** ../specs/2026-11-04-desktop-ui-design.md; user approved desktop approach and design in chat.

## Global Constraints

- Work in D:\Desktop\AI\qq-link-archive-bot, existing codex/initial-qq-archive branch.
- Use D:\CodexTools\python\Scripts\python.exe.
- No Tk calls from worker threads, no plaintext persisted credentials, no UI stalls on network operations.
- Do not change machine proxy/DNS, do not send actual QQ messages in tests.
- Local data/config ignored by Git. Source launcher and bundled app launched through it share project data via explicit --config.
- Verification/build cache D:\Cache\QQLinkArchiveBotDesktop-20261104; application bundle in project dist/.

## Review Focus

- Closing/restarting while threads still own the database must not spawn overlapping runners.
- Unchecking remember must remove prior encrypted credentials, while nonsensitive config still saves.
- Online state must follow READY/RESUMED, not merely a running thread.
- A result for an old database or search must not overwrite newer UI selection.
- Binding secrets must disappear after use/expiry and never appear in persistent diagnostics.

### Task 1: Desktop preferences and lifecycle controller

Files: desktop_config.py, desktop_runtime.py, qq.py, tests/test_desktop_runtime.py.
Interfaces: load_preferences(path)->(Settings,bool); save_preferences(path,settings,remember); DesktopRuntime.start/stop/drain; Gateway optional status callback.

- [ ] Write and run failing tests for persistence, Windows protected secrets, stop/cancel/start, readiness and failed connection reporting.
- [ ] Implement minimal protected configuration and background lifecycle with bounded UI event queue.
- [ ] Run full suite and commit verified component.

### Task 2: Tk interface and double-click launcher

Files: desktop.py, CLI gui entry, launch_desktop.pyw, start-desktop.vbs, tests/test_desktop_ui.py.
Interfaces: DesktopApp(root,config_path); three views; main(argv=None).

- [ ] Write tests invoking real Tk controls against isolated data: validation, remembered secrets, copy binding command, search/detail/export and close while stopping.
- [ ] Run tests to observe missing implementation.
- [ ] Build responsive native window with queued background work, masked fields, useful blank/error states and reliable shutdown.
- [ ] Test actual window with computer-use skill and exercise important controls without real QQ traffic.

### Task 3: Package, review and delivery

Files: README.md, docs/verification.md, optional package entry.

- [ ] Build a windowed bundle with PyInstaller into dist/QQLinkArchiveBot, temp work in D:\Cache.
- [ ] Run bundle with isolated config and visually verify startup.
- [ ] Request fresh code review, fix Important findings via regression tests, run full suite and verify build/launch.
- [ ] Commit, push work branch and compare remote SHA; report clickable startup entry and remaining QQ-account setup.
