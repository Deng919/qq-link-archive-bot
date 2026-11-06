# Continuous Chat Switch Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 一次开启连续闲聊，一次返回中转，减少每条消息的前缀输入。

**Architecture:** 本地选择器判断控制文字、单次命令和强制中转内容。SQLite meta保存按会话隔离的开关，事件JSON保存选择结果，完成发送的事务同时变更开关与读取位置。

**Tech Stack:** 现有Python、SQLite、httpx、Tk，无新依赖。

**Spec:** `docs/superpowers/specs/2026-11-06-chat-switch-design.md`

## Global Constraints

- 默认纯中转；只有明确开启后普通文字才进入AI。
- 文件、链接和业务命令保留原文，不调用AI；确认控制不调用AI。
- 不更改中转职责、现有密钥、来源保护、幂等键与旧待确认消息的恢复规则。
- Python `D:\CodexTools\python\Scripts\python.exe`；测试与启动缓存 `D:\Cache\QQChatSwitch-20261106`。

## Review Focus

- 用户A开启不影响用户B；重启后保持模式。
- 控制确认不会成为AI历史，也不会多次提交。
- 新事件准备后选择结果固定，恢复不重新解释旧普通业务消息。
- 开启期间链接、附件和业务命令仍不交AI。
- 过期开启不启用、过期关闭仍关闭，避免旧消息意外开启AI。

## Task 1: Selection and persistence

- [x] 先写失败测试：控制与连续消息、隔离、重启、强制中转内容、单次命令兼容、过期控制；观察到15项预期失败。
- [x] 实现 `select_chat(event, enabled=False)`；准备事件保存 `chat_input` 和 `chat_mode`。
- [x] 完成事务变更会话开关，历史只使用选中的正文；旧记录保留回退判定。
- [x] 51项初轮针对测试通过；补充失败/未知/过期恢复3项回归并修复开启确认门槛。

## Task 2: Desktop and delivery

- [x] 更新界面、0.3.0入口和使用文档。
- [x] 最终全套106项测试通过（70.49s），审查复验18项开关测试通过；构建和EXE入口退出0。
- [x] 核实旧聊天进程身份后正常关闭，沿用原加密配置打开新版；发现中转未运行后恢复，最终聊天0.3.0运行、开关就绪且QQ在线。
- [ ] 仅提交本次源码、测试和必要文档，推送并核对远端提交。
