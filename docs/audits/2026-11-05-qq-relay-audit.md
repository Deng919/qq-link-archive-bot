# QQ 机器人职责与实现自查

日期：2026-11-05。检查版本：94be8455404f7950fedfea0c44a2ed708bb42fa0。

## 结论

用户当前要求：独立、可被其他模块调用的 QQ 通信中转工程，传递对话、聊天文本、文件与链接。分类、归档、AI 决策由调用方负责。

当前实现是链接归档应用，尚不满足该要求。64项旧测试通过，覆盖的是归档产品及其桌面管理，并未验证通用中转合同。不能通过重命名界面或关闭摘要开关完成职责转换。

## 范围与证据

已检查全部14个源码模块、2个启动脚本、桌面入口、8个测试文件、配置/依赖/Git忽略与既有验证说明。没有向真实 QQ 用户发送消息，没有读取实际用户聊天库或密钥。

- 全套测试命令：`D:\CodexTools\python\Scripts\python.exe -m pytest -q --basetemp=D:\Cache\QQRelayAudit-20261105\tests`。
- 结果：64 passed in 9.81s。首次运行因缓存父目录不存在产生setup错误；创建父目录后重新全量运行取得上述结果。
- 离线行为探针：`D:\Cache\QQRelayAudit-20261105\probe-results.json`；全部使用虚构用户、消息、附件和模拟HTTP响应。
- CLI锁探针：`D:\Cache\QQRelayAudit-20261105\cli-lock-result.json`；无网络连接。

## 主要发现

### P1：业务策略耦合进传输链路

位置：`bot.py:78-131`、`cli.py:54-77`、`desktop_runtime.py:114-132`。

Bot直接执行归档命令与链接入库，始终启动网页整理任务，并可调用AI。普通聊天触发“请直接发送 HTTP(S) 原网址”。这是实际离线复现结果。应由中转向外部模块交付事件，回复内容由调用方提供。

### P1：缺少其他模块的双向接入接口

位置：`__init__.py:1-5`、`cli.py:94-113`，完整源码/依赖搜索。

公开导出仅包含ArchiveService/IngestResult/Store。没有本机API服务器、事件订阅、调用方确认、发送请求入口或中转客户端。直接操作QQClient需要自己管理token、生命周期及上下文，不能作为现有运行实例的接入合同。

### P1：丢失附件、卡片、引用与原始事件

位置：`bot.py:44-76`、`storage.py:34-38`。

入站只读取owner/id/content/timestamp，附件、ark_data、msg_elements、message_scene及外层事件信息不保存。仅附件消息被替换为`__missing_url__`。离线探针确认附件元数据丢失。官方现行C2C文档包含这些字段；中转必须保留完整原始事件，并提供可用的附件传递方式。

### P1：收发内容会被业务过滤改写

位置：`bot.py:16-19,55,64-67,114`。

入站strip去除首尾空白；空正文和长正文被替换为内部标记；出站过滤网址、把点替换为中点并截断1500字符。离线探针确认文本不再与调用方内容一致。纯中转应保留原文；超限、平台拒绝和不支持类型返回明确错误。

### P1：发送仅支持固定文本回复且无可用回执

位置：`qq.py:80-98`、`bot.py:118-121`。

只构造msg_type=0，Bot固定使用msg_seq=1，240秒后直接完成队列而不发送；无文件上传/媒体发送；丢弃平台返回的消息ID。模拟HTTP探针确认发送成功返回None。外部模块无法获得发送ID、关联文件、区分去重结果或执行同一上下文的多次回复。

### P1：CLI停止时仍可提前释放实例锁

位置：`cli.py:59-80,134`。

桌面路径已把锁移到asyncio.run外侧，但CLI仍在协程内持锁。取消asyncio.to_thread包装任务后，底层网页整理线程可能继续运行；协程返回先释放锁，asyncio.run才等待executor。离线探针确认旧线程仍存活时另一runner可取得相同数据库锁。重构后全部入口应共用同一生命周期管理实现。

### P2：恢复与队列合同不足以支撑外部模块

位置：`qq.py:104-105,142`、`storage.py:128-156`。

恢复session_id/sequence仅在内存；现有数据库队列不保存完整事件，也没有可供调用方读取的游标/重试结果。进程内断线恢复测试有效；重启后接续和模块暂时离线后重读尚无相应机制/测试。传输缓存应有明确保留期限和游标过期提示；调用方自行保存处理位置即可，不必引入服务端消费者管理。

### P2：界面及测试围绕归档产品，验收标准偏离

位置：`desktop.py:90,116,154-177`、`tests/test_archive.py`、`tests/test_enrichment.py`、`tests/test_desktop_ui.py`。

UI为Cockpit/归档库管理，没有服务API地址、调用凭据、传输状态或联调页。缺少“外部程序接收事件→处理→回传文本/文件”的端到端用例。旧测试通过不等于新需求完成。

## 已有可复用能力

- QQ鉴权、token刷新、心跳、Hello超时、进程内Resume和重连退避已有实现与模拟测试。
- 数据库参数化查询、入站去重、有界积压、QQ用户白名单/一次性绑定已有测试。
- Windows DPAPI实测加解密及取消记住后移除密钥；Git忽略本地凭据、数据库、缓存和构建产物。
- Tk主线程更新、后台停止等待已有测试。视觉点击/缩放验收仍受既有工具窗口识别限制。

## 官方协议核对

2026-11-05经AnySearch读取QQ官方页面：

- [C2C事件](https://bot.q.qq.com/wiki/develop/api-v2/autogen/event/c2c_message_create.html)：附件、卡片、引用、消息场景及索引字段。
- [单聊文件上传](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_files.post.html)：支持图片、视频、语音、文件；媒体返回file_info和ttl。项目当前没有实现。
- [单聊发送](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)：文本/富媒体、回复序号、消息ID与错误码。页面概述和msg_id字段分别给出不同被动回复有效期，不能将其中一种解释成已实测结果。
- [收发概述](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html)：支持场景与富媒体流程；主动消息仍依赖权限、用户设置和平台频控。

协议支持与真实账号权限要分开验证。当前没有真实QQ凭据/用户联调，尚不能确认本账号的附件事件、发送权限或持续运行表现。

## 建议修订方向

以“QQ ↔ 中转服务 ↔ 外部业务模块”为数据路径。服务负责原始事件交付、文件传输、鉴权、重连、去重与发送回执；外部模块负责理解对话、分类、归档和AI。详细修订建议见`../superpowers/specs/2026-11-05-qq-message-relay-design.md`。该建议尚待用户确认，产品源码本轮未改动。
