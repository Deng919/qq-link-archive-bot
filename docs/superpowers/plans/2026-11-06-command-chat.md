# Explicit Chat Command Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 默认原文中转，只有 `/chat 内容` 调用六喰闲聊。

**Architecture:** 独立聊天消费者在本地确定命令边界；中转保留全部事件。聊天状态保存原事件，AI和聊天历史仅使用命令正文；旧上下文保留并隔离。

**Tech Stack:** 现有Python、httpx、SQLite、Tk，无新依赖。

**Spec:** `docs/superpowers/specs/2026-11-06-command-chat-design.md`

## Global Constraints

- 现有工作分支和QQ中转保持运行；业务模块尚未指定。
- 普通消息不发送AI、不发送自动QQ回执、不改写原始事件。
- 使用 `D:\CodexTools\python\Scripts\python.exe`；缓存 `D:\Cache\QQChatCommand-20261106`。
- 配置和密钥仅本地加密保存，不提交；仅重启已核实身份的聊天窗口。

## Review Focus

- `/chatty`、正文中提及`/chat`、其他业务命令不触发。
- 去掉命令后保留正文内部换行/空白。
- 旧普通消息的已保存回答不因恢复而重新发送。
- 旧普通对话不能进入新闲聊上下文。
- 任何独立业务消费者仍可读到完整原文和附件。

## Task 1: Command filter and state migration

**Files:** `src/qq_chat/commands.py`, `worker.py`, `state.py`; `tests/test_chat_commands.py` and existing chat tests.

- [x] 写失败测试并运行，确认普通消息目前会错误调用AI；新增16项失败符合预期。
- [x] 实现 `chat_text(content: object) -> str | None`，共享给worker与历史写入；普通消息仅完成本消费者记录。
- [x] 保护旧待确认回答，隔离旧历史命名空间；调整旧测试的输入为显式闲聊，保留原断线/幂等/来源测试。
- [x] 36项针对性测试通过，独立审查复跑通过。

## Task 2: Desktop, build and activation

**Files:** `desktop.py`, `__init__.py`, `start-chat-desktop.vbs`, `README.md`, `docs/chat-module.md`, `docs/verification.md`.

- [x] 更新界面提示、启动脚本和版本到聊天0.2.0；文档清楚说明业务接口与闲聊触发方式。
- [x] 全套88项测试通过（57.15s），独立审查无Critical/Important；构建成功，EXE `--help`退出0。
- [x] 加密保存六喰角色卡配置，仅重启本次管理的聊天窗口；0.2.0运行中、等待 `/chat`，中转API鉴权通过且QQ在线。
- [ ] 验证只包含本次源码/测试/文档，提交推送并核对远端SHA。
