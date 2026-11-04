# QQ 链接归档机器人

独立 Python 工程：把网址发给 QQ 机器人，自动去重保存，后台提取网页标题、正文摘录，并可用 Cockpit 本地 API 生成摘要和标签。

归档核心可作为 Python 包复用，也能离线通过命令行操作。它不依赖 `chatbot/qq_digest`，不读取其数据库，也不自动同步其资源库。

## 你会得到什么

- QQ 单聊发网址＋备注；每条最多5个链接。
- 先保存再整理，网页或 AI 失败仍保留链接。
- 重复事件不重复收藏；再次分享同一链接保留新的备注。
- `最近`、`搜索 关键词`、`查看 编号`、`帮助`。
- 一次性绑定或 OpenID 白名单，QQ 查询按用户隔离。
- SQLite、JSONL 导出、可调用的 Python API。
- 心跳、断线恢复、有界重试；回复失败不会回滚收藏。

首版支持含 HTTP(S) 原网址的文字。分享卡片、截图和合并转发如果没有可读取的网址，会提示发送原网址。不会下载附件、绕过登录或运行网页脚本。

## 本机快速启动（Windows）

工程路径：`D:\Desktop\AI\qq-link-archive-bot`。

### 桌面窗口（推荐）

双击工程中的 **`start-desktop.vbs`**，无需输入命令或单独安装 Python。此入口优先使用已生成的 `dist\QQLinkArchiveBot\QQLinkArchiveBot.exe`；没有桌面包时才使用本机 Python。

1. **连接配置**：填写 QQ 开放平台的 AppID、AppSecret，点“测试 QQ 连接”。该测试验证鉴权和网关接口；启动后收到 QQ 的 READY/RESUMED 事件才显示“在线”。
2. **运行与绑定**：点“启动机器人”，复制绑定命令，在自己的 QQ 中单聊发给机器人。首次绑定成功后直接发送网址即可。后续可取消“启动时生成绑定命令”。
3. **归档库**：搜索收藏、选中查看详情、复制原网址，或导出全部为 JSONL。QQ 注册、体验号码和权限仍需在官方后台设置，窗口内提供入口。

“保存配置”会保存非密钥字段。默认 AppSecret 和 Cockpit 密钥仅在本次窗口使用；勾选“记住密钥”后，使用当前 Windows 用户的 DPAPI 加密保存。取消勾选并再次保存会移除已保存的加密密钥。运行期间先停止机器人，再修改配置；关闭窗口会等待此窗口启动的后台工作停止。

双击入口的配置文件：`D:\Desktop\AI\qq-link-archive-bot\data\desktop-settings.json`；默认归档库：同目录 `archive.sqlite`。源码与桌面包经该入口使用同一份配置。直接运行 EXE 时，配置默认在 EXE 所在目录的 `data\`，可通过 `--config` 指定。密钥加密文件只适用于对应 Windows 用户，不作为跨机器凭据备份。

Cockpit 摘要为可选项，填写实际基础地址和模型名称后启用。当前机器 fake-IP DNS 对网页整理的限制仍适用，原网址会保存，可在详情中查看失败原因。

### 命令行启动

本机 `D:\CodexTools\python\Scripts\python.exe` 已具备运行依赖，可直接：

```powershell
Set-Location D:\Desktop\AI\qq-link-archive-bot
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1 -Pair
```

启动脚本会询问 AppID 和 AppSecret，密钥输入不回显，仅传给本次 Python 子进程。然后控制台显示一次性绑定命令，在自己的 QQ 中单独发给机器人即可。绑定码10分钟过期，成功一次即失效。

以后运行不需要 `-Pair`：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start.ps1
```

凭据没有保存到磁盘，因此新开终端会重新询问。也可通过你自己的凭据管理工具注入环境变量。使用 Ctrl+C 停止，不会自动注册开机启动。

默认数据库：`D:\Desktop\AI\qq-link-archive-bot\data\archive.sqlite`（通过启动脚本运行时）。程序实际打印绝对路径；直接使用 Python/已安装 CLI 时，默认是当前工作目录下的 `data/archive.sqlite`。

### 创建 QQ 机器人

