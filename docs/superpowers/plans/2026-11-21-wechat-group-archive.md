# 微信群只读采集 Implementation Plan

> For agentic workers: Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization.

Goal: 将指定微信群本地记录持续归档，支持重启增量恢复。

Architecture: FileOnlyDB 复用解密，关闭运行时内存读取；GroupArchive 通过 ReceiveAdapter 的 sink 同事务落库。独立 CLI 和后台入口，私聊中转不参与。

Tech Stack: Python、SQLite、现有 DPAPI/SQLCipher 解密。

Spec: docs/superpowers/specs/2026-11-21-wechat-group-archive-design.md

## Global Constraints

- 默认 Python 为 D:\CodexTools\python\Scripts\python.exe。
- 微信原文件只读；凭据、私人配置与消息不得入 Git。
- 运行阶段不读内存、不注入、不发送、不自动调用 AI。

## Review Focus

- 缺密钥和新分片不得静默回退内存读取。
- 源文件变化或不完整 WAL 不得提交游标。
- 归档失败需同时回滚消息与游标。
- 换账号/群不能复用原归档状态。
- 日志与状态不得包含正文或账号标识。

## Task 1: 文件读取与原子归档

Files: 新增 src/qq_relay/wechat_native/archive.py、tests/test_wechat_archive.py。

Interfaces: FileOnlyDB(account_dir, directory, expected_nickname); GroupArchive(db, group_id, path).poll(limit=500)；CLI --config PATH {run,once,status,search}。

- [x] 编写失败测试：使用真实合成 SQLite 分片检查只查询目标群、去重/重启、跨分片发送者、sink 失败回滚和绑定拒绝；检查缺密钥禁止提取、WAL 失败及文件变化拒绝。
- [x] 运行新测试观察失败，再实现上述接口及只含数量的状态输出。
- [x] 专项与现有微信接收回归，独立代码审查并修复重要问题。

## Task 2: 部署与真实验证

Files: start-wechat-archive.ps1、docs/wechat-group-archive.md、README.md、src/qq_relay/MEMORY.md、docs/verification.md。

- [x] 使用首次初始化得到的 DPAPI 材料与明确群绑定，在私人 data 子目录归档。
- [x] 验证真实历史归档、重复轮询/重启恢复和后台状态；记录可核实的数量及限制。
- [x] 更新项目文档与模块记忆；交付提交包含本计划，推送及远端 SHA 核对结果随交付汇报。
