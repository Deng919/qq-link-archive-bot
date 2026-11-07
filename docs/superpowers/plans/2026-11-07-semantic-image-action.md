# 语义生图动作修复 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 正常对话可发起可执行的生图动作，修复固定开头漏识别及历史错误能力自述。

**Architecture:** 保留现有明确指令直达通道，在已有一次Cockpit文字回答的内部JSON加入可空image_prompt动作；先持久化动作，再复用图片生成、上传、主动交付和恢复。给文字模型提供同用户最近3个生图任务的状态，不提供图片内容。

**Tech Stack:** Python、httpx、SQLite、Cockpit。

**Spec:** 用户既有“直接让AI判断用途，属于输入输出一部分”要求及当前截图中的语义识别问题；沿用已批准 `2026-11-07-image-completion-notification-design.md` 的发送与恢复约束。

## Global Constraints

- 不增加独立分类调用；只有明确请求才可由模型返回生图动作。
- 图片模型只接收最终图片描述，不附带历史或情感摘要。
- 带附件的参考编辑仍不执行；模型动作校验类型、长度和Unicode。
- 动作在付费生图前固定，接收人仍来自原任务sender，恢复不重跑文字判断或图片生成。
- 图片不写入情感/普通对话历史；状态上下文按原会话隔离，不含提示词、账号或文件标识。
- 保留1小时总任务预算、主动发送、旧任务原体原键及未知结果处理。

## Review Focus

- 图片动作的reply为空仍可执行；普通空回复仍失败。
- 无效image_prompt不得退化为付费调用。
- 参考附件不能通过模型动作绕过。
- 持久化动作后重启直接恢复图片链路，不再次调用文字模型。
- 发送状态与用户隔离，历史否认工具不能覆盖当前能力。

### Task 1: 复现和协议
- [x] 补截图语义动作、校验、附件、恢复和状态隔离用例，先观察旧实现失败。
- [x] 扩展内部JSON解码及提示词；两字段旧响应继续作为文字回复兼容。

### Task 2: 状态与执行
- [x] 新消息保存附件布尔标记；固定AI图片动作并复用已实现链路。
- [x] 提供同会话最近3个终态图片状态给正常文字调用。
- [x] 专项及完整测试，真实Cockpit合成文字动作验证，不新增付费图片或QQ测试消息。

### Task 3: 发布
- [x] 聊天0.10.0构建、帮助与空闲后台部署；中转/Cockpit保持运行。
- [x] 更新模块、主项目记忆及验证文档；提交并推送工作分支，核实远端SHA。
