# 本机 API v1

基址 `http://127.0.0.1:17860`。所有请求均需 `Authorization: Bearer <api_key>`，包括状态、文件、未知路由。不接受 Origin，Host 仅允许127.0.0.1或localhost。密钥需为24至256个可见ASCII字符，不包含空格/换行；不要放进URL。

## 收取事件

`GET /v1/events?after=0&limit=100&wait=25`

- after：调用方最后成功处理的本地event_id，初次为0，每个模块独立维护。
- limit：1–100；wait：0–25秒，新事件立即唤醒。
- 返回 `{"events":[...],"next_cursor":123}`，空批次保持原游标。

每项包含 event_id、platform、account、scene、sender、message_id、timestamp、received_at、content、attachments、raw。received_at是本机接收Unix时间。timestamp保留平台原值；raw保留完整JSON，包括卡片、引用和未知字段。正文不改写空白、标点或链接，空正文附件也交付。normalized附件在原字段上增加file_id，下载异步完成；元数据满时保留原附件并标记transfer_error=file_records_full。

按账户、发送者、消息ID、场景消息索引去重；事件和网关恢复点在同一事务提交。读取不删除数据，模块处理成功后原子保存next_cursor，失败用旧游标重读。

过期游标返回410：`{"error":"cursor_expired","oldest_cursor":122}`。调用方应记录缺口，再明确选择从122继续。超前游标返回400及latest_cursor。网关session失效时status.recovery_gap=true，平台从未交付的离线消息无法由本机补齐。

## 发送请求

`POST /v1/messages`，JSON，附 `Idempotency-Key: <1至128字符>`：

```json
{"type":"text","reply_to":123,"content":"  正文和链接 https://example.org\n"}
```

默认mode=reply，reply_to是本机事件ID；目标和QQ msg_id由该事件确定，不可同时传target。0.2.2起status含数据库持久随机stream_id，调用方可在发送JSON中附同名字段，来源不匹配时在查幂等记录和解析目标前返回409 relay_stream_changed；用于防止数据库替换后旧编号指向其他用户。正文非空，UTF-8上限16000字节，整个JSON上限64KiB。回复预算默认240秒，取平台时间与接收时间中较早者；实际QQ限制可能更低。

主动发送须显式指定，目标必须绑定或在配置允许列表中：

```json
{"type":"text","mode":"proactive","target":"允许的OpenID","content":"来自业务模块"}
```

实际账号需要平台主动发送权限，失败不自动切换发送方式。

HTTP202返回request_id、state、body、target、reply_id、msg_seq、result、error、created、expires。`GET /v1/messages/{request_id}` 查询：

| state | 含义 |
|---|---|
| queued | 持久化后等待发送 |
| sending | 发送任务已开始 |
| sent | 平台成功回执，消息ID在result.id，平台去重回执可能为空 |
| failed | 明确拒绝、过期或文件准备失败，error为安全错误码 |
| unknown | 发送后网络中断或进程退出，是否送达不确定 |

相同键和完整请求体返回原request_id，更改请求体返回409。原事件过期后，在发送记录保留期内仍能得到原请求。被动回复重试复用同一msg_seq，主动发送遇到不确定网络结果不自动重发。unknown不应自动换新键发送。终态发送记录保留7天（可配置），删除后旧键不再具备去重保障。

## 文件

`POST /v1/files`，multipart/form-data唯一字段file，上传真实字节，不接收本机任意文件路径。流式写入受管目录，120秒预算；默认上限200MiB，先按上限预留缓存配额，成功后改为实际大小；空文件不支持。返回201：

```json
{"file_id":"32位不透明标识","size":7,"state":"ready"}
```

调用示例：

```python
import httpx
with httpx.Client(base_url="http://127.0.0.1:17860", headers={"Authorization":"Bearer <api_key>"}) as client:
    with open("report.pdf", "rb") as file:
        uploaded = client.post("/v1/files", files={"file":("report.pdf", file, "application/pdf")}, timeout=130)
        uploaded.raise_for_status()
        file_id = uploaded.json()["file_id"]
    request = client.post("/v1/messages", headers={"Idempotency-Key":"report-123"},
                          json={"type":"file","reply_to":123,"file_id":file_id})
    request.raise_for_status()
```

