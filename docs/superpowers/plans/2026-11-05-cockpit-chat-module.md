# Cockpit Chat Module Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** QQ 新消息自动经过独立聊天模块调用 Cockpit，并通过现有中转可靠回传。

**Architecture:** 新增独立 `qq_chat` 包；仅 HTTP 访问中转和 Cockpit。SQLite 保存读取位置、待确认回答及每用户有界历史，Tk 管理工作线程生命周期。

**Tech Stack:** Python 3.11+、httpx、SQLite、Tk、Windows DPAPI；不新增运行依赖。

**Spec:** `docs/superpowers/specs/2026-11-05-cockpit-chat-module-design.md`

## Global Constraints

- 当前 `codex/initial-qq-archive` 分支原位增加独立模块，不操作已运行中转进程、不修改旧 chatbot 项目。
- 首次启动从 `latest_cursor` 开始；10 轮成功回复历史、字符上限、顺序处理、回复期限内有界重试。
- 中转地址只接受回环 HTTP，Cockpit 回环 HTTP 或 HTTPS；禁用代理与重定向，不打印消息或密钥。
- 配置和数据库位于 `data/chat/`，不提交；默认本次窗口密钥，可选 DPAPI。
- Python `D:\CodexTools\python\Scripts\python.exe`，验证临时数据 `D:\Cache\QQChatModule-20261105`。
- 仅模拟 QQ 发送，实际使用由用户点击启动后发新消息触发。

## Review Focus

- 网络断在发送已接收、客户端未记 request_id 之间：恢复同键同体，不再次生成 AI。
- 切换中转地址/账户或源库重置：数据来源不一致时暂停，避免误认旧游标。
- 停止期间 AI 正在生成或长轮询：立即取消并同步等待退出，进度可恢复。
- AI 返回空内容、非文本或超长回答：明确失败且后续消息可继续，不发送畸形消息。
- 历史跨用户/账户泄露及超长积累：仅取对应会话、10 轮与字符上限。

## Task 1: Configuration and durable chat state

**Files:** `src/qq_chat/{__init__,config,state}.py`, `tests/test_chat_state.py`.

**Interfaces:** `ChatSettings(data_dir, relay_url, relay_key, ai_url, ai_key, model, system_prompt)`; `load_settings(path)`, `save_settings(path,settings,remember)`; `ChatState(path)` exposes `cursor`, `initialize`, `prepare`, `set_answer`, `pending`, `set_request`, `finish`, `history`, `stats`。有界清理在 `finish` 的事务中完成。

- [x] 写失败测试：配置地址/密钥验证、DPAPI 明文不存在、首次读取位置、原子完成与重启恢复、隔离/有界历史、来源变更拒绝。
- [x] 运行 `python -m pytest tests/test_chat_state.py -q`，确认缺少模块失败。
- [x] 实现最小配置、状态与实例锁；历史每会话最多10轮，总会话与终态记录有界，活动记录保留。
- [x] 相同命令通过后记录结果。

## Task 2: HTTP chat worker and recovery

**Files:** `src/qq_chat/{worker,runtime}.py`, `tests/test_chat_worker.py`.

**Interfaces:** `ChatWorker(settings, emit)` with async `run()`; `ChatRuntime.start(settings)`, `stop()`, `running`, `drain()` for desktop/CLI.

- [x] 先写本机模拟 HTTP 集成测试：首启跳过历史→新消息→正确 `/v1/chat/completions`→中转发送→确认sent→下一轮历史。
- [x] 增加401暂停、附件/超长跳过、游标410、过期事件、发送失联同键恢复、unknown、停止取消测试，观察失败。
- [x] 实现有界请求/重试；回答提交前持久化；发送终态与历史/游标原子完成；源库异常暂停。
- [x] 运行 state + worker 测试，通过后继续。

## Task 3: Desktop, launchers, packaging and delivery

**Files:** `src/qq_chat/{desktop,cli,__main__}.py`, `launch_chat_desktop.pyw`, `start-chat-desktop.vbs`, `build-chat-desktop.ps1`, `pyproject.toml`, `README.md`, `docs/chat-module.md`, `tests/test_chat_entrypoints.py`.

- [x] 写失败入口测试：CLI/源码 `--help`、配置验证先于网络、runtime stop/restart/lock。
- [x] 实现两页独立Tk窗口（连接/运行）、后台测试连接、密钥遮蔽与可选加密、有限日志与计数；独立源入口及版本化EXE构建。
- [x] 更新包发现包含 `qq_chat*`、命令行脚本；聊天构建独立0.1.0目录，中转增加来源标识校验后发布0.2.2，更新中转启动入口指向新构建。
- [x] 全套 `python -m pytest -q --tb=short --basetemp=D:\Cache\QQChatModule-20261105\final-pytest`：72 passed in 43.88s；两份桌面构建及 EXE `--help` exit 0。
- [x] 独立代码审查并修复403授权终态误暂停、换库旧回答可能回复其他用户的问题；原复现回归通过。真实QQ自动回复待用户新消息联调。
- [x] `git diff --cached --check`通过；功能提交 `6344b369dca2e356e9c41870645dea0ffde56043` 已推送 `codex/initial-qq-archive`，`git ls-remote`核实远端SHA相同；未提交配置、密钥、聊天数据或构建产物。
