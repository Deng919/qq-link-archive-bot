# 微信与 QQ 共用聊天

中转 0.3.0、聊天 0.11.0 支持一个本地微信适配器。QQ 仍使用官方机器人 C2C；微信通过绑定账号的数据库增量读取和原生接口发送，不使用 OCR、UIA 或模拟点击。

## 支持范围

- 微信文字、链接标题/描述/URL、其他卡片及附件元信息进入统一 `/v1/events`。
- 文字和文件可从统一 `/v1/messages` 发回微信；生图结果按原始平台发送。
- 图片接收只报告附件状态，没有原图识别。收到文件后可报告本地完整性状态，但聊天 AI 不读取文件正文或抓取链接网页。
- 原生接口仅验证过 Weixin 4.2.0.53，对 DLL 路径、SHA256、函数代码、进程启动时间及账号映射做检查。升级微信后需要重新适配。
- 原生单条文字限制为 4095 UTF-8 字节，超长会明确失败，不截断或拆成多个可能重复的请求。
- 不包含朋友圈发布、微信登录或其他平台接入。

## 运行

Python 3.11+，安装本项目及 `wechat` 可选依赖。数据库读取依赖的 Apache-2.0 源码与修改说明在 `src/qq_relay/wechat_native/NOTICE.md`。

微信私人配置示例（自行填写昵称，账号标识不要提交 Git）：

```json
{
  "data_dir": "D:\\Apps\\MyBot\\private-wechat",
  "port": 17861,
  "expected_nickname": "微信小号昵称",
  "target_nickname": "唯一允许的联系人昵称"
}
```

`data_dir` 应只允许当前 Windows 用户和 SYSTEM 访问；其中数据库解密缓存包含私人数据。数据库密钥和 HTTP 密钥用当前 Windows 用户的 DPAPI 加密，拒绝明文缓存回退。首次运行只从现有聊天尾部开始，不把旧消息重新交给 AI。

源码运行前把 `PYTHONPATH` 指向 `src`：

```powershell
python -m qq_relay.wechat_native.server --config <微信私人配置>
```

适配器仅监听 `127.0.0.1`，生成 `bridge-key.dpapi`。在中转配置中设置 `wechat_url`、加密保存的 `wechat_key` 和独立的 `wechat_allowed`。QQ 的允许名单不能授权微信联系人。

聊天配置 `identity_map` 可显式关联两端身份：每项有 `platform/account/scene/sender/logical_user`。同一人的两项填写相同 `logical_user`，且至多包含一个 QQ 成员；该成员作为既有 QQ 记忆锚点，旧对话和情感摘要不搬迁、不覆盖。无映射时按平台隔离；已有映射不能静默改归属，影响 pending 的改变被拒绝。清除共同记忆会同时作用于两端。

准备好三份配置后，使用默认工具 Python 无窗口启动：

```powershell
.\start-unified.ps1 -BridgeConfig <微信配置> -RelayConfig <中转配置> -ChatConfig <聊天配置>
```

脚本先验证微信和中转 HTTP 就绪，再启动聊天。日志默认在 `D:\Cache\QQWeChatBot\logs`。已有聊天实例由数据库锁拒绝重复启动；脚本不会自动停止其他进程。已有旧版桌面包不会随源码自动升级，不应使用旧包保存新增配置。

## 发送与恢复

入站事件与游标同事务提交，源读取/文件校验在写事务外。两层发送队列分别持久化：主中转的 request_id 作为适配器幂等键。直到原生发送后回读绑定账号的新消息并取得服务器 ID，才确认 sent；queued/sending 不代表已送达，unknown 不自动换键重发。

HTTP 适配器来源必须与中转持久保存的 stream_id 一致；首次验证完成前保留 queued，换源时暂停微信发送。微信断线不停止 QQ，SQLite 短暂忙锁会异步等待。

## 本机部署（2026-11-21）

- 程序：`D:\Apps\QQWeChatBot-2026-11-21`，本机启动入口 `start-local.ps1`。
- 原配置、聊天历史和中转数据：`D:\Desktop\AI\qq-link-archive-bot\data`。
- 微信私人数据：上述 `data\wechat-native`；原配置/聊天库备份在 `before-unified`，密钥仍为 DPAPI。
- 验证材料：`D:\Cache\WeChat-Unified-Chat-20261121`。真实发送与用户新消息的验收范围见 `verification.md` 最新节。