1. 在 [QQ 开放平台](https://q.qq.com/#/apps) 创建机器人，AI 服务步骤可选“稍后连接”。
2. 在开发设置获取 AppID、AppSecret；不要把密钥发到聊天或提交 Git。
3. 事件接入选择 WebSocket，并启用单聊消息能力。按账号实际权限配置服务范围，将自己的 QQ 加入内部体验号码。
4. 运行本工程，完成绑定，再直接发送一条公开网址测试。

平台权限、沙箱/体验用户和服务范围以你的管理后台为准。无需为本工程搭建公网回调服务器。[官方接入说明](https://bot.qq.com/)

### 配置环境变量

| 变量 | 用途 |
| --- | --- |
| `QQ_BOT_APP_ID` | QQ 机器人 AppID，联网运行必填 |
| `QQ_BOT_APP_SECRET` | AppSecret，联网运行必填 |
| `QQ_ARCHIVE_DB` | 数据库路径；建议绝对路径 |
| `QQ_ARCHIVE_ALLOWED_OPENIDS` | 可选，逗号分隔的允许用户；也可本机 `run --pair` 绑定 |
| `QQ_ARCHIVE_AI_BASE_URL` | 可选，Cockpit 的兼容接口基础地址，例如 `http://127.0.0.1:端口/v1` |
| `QQ_ARCHIVE_AI_MODEL` | 可选，Cockpit 实际提供的模型名称 |
| `QQ_ARCHIVE_AI_KEY` | 可选，接口需要时填写 |

`.env.example` 只是配置说明，程序不会自动加载 `.env`。QQ 号码不是 OpenID；不要拿自己的 QQ 号填白名单。没有白名单或已绑定用户时，普通启动会提示使用 `run --pair`，不会默认对所有人开放。

AI 默认关闭：不配置时保存标题和正文摘录；配置后仅调用指定 Cockpit 接口，没有其他模型服务兜底。AI 会接收网页标题和提取后的正文，接口不可用或返回格式错误会记录失败，原始收藏仍可查询。需要同时配置基础地址和模型。

## 命令行与复用

在其他机器安装（Python 3.11+）：

```powershell
python -m pip install -e ".[test]"
qq-link-archive --help
```

不安装本工程也能从源码运行：在工程根目录设置 `$env:PYTHONPATH = "$PWD\src"`，然后使用以下命令。

```powershell
# 只检查配置是否存在，不联网、不建数据库、不输出密钥
python -m qq_link_archive doctor

# 验证真实 token 和 gateway，不发送 QQ 消息
python -m qq_link_archive doctor --online

# 离线添加；不需要 QQ 或 AI 凭据
python -m qq_link_archive add "https://example.com/article" --note "下次阅读" --owner local

# 查询；本机 CLI 默认为管理员，可查询所有用户，可用 --owner 限定
python -m qq_link_archive list --owner local
python -m qq_link_archive search "阅读" --owner local

# JSONL 输出到终端，可自行重定向到选定文件
python -m qq_link_archive export --owner local

# 把失败的整理任务重置为等待状态（不改变已保存的网址）
python -m qq_link_archive retry --owner local --enrich

# 换数据库时，--db 放在子命令之前
python -m qq_link_archive --db "D:\YourProject\archive.sqlite" list
```

`add --enrich` 会抓取页面；不带此参数仅保存。`retry --enrich` 每次最多整理20条；运行中的机器人会继续消费等待记录。

Python 调用示例：

```python
from qq_link_archive import ArchiveService, Store

store = Store("data/my-links.sqlite")
archive = ArchiveService(store)
result = archive.ingest("my-user", "unique-source-message-id", "有用的资料 https://example.com/article")
archive.enrich_pending("my-user", limit=1)  # 可选联网整理
item = store.get("my-user", result.items[0]["id"])
matches = store.search("my-user", "资料")
jsonl = store.export("my-user")
```

其他项目可导入这个包，或读取其 JSONL 导出。`Store`/CLI 属于受信任的本机管理接口；对外接入时必须传入对应用户，不能把 `owner=None` 暴露给远程用户。

## 保存与回复的含义

“已保存”表示 SQLite 已提交成功，随后后台按顺序整理；不代表摘要已经完成。发送“查看 编号”查询标题、分类和整理状态。没有 AI 时显示正文摘录及“未分类”。

回复仅使用用户消息的 `msg_id`，重试沿用相同 `msg_seq`。当前官方文档对被动回复时间存在不同描述，本工程保守限制在原消息4分钟内，不会转为主动推送。过期消息仍保存链接，但不再尝试回复；失败回复保留在数据库中，重启后可在有效期内重试。

默认不在 QQ 回复中回显原网址，并过滤标题/摘要里的网址，减少未登记域名造成的发送失败。原始网址可通过本机 Python API/导出取得。

## 数据与运行边界

- 数据库、运行锁、密钥、日志和构建产物被 Git 忽略。数据库包含收藏、备注及 QQ OpenID，请按个人数据保存。
- 备份建议先停止机器人，再复制 SQLite 文件；运行时备份请使用 SQLite backup API，不能只复制主文件而遗漏 WAL。
- 同一数据库只允许一个联网机器人实例。后台不会无上限创建任务，消息积压到200条会暂停接收并重连；仅能恢复 QQ 平台仍保留的事件。
- 抓取只允许公开 HTTP(S) 和80/443端口，每次跳转重新验证 DNS，并连接已校验的 IP、保留 TLS 主机名校验。
- 最多3次跳转、1 MiB 页面、16000字符正文，网络连接/读取有超时；操作系统 DNS 解析的耗时仍由系统解析器决定。
- 不使用系统 HTTP 代理自动转发网页或 API 请求。如果代理提供 fake-IP DNS、目标被识别为内网/保留地址，会拒绝抓取；可保存网址，调整相应 DNS 规则后重试。
- 本机实测 `example.com` 被解析为 `198.18.0.11`，因此默认网页整理会被拒绝，原链接归档不受影响。程序不自动修改你的代理/DNS设置。
- 网页 TLS 使用与 HTTPX 一致的可信 CA 配置，保持证书与主机名校验；管理员可用标准 `SSL_CERT_FILE` / `SSL_CERT_DIR` 指定可信 CA。
- 不保证离线期间接收全部 QQ 消息，长期稳定性需要实际账户与持续运行验证。

## 验证

```powershell
python -m pytest -q
```

测试使用临时数据库和模拟 QQ/Cockpit 接口，不向真实 QQ 用户发送消息。验证记录及官方协议资料见 [docs/verification.md](docs/verification.md)。

### 从源码生成 Windows 桌面包

在工程根目录使用装有项目依赖与 PyInstaller 的 Python 运行（本机已安装）：

```powershell
$buildCache = 'D:\Cache\QQLinkArchiveBotDesktop-20261104'
New-Item -ItemType Directory -Force -Path $buildCache | Out-Null
& D:\CodexTools\python\Scripts\python.exe -m PyInstaller --noconfirm --windowed --onedir --name QQLinkArchiveBot --paths src --distpath dist --workpath "$buildCache\build" --specpath $buildCache launch_desktop.pyw
```

构建产物在 `dist\QQLinkArchiveBot\`，分发时需保留整个目录；EXE 不能单独移出 `_internal` 依赖目录。更新源码后需要重新构建桌面包，双击入口才会运行新版。
