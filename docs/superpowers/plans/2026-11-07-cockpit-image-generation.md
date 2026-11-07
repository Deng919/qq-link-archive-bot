# Cockpit 图片生成 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 识别明确的自然生图请求，调用 Cockpit 图片接口并通过中转把生成图片发回 QQ。

**Architecture:** `commands.py` 只做确定性生图意图识别和提示词提取；`worker.py` 对生图事件调用 Cockpit `POST /images/generations`，接收实测支持的b64_json或data URL，不下载外部图片URL；将候选字节与MIME持久化后上传中转 `/v1/files`，再以文件消息发送。现有文字聊天、情感记忆、幂等和恢复逻辑保持不变。

**Tech Stack:** Python、httpx、SQLite、aiohttp、pytest；不新增依赖。

**Spec:** 用户已确认推荐方案：自然识别明确生图意图，兼容 `/image 描述`，不增加额外文字分类请求。

## Global Constraints

- 只有明确生图表达或 `/image ` 才进入图片链路；普通“图片是什么意思”等消息继续文字回答。
- Cockpit 图片接口使用 `gpt-image-2.5`，请求只发送用户提示词；不把情感记忆或私有历史拼进图片提示词。
- 只接受b64_json或base64 data URL；限制MIME、20MiB图片/32MiB响应与回复时限；拒绝所有外部URL，不引入下载网络边界。
- 生成结果发送前先持久化文件发送体和幂等键；失败、unknown、过期不补发或重复生成。图片文件不写入Git，受临时目录和中转文件配额限制。
- 文字消息、情感摘要和原始中转事件保持现有行为；非C2C、空提示词、附件生图歧义跳过或走文字处理。
- 临时验证使用 `D:\Cache\QQChatImage-20261107`；版本升至0.8.0，构建目录 `dist/chat-0.8.0/`。

## Review Focus

- 生图请求只生成一次；丢失文件发送回执时复用同一 file_id/消息体，不重新调用图片接口。
- 图片接口返回格式错误、data URL过大、HTTP图片URL重定向或内网地址时不把原始响应发给QQ，且后续文字消息继续处理。
- 生图请求的文字结果不进入情感历史；用户随后补充文字仍能使用原有对话和情感记忆。
- `failed`/`unknown`及回复期限保护与文字发送一致，图片生成较慢时不会主动补发过期消息。
- 图片 MIME/扩展名、文件名和中转文件接口边界符合现有安全限制。

### Task 1: 意图识别与测试

**Files:** `src/qq_chat/commands.py`, `tests/test_image_generation.py`。

- [x] 写失败测试：明确自然表达、`/image `、普通图片问题、空提示词、附件歧义的选择结果。
- [x] 运行单文件确认旧代码失败。
- [x] 实现 `image_prompt(event) -> str | None`，保守匹配常见生图表达并限制提示词长度。

### Task 2: Cockpit 图片到中转文件链路

**Files:** `src/qq_chat/worker.py`, `tests/test_image_generation.py`, `tests/test_chat_worker.py`。

- [x] 写失败HTTP用例：调用图片接口、data URL/b64_json解码、文件上传、文件消息发送、结果保存与恢复。
- [x] 运行并确认失败。
- [x] 实现受控图片请求、图片字节校验、中转上传和持久发送；图片事件固定 `chat_media=image-v1`，复用现有 jobs/body/request_id 恢复。
- [x] 补充异常、过期、失败/unknown、跨用户和重复恢复测试；运行聊天相关完整测试。

### Task 3: 交付

**Files:** `src/qq_chat/__init__.py`, `start-chat-desktop.vbs`, `docs/chat-module.md`, `docs/verification.md`, `src/qq_chat/MEMORY.md`, `src/qq_relay/MEMORY.md`。

- [x] 更新0.8.0文档和提示；构建、EXE帮助及真实Cockpit合成图片验证，不向真实QQ主动发测试消息。
- [x] 仅重启已核实身份且无pending的聊天实例；记录QQ、中转、Cockpit和文件发送状态。
- [x] 运行完整回归、独立审查、更新记忆，提交并推送工作分支，核实远端SHA。

## 执行结果

2026-11-07：发布版完整181项通过（165.93秒），包含图片专项39项。真实Cockpit生成1144069字节PNG，上传模拟中转1次/文件消息发送1次sent、无真实QQ测试发送、无本机临时缓存残留。独立只读复核无剩余Important。0.8.0最终构建和EXE帮助通过；仅重启空闲聊天实例，部署观察QQ在线、中转/Cockpit 200、实例锁持有、pending为0、聊天可见窗口0。记忆与验证文档同步，提交推送及远端SHA在最终交付前核实。
