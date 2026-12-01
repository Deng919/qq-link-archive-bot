# QQ 通信中转

独立的 QQ / 微信单聊 ↔ 本机 HTTP API 服务，支持官方 QQ 机器人、SnowLuma QQ 小号和本地微信适配器。外部模块收取消息、回传文本或文件，自行处理 AI、分类、归档和对话策略。

开发接手先读 [中转记忆](src/qq_relay/MEMORY.md)、[聊天记忆](src/qq_chat/MEMORY.md) 与 [工作约定](AGENTS.md)。每次较大更新或重要修复完成后，必须同步维护受影响模块的记忆。

独立的[微信群本地只读归档](docs/wechat-group-archive.md)可持续采集指定账号的单个群，保存本地历史、新增消息及已出现成员的本地备注/昵称映射。运行阶段只读文件，归档与游标同事务；不进入自动私聊；相邻 QQ Digest 已接入其归档，可复用原界面进行搜索、摘要、资料审核和收藏。

## 桌面使用

1. 双击 `start-desktop.vbs`，优先打开 `dist/0.3.0/QQMessageRelay/QQMessageRelay.exe`，没有新版包时使用源码。版本目录避免覆盖仍在运行的旧程序。
2. “连接配置”填写官方机器人的 AppID / AppSecret。默认 API 地址 `http://127.0.0.1:17860`，密钥自动生成。
3. 保存并启动，在“运行状态”分别检查 **API 地址** 与 **QQ 在线状态**。端口占用时修改端口后重启。
4. 复制绑定命令，在机器人 QQ 单聊中发送。绑定码10分钟内一次有效，不进入事件库。也可直接配置允许用户的 OpenID。
5. 向业务模块提供 API 地址和密钥，所有请求附 `Authorization: Bearer <密钥>`。

默认配置在 `data/desktop-settings.json`，传输数据在 `data/relay.sqlite`、`data/files/`。勾选“记住密钥”后用当前 Windows 用户 DPAPI 加密保存 AppSecret 和 API 密钥。未勾选时仅本次窗口有效，下次启动生成新 API 密钥。

旧桌面配置只迁移 QQ 凭据和允许用户，旧归档数据库保持原样。旧 AI/归档包已从源码和分发包移除，历史仍在 Git 中；目录名和 GitHub 仓库名沿用原名称。

## 模块接入

### Cockpit AI 聊天（独立模块）

微信/个人QQ小号默认静默，发送精确纯文本“开启聊天”启用、“关闭聊天”停用，两渠道独立且重启保留。静默不补答历史，共同记忆保留，群归档不受影响。

保持中转在线，双击 `start-chat-desktop.vbs`；填写中转API密钥、Cockpit地址/密钥和模型，测试并保存，到运行状态点“启动聊天”。直接发消息即可：AI在同一次回答中结合上下文理解用途，普通对话正常回答，资料或任务按具体内容回应，信息不足时简短澄清。无需唤醒词、模式切换或固定收件回执。

聊天模块0.11.0支持双方情感与相处记忆、文字及有限附件元信息输入，以及 Cockpit 图片生成；兼容 `/chat 内容` 和 `/image 描述`。链接不抓取、附件正文不读取。上下文按QQ用户隔离，保存最近10轮成功回复；独立情感摘要跨轮换和重启保留，可发送“查看情感记忆”或“清除情感记忆”管理。称呼按自然语境使用，关系根据真实相处逐步变化。图片请求生成后通过中转文件接口发回 QQ。旧历史保留原位，新上下文独立；首次启用不补答历史。原始消息继续保留在中转，分类落库、归档和转发执行需由业务模块实际接入。完整步骤见 [聊天模块说明](docs/chat-module.md)。

### 通用 HTTP 接入

| 接口 | 用途 |
|---|---|
| `GET /v1/status` | QQ 状态、能力、积压和恢复缺口 |
| `GET /v1/events?after=0&wait=25` | 长轮询原始事件，返回 next_cursor |
| `POST /v1/messages` | 带 Idempotency-Key 提交文本或文件发送请求 |
| `GET /v1/messages/{request_id}` | 查询 queued/sending/sent/failed/unknown |
| `POST /v1/files` | multipart 字段 file 上传字节，返回 file_id |
| `GET /v1/files/{file_id}` | 下载实际字节，?info=1 查询文件状态 |

详细字段、示例和错误见 [API 文档](docs/api.md)。每个调用方独立保存游标，处理成功后才推进。相同发送操作复用原幂等键和完全相同请求体；unknown 不要自动换新键重发。

### 独立调用示例

桌面启动并绑定后，PowerShell 设置 `QQ_RELAY_API_KEY` 为界面复制的密钥，然后运行：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' examples/echo.py --cursor data/example-text-cursor.json
# 或读取附件实际字节，再原样回传附件
& 'D:\CodexTools\python\Scripts\python.exe' examples/files.py --cursor data/example-files-cursor.json
```

示例只使用 HTTP，不导入服务内部包。`--url` 指定本机端口，`--once` 处理一批后退出。失败保留旧游标，附件失败需调用方决定跳过或处理。正式接入替换示例回声逻辑；未经更改的附件复用原 file_id。

## 开发与命令行

Python 3.11+；依赖 aiohttp、httpx、websockets；桌面使用 Tk，记住密钥需要 Windows。

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pip install -e '.[test]'
$env:PYTHONPATH = "$PWD\src"
& 'D:\CodexTools\python\Scripts\python.exe' -m qq_relay doctor
& 'D:\CodexTools\python\Scripts\python.exe' -m qq_relay --config data/desktop-settings.json run --pair
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --basetemp=D:\Cache\QQMessageRelay-20261105\pytest
.\build-desktop.ps1
```

CLI 可通过 QQ_BOT_APP_ID、QQ_BOT_APP_SECRET、QQ_RELAY_API_KEY 覆盖配置。CLI 必须设置 API 密钥或使用桌面已加密保存的密钥。doctor --online 只验证 token 与 gateway，不发送消息。GUI/CLI 使用同一 runner，停止会等待同步文件任务，实例锁保持到完整退出。

## 当前边界

- 官方机器人、SnowLuma 小号与微信均支持允许名单私聊；群聊和频道未接入。小号接收文字、链接与附件元信息，附件正文读取仍待实现。
- 默认单文件200MiB、缓存1GiB、事件128MiB、保留7天；发送队列200条，发送/文件元数据各2000条。满额明确报错，过期游标返回410。
- 回复使用240秒可配置保守预算；QQ平台仍限制权限、内容、频率和格式。主动发送需显式指定允许目标。
- 附件检查公开地址、全部DNS结果、重定向、TLS和流式大小；普通文本链接不抓取。fake-IP/保留地址会被拒绝，原始事件仍可读取。
- 本地事件可能包含个人内容和签名URL，诊断不输出原文或密钥。持有 API 密钥的本机模块均能读取数据并向允许目标发送，模块之间不做数据隔离。

验证和真实账号待联调项见 [验证记录](docs/verification.md)。

## 微信共用聊天

可通过本地原生适配器将微信与现有 QQ 聊天共用同一 Cockpit、角色和明确关联的记忆，回复回到原平台。配置、能力边界与启动入口见 [微信接入](docs/wechat.md)。

## QQ 小号共用聊天

SnowLuma OneBot 可作为 `qq_personal` 平台接入同一中转，显式关联后沿用原 QQ 与微信共同记忆。配置、运行依赖和恢复边界见 [QQ 小号接入](docs/personal-qq.md)。
