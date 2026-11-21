# SnowLuma QQ 小号接入

日期：2026-11-21。

## 架构与配置

`snowluma.py` 通过本机 OneBot HTTP 接口接收白名单私聊并发送文字/文件；Relay 作为 `qq_personal` 持久平台转交给现有聊天模块。继续使用同一 Cockpit、模型、人物和记忆。

中转 Settings 新增 `personal_qq_url`、`personal_qq_key`、`personal_qq_account`、`personal_qq_allowed`。地址仅允许本机 HTTP 根地址，key 与其他密钥一起 DPAPI 保存，账号及白名单只在私人配置填写。源码桌面保存会保留这些字段；新增字段由 Settings/配置工具填写，未增加桌面编辑表单。旧版 EXE 不应保存新增配置。

聊天配置 `identity_map` 增加 `platform=qq_personal` 的 account/scene/sender/logical_user，与既有微信和官方 QQ 项使用同一 logical_user。保留原 `qq` 项作为 hash 锚点；不搬迁旧对话，不改现有归属。所有关联端共享查看/清除记忆操作。

## 收发与恢复

- 读取前核对 `get_login_info`，每2秒查询允许联系人最近100条服务器私聊；过滤群聊、临时会话、本人出站及非白名单。历史接口去掉的 post_type/self_id 由已核对的账号恢复，原始段和卡片保存在事件 raw，聊天只收正文和有限附件元信息。
- 首次启动从当前时间建立游标；后续重叠读取，以平台/账号/联系人/原消息ID去重。来源、事件与游标同事务提交，换账号/换源拒绝继续。窗口超过100条且越过游标时报 `onebot_history_gap` 暂停，不自动跳过缺口；需维护者确认恢复点。不能无限补读历史，聊天仍跳过过期输入。
- 文字用 text segment 保留 CQ 字符原文；图片用 image segment，其他文件用 file segment，均只发送中转已校验的本地路径。回复按 reply_to 自动路由，主动发送须显式 `platform=qq_personal`。
- SnowLuma 的 send_private_msg 在服务器发送响应完成后返回成功。只有成功状态、retcode=0且有效 message_id 才记 sent；异步、模糊响应、HTTP中断和执行失败保守记 unknown，不自动重发。中转本地幂等键持久，SnowLuma 本身不提供同键去重，重启中的 sending 按 unknown 保留。

## 本机运行

- SnowLuma：`D:\Apps\SnowLuma-v2.4.2`，WebUI 127.0.0.1:5099，OneBot HTTP 127.0.0.1:3000。仅手工确认并载入指定小号，自动载入保持关闭；重启 SnowLuma 后需要重新载入指定 QQ 进程。
- 统一程序：`D:\Apps\QQWeChatBot-2026-11-21`，入口 `start-local.ps1`。SnowLuma在线并载入账号后启动统一程序；若重启SnowLuma，provider会自动恢复接口连接。
- 私人配置/数据继续位于 `D:\Desktop\AI\qq-link-archive-bot\data`；本轮临时验证和备份位于 `D:\Cache\SnowLuma-Unified-QQ-20261121`，不提交。

状态 API 增加 `qq_personal.enabled/online/error`，聚合 online 任一平台在线即可；小号暂时离线不阻塞微信或原官方 QQ。QQ Digest 业务归档、链接网页抓取及附件正文分析仍未接通。实际验证范围见 [验证记录](verification.md)。
