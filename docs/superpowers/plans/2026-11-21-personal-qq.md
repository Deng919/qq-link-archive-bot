# QQ 小号接入 Implementation Plan

Goal: 指定小号通过 SnowLuma 接入现有统一聊天与共同记忆。
Architecture: qq_personal provider 轮询 OneBot；中转持久事件和来源，聊天复用原 QQ 记忆锚点。
Tech Stack: Python/httpx/SQLite/现有 aiohttp API。
Spec: ../specs/2026-11-21-personal-qq-design.md

## 约束与检查

只操作已确认账号和联系人；不记录私人标识/正文/密钥；unknown 不重试；不改原记忆锚点；回复和文件按来源路由。验证换账号、模糊回执、重复轮询、附件元信息、GUI保存配置。

## 实施

- [x] 先增加失败测试：配置保存、三平台共同记忆、来源/白名单/发送路由。
- [x] 新增 src/qq_relay/snowluma.py，实现本机地址校验、账号核对、历史归一化、发送。
- [x] 扩展 config/preferences/desktop/service/runtime/store 与 qq_chat config/state。
- [x] 专项及完整回归，检查部署配置和 pending，更新 D盘源码并仅重启对应模块。
- [x] 真实新 QQ 消息→Cockpit→QQ回复，核对共享记忆和微信在线。
- [x] 更新 README、模块记忆与验证记录；交付时提交推送并核对远端SHA。
