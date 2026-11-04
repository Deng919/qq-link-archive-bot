# QQ Link Archive Bot Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Deliver an independent, reusable QQ private-message link archive bot.

**Architecture:** SQLite is the source of truth; a Python ArchiveService handles ingestion independently of QQ. A small QQ API client and WebSocket runner persist events before dispatching work. CLI supports offline use and exports.

**Tech Stack:** Python 3.11+, sqlite3, httpx, websockets, BeautifulSoup, pytest.

**Spec:** ../specs/2026-11-04-qq-link-archive-bot-design.md (approved in chat with project location changed to D:\Desktop\AI\qq-link-archive-bot).

## Global Constraints

- Independent Git repo at D:\Desktop\AI\qq-link-archive-bot; no dependency on qq_digest.
- Python tooling: D:\CodexTools\python\Scripts\python.exe.
- Secrets from environment only; ignore runtime data and credentials.
- QQ C2C only; public HTTP(S) page metadata; optional Cockpit AI only.
- Persist links before enrichment; five links maximum per QQ message.
- User isolation, conservative URL deduplication, bounded work and retries.
- No real QQ messages sent during automated tests.

## Review Focus

- Signed URLs: query ordering and values must survive normalization.
- QQ redelivery after crash: persisted event state must not skip unprocessed work.
- DNS rebinding/redirects: validate and pin each public connection target.
- QQ reply uncertainty: same msg_id/msg_seq on retry; never erase saved links.
- Malformed AI or HTML: bounded, validated data, no command execution.

### Task 1: Durable reusable archive core

Files: src/qq_link_archive/{__init__,urls,storage,service}.py; tests/test_archive.py.
Interfaces: Store(path), ArchiveService(store).ingest(owner, message_id, text), Store.list/search/get/export(owner=None).

- [ ] Write tests for five-link limit, signed URLs, durable saves, per-owner isolation, duplicate events and separate-source notes.
- [ ] Run `python -m pytest tests/test_archive.py -q`; expected missing implementation failure.
- [ ] Implement URL extraction/validation, SQLite schema, atomic event+link ingestion and query API.
- [ ] Run full `python -m pytest -q`; expected green, then commit.

### Task 2: Safe page enrichment and optional AI

Files: src/qq_link_archive/{fetch,ai}.py; service.py; tests/test_enrichment.py.
Interfaces: fetch_page(url)->Page; AIEnricher.enrich(title,text)->dict; ArchiveService.enrich_pending(owner=None, limit=5).

- [ ] Write tests for blocked networks/redirects, bounded responses, fetch failure preserving URLs, and invalid model outputs.
- [ ] Run focused tests; expected failure for absent behavior.
- [ ] Implement bounded downloader with public DNS validation and pinned connection, HTML extraction, optional schema-validated AI and persistent statuses.
- [ ] Run full suite; expected green, then commit.

### Task 3: QQ protocol, authorization and command handling

Files: src/qq_link_archive/{config,qq,bot}.py; tests/test_qq.py.
Interfaces: Settings.from_env(), QQClient.token/gateway/reply(), Bot.handle_event(payload), Gateway.run().

- [ ] Write tests covering actual C2C event shapes, pairing, authorization before work, token refresh, passive reply context, retry identity, durable recovery and heartbeat/resume.
- [ ] Run focused tests; expected missing behavior failure.
- [ ] Implement bounded event inbox, recoverable processing, QQ queries, safe replies, controlled retry and reconnect.
- [ ] Run full suite; expected green, then commit.

### Task 4: CLI, operation guide and independent packaging

Files: src/qq_link_archive/{cli,__main__}.py; .env.example; start.ps1; README.md; tests/test_cli.py; docs/verification.md.
Interfaces: `python -m qq_link_archive {doctor,run,add,list,search,export,retry}` with explicit DB support.

- [ ] Write subprocess CLI tests for add/search/export and configuration errors without leaking secrets.
- [ ] Run focused tests; expected absent entrypoint failure.
- [ ] Implement CLI and Chinese setup/security/runtime docs; record factual verification limitations.
- [ ] Run full suite and build/install verification; request independent code review, fix important findings with RED/GREEN tests, then commit.

## Execution record

Native inline execution in this session. Fresh repo supplies isolation; no worktree needed. Document decisions and test evidence in docs/verification.md. User-approved scope and location are sufficient authorization to build; do not ask the same approval again.
