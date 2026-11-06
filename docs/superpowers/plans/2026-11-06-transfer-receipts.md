# 中转回执修复计划

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每条新中转消息有本地收件确认，明确聊天邀请得到AI回复。

**Architecture:** 在现有聊天消费者中持久化回执选择，复用发送与恢复路径。传输模块继续只提供原始消息API。

**Tech Stack:** Python、SQLite、HTTPX、现有HTTP集成测试、PyInstaller。

**Spec:** `docs/superpowers/specs/2026-11-06-transfer-receipts-design.md`

## 约束

不调用AI生成回执；不宣称业务完成；不补发过期消息；保留旧缓存安全规则；只重启已核实的聊天进程。

## 任务

- [x] 增加邀请与文字/链接/附件回执失败用例，再实现最小修改。
- [x] 更新旧测试中静默行为预期，保留旧缓存不重新提交的用例。
- [x] 验证过期、丢失发送回执、已提交请求重启恢复及完整回归。
- [x] 更新说明，审查代码，构建0.5.0，应用于后台聊天实例并检查服务状态。
- [x] 记录实际验证结果；源码、测试和必要文档作为本轮提交范围。

交付时提交并推送工作分支、核实远端SHA；最终分支与提交号在交付回复中报告。
