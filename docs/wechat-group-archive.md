# 微信群本地只读归档

更新：2026-12-01。

## 当前能力

独立采集指定账号的一个微信群，首次归档电脑已同步的历史，之后每60秒轮询新增记录。文字、链接/文件卡片、图片等类型的正文和原始字段保存到本地 SQLite；不下载附件、不抓链接、不调用 AI 或 MyCortex、不向群发送消息。图片/语音等二进制媒体的正文理解尚未接入。

这条采集路径独立于现有 QQ/微信自动私聊。2026-11-22已在相邻 QQ Digest 以负数内部关系键和独立微信来源绑定接入，可在原群聊、查找、摘要、候选审核和收藏流程整理。原生字符串标识仍单独保留，不冒充QQ号；Digest仅只读本归档，不访问微信进程或密钥。MyCortex自动保存默认关闭。

界面入口：`D:\Desktop\QQ Digest.lnk`，新版程序 `D:\Apps\QQDigestDesktop-2026-12-01-MediaGuard-Release\QQDigestDesktop.exe`。Digest按原同步间隔导入（默认10分钟），本采集器仍每60秒运行；打开Digest后可在“群聊”选择微信来源，也可手动更新消息。完整接入约定见相邻项目 `docs/wechat-sources.md`。

## 名称与读取提醒

归档增加`archive_sender_names`保存本群已出现发送者的显示名，取本地联系人备注，其次昵称，缺失则保留原生标识；不解析未经验证的群昵称。每轮批量读取一次联系人快照，空轮询也可更新名称。联系人读取失败时消息/名称/游标共同回滚，不丢弃失败批次。Digest读取映射并通过现有重复导入回填历史显示名，消息ID、正文、时间及来源保持。

成功状态写`last_success_at`，暂停/重试保留上次成功。相邻Digest会在源心跳过期、解密材料或格式异常时显示持续警示和去重弹窗，旧归档仍可看；提示检查来源/读取规则，恢复验证后解除。不会自动读进程内存提取新密钥或从网络下载解析规则。完整机制见相邻`docs/source-health.md`。

## 账号与材料

首次初始化需单独授权只读微信进程内存，核对期望昵称、账号目录和唯一群后保存 DPAPI 材料。初始化试验脚本在本机受限缓存目录，不是运行入口。正式采集器只接受已经配置的账号和材料，没有自动提取、账号发现/切换或发送能力。

`keys.dpapi` 保存逐库密钥；可选 `master.dpapi` 保存授权初始化得到的主材料，用来离线派生新增分片。没有主材料时，出现未覆盖的新分片会以 `keys_unavailable` 暂停，不能自动读取内存。本机本轮只取得逐库材料，没有保存主材料。密钥失效后需要重新确认初始化，不能保证微信更新后继续兼容。

私人配置 `config.json`：

```json
{
  "account_dir": "D:\\ExistingWeChatData\\synthetic-account",
  "directory": "D:\\ExistingProject\\data\\wechat-group-archive",
  "expected_nickname": "Synthetic",
  "group_id": "synthetic@chatroom"
}
```

目录必须在微信账号目录之外，并限制为当前 Windows 用户与 SYSTEM；凭据、配置、缓存和归档不入 Git。保存的 DPAPI 材料仅供同一 Windows 用户使用。

## 本机部署与运行

- 程序：`D:\Apps\QQWeChatBot-2026-11-21`。
- 私人配置和归档：`D:\Desktop\AI\qq-link-archive-bot\data\wechat-group-archive`。
- 归档库：上述目录的 `archive.sqlite`，包含群消息；`decrypted` 包含所需数据库的解密副本；`status.json` 仅有数量、状态、时间及进程号。
- 初始化、合成测试与脱敏验收记录：`D:\Cache\WeChat-GroupArchive-20261121`。
- 标准输出/错误：`D:\Cache\QQWeChatBot\logs\wechat-archive.*.log`，不输出账号或消息正文。

无窗口启动：

```powershell
& 'D:\Apps\QQWeChatBot-2026-11-21\start-wechat-archive.ps1' -Config 'D:\Desktop\AI\qq-link-archive-bot\data\wechat-group-archive\config.json'
```

同一归档库只允许一个采集实例；第二个实例拒绝启动。当前用户已登记 Windows 登录启动项 QQWeChatGroupArchive，会在登录时调用上述脚本。后台退出后可用此命令重新启动，游标和归档原位恢复。检查 `status.json` 的更新时间与进程存活情况，旧心跳不能代表仍在采集。

从源码或部署目录运行 CLI（PYTHONPATH 指向对应 src 和可选 deps）：

```powershell
python -m qq_relay.wechat_native.archive --config <私人配置路径> once
python -m qq_relay.wechat_native.archive --config <私人配置路径> status
python -m qq_relay.wechat_native.archive --config <私人配置路径> search --text <关键词> --limit 20
```

本机将 `python` 替换为 `D:\CodexTools\python\Scripts\python.exe`。`once` 每次最多处理500条，已运行后台时不要同时执行；`search` 只读归档库，输出正文供本地查看。`status` 只展示最近保存的心跳，不读取微信。

## 存储、恢复与边界

`archive_messages` 保存显式 `platform='wechat'`、字符串群和成员标识、分片、local_id、服务器ID、时间、类型、正文、原始字段及采集时间。二进制原始字段以 base64 表示。发送者按消息所在分片的 Name2Id 解析，无法解析则留空。每个归档绑定账号和单一群，不能修改配置借用原库采集另一群。

ReceiveAdapter 的去重身份为群/分片/local_id，游标为每分片 `(sort_seq, local_id)`；归档和游标同事务，写入失败全部回滚。WAL 合并校验头、帧校验和及世代，应用所有页面类型到最后提交位置；源文件在读取期间变化或 WAL 合并失败时重试，不推进游标。身份和密钥问题暂停并退出，不发消息绕过。

只采集电脑已经同步到本地的记录，不能补齐手机独有历史。当前游标假设分片消息顺序追加；游标之前的迟到插入或旧记录编辑不自动回补。解密副本包含完整所需消息分片，最终归档仅查询指定群，不上传这些副本。

本轮真实历史、运行期新增消息、重复/重新打开及只读检查见 [验证记录](verification.md)。

消费端已把确认的纯媒体协议表示为明确未读取占位，带说明/转写或未验证字段保留原文；上游本归档仍保存原始XML与原生定位，不做媒体内容识别。消费端表示修正与源读取解密是不同阶段，详见相邻Digest的本轮验证记录。
