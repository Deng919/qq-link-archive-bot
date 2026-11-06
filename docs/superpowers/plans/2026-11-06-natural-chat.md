# Natural Chat Activation Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用自然称呼和上下文延续闲聊，默认与明确业务优先中转。

**Architecture:** 本地称呼/任务/道别规则选择消息；SQLite记录600秒会话时限及每条事件的固定选择；复用原发送与历史事务。

**Tech Stack:** 现有Python、SQLite、httpx、Tk；不新增依赖或分类AI。

**Spec:** `docs/superpowers/specs/2026-11-06-natural-chat-design.md`

## Global Constraints

- 保持服务无窗口；不改变中转与Cockpit进程或复制密钥到命令行。
- 默认中转，任务优先并静默结束当前闲聊；原文仍由中转保留。
- 600秒时限，只有成功闲聊延续；旧布尔开关不无限保持。
- Python `D:\CodexTools\python\Scripts\python.exe`；测试/构建日志 `D:\Cache\QQNaturalChat-20261106`。

## Review Focus

- 称呼位于引用/正文中间、姓名介绍或明确任务中，不能误唤醒。
- 业务任务后的补充文字不能进入仍开启的闲聊。
- 超时、重启、旧布尔开关与用户之间的状态隔离。
- 自然唤醒直接回复而非丢弃正文；失败/未知不新开会话。
- 已选事件、幂等发送、旧pending回退不能退化。

## Task 1: Rules and session state

- [x] 写失败测试：自然称呼与道别、任务优先、超时延续、旧模式迁移、上下文过滤；先观察到16项预期失败，补充常见变体及业务迁移红绿回归。
- [x] commands.py增加本地识别，state.py固定决定并保存过期时刻，worker.py支持有正文的自然开启与静默业务退出。
- [x] 针对测试通过并回归已有聊天规则；修复审查发现的礼貌/人称/裸业务动词漏判，以及旧缓存业务安全否决。

## Task 2: Verification and silent rollout

- [x] 更新界面提示、文档、0.4.0版本与启动入口。
- [x] 最终全套145项通过（86.80s），独立审查复验已报问题解决；构建与EXE帮助退出0。
- [x] 在途0后仅重启命令行和路径已核实的聊天后台；0个可见服务窗口，中转在线鉴权通过，Cockpit返回200，聊天实例锁有效。
- [ ] 仅提交本次源码/测试/文档，推送并核对远端SHA。
