# QQ Message Relay Implementation Plan

> **For agentic workers:** Execute task-by-task with native tools. User authorized implementation in the existing project and branch. Follow TDD and verification-before-completion.

**Goal:** QQ C2C ↔ authenticated local HTTP service ↔ independently running business programs; raw message fidelity, real file bytes, no archive/AI policy.

**Architecture:** One asyncio runner hosts QQ gateway, aiohttp API and bounded sender/file workers. SQLite atomically stores raw events and recovery position; callers own their read cursors. Tk only manages configuration/lifecycle. Reuse proven QQ authentication/heartbeat and Windows DPAPI, delete archive code from installed package.

**Tech Stack:** Python 3.11+, aiohttp, httpx, websockets, SQLite, Tk/ttk, DPAPI, PyInstaller.

**Spec:** ../specs/2026-11-05-qq-message-relay-design.md (approved).

## Global Constraints

- Work in D:\Desktop\AI\qq-link-archive-bot on codex/initial-qq-archive (approved in-place); Python D:\CodexTools\python\Scripts\python.exe.
- New package qq_relay; old archive database retained, new default data/relay.sqlite. No archive/AI import or automatic webpage fetch.
- HTTP 127.0.0.1:17860; authenticated on every route, no CORS; no arbitrary local file path inputs.
- File max 200 MB; total cache 1 GB; retention 7 days; event payload retention cap 128 MB. Bounded workers and API bodies; limits configurable.
- Caller checkpoints after successful processing; replay before cursor expiry; report gaps explicitly.
- QQ C2C only; explicit reply/proactive modes, allowlisted targets. Default conservative reply budget 240s configurable; platform remains authoritative.
- Raw payload/attachment URLs/credentials never go into diagnostics or Git. Fake data and mocked QQ only in automated tests.
- Temporary test/build output D:\Cache\QQMessageRelay-20261105; bundle project dist/QQMessageRelay.

## Review Focus

- Stop while sync downloader runs: single-instance lock retained through executor shutdown (Task 4).
- Caller retries same Idempotency-Key with changed body: reject, never silently send new content (Task 1/3).
- Purge all events while stale reader resumes: retained cursor watermark still detects missing history (Task 1).
- Attachment filename/path, redirect or oversized body: stream safely within managed cache, preserve raw metadata on failure (Task 2).
- Crash after network send begins: persist unknown outcome, do not create a new reply sequence (Task 3).

### Task 1: Durable event/outbox/file repository

Files: src/qq_relay/__init__.py, store.py, config.py; tests/test_relay_store.py.
Interfaces: Store(path); ingest(account,event,session_id,sequence)->event_id|None; events(after,limit)->dict; checkpoint()->tuple; enqueue_message(key,body,target,reply_id)->dict; claim_message()/finish_message(); file metadata methods; allow/is_allowed.

- [x] Write failing tests for raw text/attachments/cards fidelity, atomic cursor, dedup, independent cursor reads/gap watermark, idempotency conflict and per-context reply sequence.
- [x] Run targeted tests, observe missing package failure.
- [x] Implement explicit schema, parameterized SQLite transactions, retention and queue/file quota enforcement. No business content parsing.
- [x] Verify targeted tests and commit.

### Task 2: QQ and file transport

Files: src/qq_relay/qq.py, files.py, network.py; tests/test_relay_transport.py.
Interfaces: QQClient.token()/gateway()/send(target,payload)->dict; upload(target,path,name,mime)->dict; Gateway(qq,sink,on_status). sink supplies enqueue()/checkpoint()/ready()/reset_checkpoint(). Files(store,root,limits).receive/upload/cache/read/download.

- [x] Add failing tests for HTTP message receipt, reply retry stable sequence, file upload bytes/partition, READY/Resume persistence, attachment redirects/limits/cache isolation.
- [x] Implement QQ client/gateway with existing heartbeat logic and safe errors; verify exact official prepare/part endpoints before multipart implementation.
- [x] Implement disk streaming, pinned public IP/TLS downloads and secure managed file IDs; leave plain link text untouched.
- [x] Verify transport tests and commit.

### Task 3: Service and local HTTP API

Files: src/qq_relay/service.py, api.py; tests/test_relay_api.py.
Interfaces: Relay(settings,store,qq); enqueue(event)->bool; send(body,key)->dict; status(); sender()/file_worker(); create_app(relay)->aiohttp.Application.

- [x] Add failing real-local-HTTP tests: auth rejection, long poll wakeup, independent read/replay, raw attachment event→bytes, external request→QQ send receipt, idempotency conflict/unknown and explicit unsupported/missing/bad targets.
- [x] Implement loopback-only API with Bearer, bounded JSON/multipart requests, cursor reads, opaque file IDs and safe error codes.
- [x] Implement persistent outgoing request state, no fixed business response; binding handling isolated and secrets redacted; explicit capability/error reporting.
- [x] Verify real HTTP integration and commit.

### Task 4: Shared lifecycle, preferences and desktop

Files: src/qq_relay/runtime.py, preferences.py, desktop.py, cli.py, __main__.py; launch_desktop.pyw, start-desktop.vbs, start.ps1; tests/test_relay_runtime.py, test_relay_ui.py.
Interfaces: Runtime.start(settings,pair)/stop()/drain()/running; preferences.load/save; DesktopApp(root,config_path); CLI gui/run/doctor.

- [x] Write failing lifecycle and real Tk control tests for config migration, DPAPI, immediate stop/restart, port conflict, stop during file job and no stale archive executable fallback.
- [x] Implement one lock scope outside asyncio.run; one backend for GUI and CLI; report API ready separately from QQ ready.
- [x] Replace archive/AI controls with QQ/API/data/cache configuration and run status. Keep secret masking, remember opt-in and nonblocking Tk polling.
- [x] Update entry points/package metadata, remove old archive package and obsolete business-specific tests (history remains in Git); retain/adapt meaningful protocol/security coverage.
- [x] Verify current full suite and commit.

### Task 5: Examples, packaging and review

Files: examples/echo.py, examples/files.py, README.md, docs/api.md, docs/verification.md.

- [x] Provide HTTP-only examples with cursor persisted after processing and idempotent response keys, no service internals imported.
- [x] Verify independent subprocess receives event and returns text/file through actual local HTTP server and mocked QQ.
- [x] Document complete requests/responses, limits/expiry, migration, failure modes and double-click use.
- [x] Build windowed QQMessageRelay EXE into project dist; run help and launcher checks. Use computer-use only if it identifies app safely.
- [x] Request fresh code review, fix Important findings with regression tests, run full suite and verify artifact.
- [x] Commit/push work branch; compare remote SHA. Verified remote code commit 62f858e9abd6b1ba4e2b93661ff268507a305a55 on codex/initial-qq-archive; see docs/verification.md.

## Verification checkpoint — 2026-11-05

41 tests passed; EXE build and help passed; independent review issues fixed with regression tests. Official QQ account integration and final visual inspection remain manual acceptance items. No real QQ credentials/messages were used.
