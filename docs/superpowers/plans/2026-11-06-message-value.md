# AI 输入输出中判断用途 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 收到消息后在同一次 Cockpit 回答中理解用途，取消机械回执与唤醒门槛。

**Architecture:** 沿用 HTTP 消费、SQLite 待发和幂等送达。`commands.py` 仅准备兼容命令和有限附件元信息；`state.py` 固定新版输入并隔离旧记录；`worker.py` 单次生成回复，服务约束与角色提示同时进入系统消息。

**Tech Stack:** Python、httpx、SQLite、pytest、aiohttp、PyInstaller；不新增依赖。

**Spec:** `docs/superpowers/specs/2026-11-06-message-value-design.md`

## Global Constraints

- Cockpit 为统一 AI 渠道；用途判断属于一次正常输入输出，不增加分类请求。
- 不读取网页或附件正文、不执行业务任务，不删除中转原消息。
- 新上下文按账户/场景/用户隔离，最近10轮、最多24000字符；旧历史保留原位。
- 保留来源绑定、回复期限、先保存正文、完整幂等发送与已提交请求只查询的恢复行为。
- 本轮在当前 `codex/initial-qq-archive` 分支实施；数据、配置、缓存、构建产物不提交。

## Review Focus

- 无唤醒词的短句和带链接的问题均须进入同一次 AI 回答。
- 附件仅传有限元信息，签名URL与原始平台载荷不能随元信息进入 AI。
- 旧已缓存回执不能升级后重新生成或补发；有 request_id 时只查送达。
- AI 错误不能伪装成收件/归档成功；失败不写成功上下文。
- 过期、跨用户、换来源与丢失发送回执仍遵守原恢复约束。

### Task 1: 替换机械分流并验证

**Files:** `src/qq_chat/{commands,state,worker,config}.py`，`tests/test_{chat_commands,chat_sessions,natural_chat,transfer_receipts,chat_worker}.py`。

**Interfaces:** `message_text(event) -> str | None` 返回正文及有限附件元信息；新事件固定 `chat_policy='purpose-v1'`、`chat_input`。`ChatState` 现有公开方法与发送体保持兼容。

- [x] 写失败用例：普通短句/任务/链接各1次AI且发送AI原回答；后续短句包含同用户上一轮；附件元信息不含签名URL；空白跳过、空命令帮助；旧pending三态只查不补发。
- [x] 运行对应 pytest，确认因旧机械分流或元信息缺失而失败。
- [x] 最小实现：删除业务关键词与聊天模式门槛；新增输入格式化与系统行为约束；保留请求及送达逻辑。新命名空间只写确认 sent 的有效输入输出。
- [x] 更新已被本次需求取代的旧分流测试，保留/扩充来源、重试、有效期及隔离覆盖；运行完整 pytest。

### Task 2: 交付与实际入口

**Files:** `src/qq_chat/{__init__,desktop}.py`、`start-chat-desktop.vbs`、`docs/chat-module.md`、两份模块 `MEMORY.md`、`docs/verification.md`。

**Interfaces:** 聊天版本0.6.0，构建路径 `dist/chat-0.6.0/QQCockpitChat/QQCockpitChat.exe`；后台仍为现有配置路径的 `qq_chat` 命令行实例。

- [x] 更新版本、UI说明和文档；审查实现与边界，修复重要问题。
- [x] 完整回归、构建、EXE `--help`；通过固定合成消息验证真实 Cockpit 回答，不向真实 QQ 发测试消息。
- [x] 核实聊天进程身份和空闲状态，只重启本模块；保留配置与历史。核实实例锁、运行状态和中转在线。
- [x] 同步记忆及本轮验证结果；只提交本次源码、测试及必要文档，推送并比对远端 SHA。

## 执行结果

2026-11-06：新行为用例先失败21项；聊天专项61项通过，完整仓库113项通过。独立只读审查无Critical/Important问题。0.6.0构建及EXE帮助通过，真实Cockpit的4条合成输入输出通过；仅重启空闲聊天实例，QQ在线且聊天可见窗口0。配置/历史原位保留，业务实际接入待办。Git提交推送与远端SHA在交付前核实。
