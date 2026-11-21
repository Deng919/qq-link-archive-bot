# 微信与 QQ 共用聊天机器人 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 让 QQ 和微信事件共用现有聊天 worker，并将回复路由回原渠道。

**Architecture:** 中转 Store 的事件和发送记录增加平台字段。QQ 网关保持现状；微信通道通过小型适配器协议写入规范化事件并接收文字发送请求。聊天 worker 继续消费统一 `/v1/events`，不复制 AI 和记忆逻辑。

**Tech Stack:** Python 3.11、SQLite、aiohttp、pytest、现有 HTTP API。

**Spec:** `docs/superpowers/specs/2026-11-21-wechat-unified-chat-design.md`

## Global Constraints

- 微信只允许显式配置的本地账号和版本。
- 不使用 OCR、UI 自动化或模拟点击。
- 微信适配器不得把密钥、数据库和聊天原文写入版本库。
- 回复必须保持现有幂等和 unknown 不换键原则。

## Review Focus

- 旧 SQLite 数据库升级：没有 platform 列的事件和发送记录必须按 QQ 兼容。
- 微信发送不确定：不能自动换幂等键重复发送。
- 微信通道暂停：QQ 通道仍要继续收发。
- 链接 XML 和附件元信息：原文保留但不能自动抓取网页或读取文件内容。
- 逻辑用户映射：未映射的 QQ/微信用户不能共享上下文。

---

### Task 1: 规范化事件与发送记录

**Files:**
- Modify: `src/qq_relay/store.py`
- Modify: `src/qq_relay/service.py`
- Test: `tests/test_relay_multichannel.py`

**Interfaces:**
- `Store.ingest_normalized(event: dict) -> int | None`
- `Store.event(event_id)` returns `platform`.
- `Store.enqueue_message(..., platform: str = "qq")` stores the platform.

- [x] Write failing tests for legacy rows, normalized WeChat events, and platform aware idempotency.
- [x] Run the focused tests and verify the expected missing-method/schema failure.
- [x] Implement the smallest SQLite migration and normalized ingest path.
- [x] Run focused tests and then the existing relay store tests.
- [x] 将本任务改动汇入最终功能提交。

### Task 2: Channel protocol and routing

**Files:**
- Create: `src/qq_relay/channels.py`
- Modify: `src/qq_relay/service.py`
- Test: `tests/test_relay_multichannel.py`

**Interfaces:**
- `ChannelError` carries safe errors and uncertainty.
- `WeChatChannel.poll() -> list[dict]`.
- `WeChatChannel.send_text(target: str, content: str, *, reply_to: str | None) -> dict`.
- `Relay.sender()` selects the channel from the persisted outgoing row.

- [x] Add fake QQ/WeChat channels and failing routing tests.
- [x] Run the tests to verify routing is not yet implemented.
- [x] Implement channel registration and route text and file replies.
- [x] Verify QQ behavior and WeChat behavior independently.
- [x] 将本任务改动汇入最终功能提交。

### Task 3: WeChat event pump and configuration boundary

**Files:**
- Modify: `src/qq_relay/config.py`
- Modify: `src/qq_relay/runtime.py`
- Modify: `src/qq_relay/service.py`
- Create: `src/qq_relay/wechat.py`
- Test: `tests/test_relay_multichannel.py`

**Interfaces:**
- `WeChatProvider` protocol with `status()`, `poll()`, `send_text()` and `close()`.
- `Relay.wechat_pump()` writes provider events through `Store.ingest_normalized`.
- Provider failure pauses only the WeChat channel and emits a safe status.

- [x] Add fake provider tests for polling, deduplication and isolated failure.
- [x] Run focused tests to establish the failing provider path.
- [x] Implement provider boundary and runtime task wiring.
- [x] Verify shutdown closes the provider and does not stop QQ tasks.
- [x] 将本任务改动汇入最终功能提交。

### Task 4: Logical user mapping and documentation

**Files:**
- Modify: `src/qq_chat/state.py`
- Modify: `src/qq_chat/worker.py`
- Modify: `src/qq_chat/config.py`
- Modify: `docs/api.md`
- Modify: `src/qq_chat/MEMORY.md`
- Modify: `src/qq_relay/MEMORY.md`
- Test: `tests/test_chat_multichannel.py`

**Interfaces:**
- Event identity is `(platform, account, scene, sender)` unless a configured logical user map supplies an explicit shared ID.
- The AI input remains the existing `message_text(event)` contract.

- [x] Add failing tests for shared mapped context and isolated unmapped context.
- [x] Implement mapping at the chat state key boundary.
- [x] Verify links remain plain input and no URL fetch is called.
- [x] Run the full project suite and record the result.
- [x] Commit and push the feature branch.

## 实际执行记录

新增原生HTTP常驻桥、DPAPI无明文回退、线程归属/发送等待/SQLite忙锁/换源恢复回归。前三任务合并为本功能最终提交，未逐任务单独提交。部署采用D盘程序副本和参数化无窗口启动入口。最终验证范围与待验收项以 `docs/verification.md` 最新节为准。
