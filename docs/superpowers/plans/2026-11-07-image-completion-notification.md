# 生图完成主动通知 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复真实QQ分片编号兼容性，并让新生图结果主动发送给任务发起人。

**Architecture:** 中转沿用既有proactive接口；聊天在新任务持久记录交付方式，固定主动文件发送体与原接收人。旧任务只复用原记录，生成和上传仍单次执行。

**Tech Stack:** Python、httpx、SQLite、QQ官方接口、Cockpit。

**Spec:** `docs/superpowers/specs/2026-11-07-image-completion-notification-design.md`

## Global Constraints

- 接收人必须为该任务原始事件发起人，且由中转授权名单校验。
- 主动发最终图片，不追加重复完成文案；保留固定发送体、幂等键和request_id查询。
- 只升级后新建的生图任务启用主动交付，旧任务不改发送模式。
- 生图只调用一次、网络等待最多1小时、图片不写入对话/情感历史。
- 真实验证只上传测试图片，不向QQ发送测试消息；保存本机3600秒预算、凭据与历史。

## Review Focus

- 含reply_to的旧图片任务恢复后仍使用原体。
- 主动结果无法确认时不更换模式或键重发。
- 主动权限拒绝不会触发再次生图或阻断后续文字。
- 延迟生成后仍可发主动结果，不接受过期旧消息重新开始付费生图。
- 接收人不能被提示词或附件内容替换。

### Task 1: 真实上传修复
- [x] 观察真实upload_prepare只输出结构及安全数字，确认分片从1开始。
- [x] 编号0/1与无效编号回归先复现失败，再修复并运行专项。
- [x] 实际分片PUT被本机非公网DNS拦截；不放宽防护，改为官方小图base64直传。先复现2项失败再修复，真实1144069字节合成PNG经生产上传函数取得file_info；不发消息。

### Task 2: 主动图片交付
Files: `src/qq_chat/state.py`, `src/qq_chat/worker.py`, `tests/test_image_generation.py`。
- [x] 先补失败用例覆盖主动接收人、迟完成、恢复、旧任务和权限拒绝。
- [x] 新任务写入交付标记，主动file消息不携带reply_to，固定原始sender和stream_id。
- [x] 生成开始时检查原消息有效性，使用jobs.created加3600作为持久总任务预算；成功后的交付不再使用原回复时限。独立审查发现的预算刷新已用2项失败用例复现并修复，11项完成通知用例通过。
- [x] 完成通知11项及发布版完整215项通过。

### Task 3: 构建和部署
- [x] 发布中转0.2.3、聊天0.9.0并更新启动器、使用文档。
- [x] 构建两份EXE并验证帮助入口。
- [x] 仅在已核实身份的空闲中转/聊天实例部署，保持Cockpit运行；验证在线、预算、锁和窗口。

### Task 4: 交接和提交
- [x] 更新两模块及chatbot记忆，区分真实上传、模拟发送和待用户收图。
- [x] 提交必要源码、测试、文档；推送工作分支并核对远端SHA。