持久化file_id和完整发送体，重试复用原值；重新上传再换file_id会导致幂等冲突。未经修改的入站附件可直接使用原file_id回传。

`GET /v1/files/{file_id}?info=1` 返回file_id、filename、content_type、size、state、error、created，不包含下载URL；原签名URL仍在已鉴权raw事件中。状态为pending/downloading/uploading/ready/failed/expired，未就绪size可能是预留上限。

`GET /v1/files/{file_id}` 返回真实字节，固定application/octet-stream。未就绪或失败返回409、state和transfer_error；过期/文件丢失返回410，不存在返回404。失败不删除原始消息。

QQ发送使用官方upload_prepare → HTTPS PUT分片 → upload_part_finish → files合并 → messages媒体发送。每次生成新的file_info，避免过期媒体令牌；大小、格式与账号权限以QQ实际返回为准。

## 状态与边界

`GET /v1/status` 返回stream_id、qq、scenes、capabilities、latest_cursor、oldest_cursor、recovery_gap、queued_messages、file_limit、file_quota、reply_seconds。stream_id同一数据库重启保持不变，新建数据库生成新值。API可用和QQ在线分别判断。支持场景仅c2c。

## 微信通道

中转可选地连接一个仅监听 `127.0.0.1` 的微信适配器。微信适配器复用本地数据库读取和原生发送实现，向中转提供同样的 `/v1/status`、`/v1/events` 、`/v1/files` 和文字/文件 `/v1/messages` 接口；它不需要也不能访问 QQ 凭据。微信事件会带 `platform: "wechat"`，回复根据原事件自动回到微信。适配器不可用时 QQ 通道继续运行。

聊天模块仍只消费中转的统一事件流。若要让 QQ 和微信共享上下文，在聊天配置的 `identity_map` 中为两个渠道配置相同的 `logical_user`；没有映射时按平台、账户和发送者隔离。

绑定命令 `/relay-bind <一次性码>` 10分钟有效，属于内部控制消息；其他业务命令原样交付。未允许用户的消息不交付。配置允许列表可以移除，通过绑定加入的用户持久保存在传输库中。

默认事件128MiB、文件总缓存1GiB、保留7天；发送与文件元数据各限2000条，等待发送200条。文件在传输或在途发送引用时延后清理。过期文件删除失败（例如Windows上仍在HTTP下载）会在后续维护重试，实际删除前继续占用配额，不中断服务。元数据额外保留一个周期，并在实际清除文件后删除，之后404。维护每60秒执行。普通事件容量满返回507且不推进恢复点；文件配额不足仍交付原始事件，附件标记failed。

主要错误：401 unauthorized；403 origin_forbidden/target_not_allowed；400 invalid_request/unsupported_message_type/reply_context_required；409 idempotency_conflict/reply_expired/file_not_ready；410 cursor_expired/file_expired；413 file_too_large/request_too_large；503 send_queue_full；507 event_capacity_exceeded/file_quota_exceeded/file_records_full/send_records_full。

持钥模块处于同一本机信任域，模块之间不做数据隔离。诊断不包含原文、密钥或QQ响应正文；没有消费者注册、ACK或业务路由。

微信主动发送须带 `platform: "wechat"`，回复从 `reply_to` 对应事件推导平台；默认主动平台仍为 QQ。状态新增 `wechat`（enabled/online/error）和聚合 `online`。微信允许名单、适配器 stream_id 和发送队列与 QQ 分开校验。详情见 [微信接入](wechat.md)。

## QQ 小号平台

SnowLuma 事件为 `platform: "qq_personal"`，与旧官方 `qq` 独立。回复由原事件路由，主动文字/文件须明确 `platform: "qq_personal"`。状态增加 `qq_personal`（enabled/online/error），聚合 online 包含此通道。只接白名单私聊；附件元信息和完整 raw 可读，未创建自动下载文件，不能把入站附件视为已有本地 file_id。账号绑定、最近100条接收窗口及 unknown 语义见 [QQ小号接入](personal-qq.md)。
