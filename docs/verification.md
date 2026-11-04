# 实施与验证记录

日期：2026-11-04。

## 范围与决定

- 用户确认独立工程，并指定放在 AI 文件夹；最终目录 `D:\Desktop\AI\qq-link-archive-bot`。
- 归档保存到独立 SQLite；本次不改旧项目代码，也不写旧项目数据库。
- 原消息立即保存并回复，网页/AI在独立异步任务中逐条整理；通过 QQ 查询查看结果。
- 当前官方新旧发送文档的被动回复上限、时间描述有差异，首版最多一条业务回复，并保守使用原消息4分钟内的窗口。
- 用户随后确认创建独立私有 GitHub 仓库：`https://github.com/Deng919/qq-link-archive-bot`，已通过创建接口确认 `private=true`；工作分支 `codex/initial-qq-archive`。

## 分阶段测试

1. 归档核心：6项测试，先观察缺失实现失败，完成后6项通过。
2. 网页与 AI：17项新增测试先失败，完成后全套23项通过。
3. QQ API/事件/恢复：10项新增测试先失败，完成后全套33项通过。
4. CLI/配置/单实例锁：5项新增测试先失败，完成后全套38项通过。
5. Windows PowerShell 5.1 实际启动测试先复现编码解析失败，启动脚本改用 ASCII 提示后39项通过；中文业务提示仍由 Python 输出。
6. 实际本地 WebSocket、固定IP/TLS主机名、积压恢复点测试后42项通过。
7. 独立代码审查发现4项 Important，7个回归用例先全部失败，修复后49项全通过：fragment不再误合并；不截断合法URL末尾字符；慢速响应头受绝对deadline约束；缺失Hello触发关闭重连。

最终测试命令：`D:\CodexTools\python\Scripts\python.exe -m pytest -q --basetemp=D:\Cache\QQLinkArchiveBotTests-20261104`，结果49 passed。独立审查无 Critical/Minor，4项 Important 全部用先失败后通过的回归验证修复。

本机测试解释器：`D:\CodexTools\python\Scripts\python.exe`，版本3.13.9。
从第二次测试起临时数据库统一放在 `D:\Cache\QQLinkArchiveBotTests-20261104`。

## 安装包与真实网络验证

- 最终 wheel：`D:\Cache\QQLinkArchiveBotBuild-20261104\final\qq_link_archive_bot-0.1.0-py3-none-any.whl`；安装到 `D:\Cache\QQLinkArchiveBotBuild-20261104\final-installed` 后验证从包路径导入，并完成中文备注添加与搜索，未依赖旧聊天项目。
- 原始系统 DNS 将 `example.com` 解析为 `198.18.0.11`，默认抓取因保留地址规则拒绝；原链接仍成功落库，状态为整理失败。这是当前机器的实际环境限制。
- 诊断时显式查询公共 DNS 得到公开 IP，再使用产品的 `_request` 固定连接该 IP，保留原主机名的 TLS 校验。此诊断未修改系统或产品的 DNS 设置。
- 首次真实 TLS 连接发现便携 Python 的默认 CA 配置无法验证目标证书；使用 HTTPX 同款可信 CA 配置后，无须临时覆盖 CA 环境变量，验证得到 HTTP 200、标题 `Example Domain`。
- 产品默认仍使用系统 DNS，不会自动切换到公共 DNS，不放开私网或保留地址。用户需在自己的代理/DNS规则中让拟抓取的公开域名解析为真实公网地址，之后可重试整理。
- 没有用关闭 TLS 校验的方式通过测试。

## 审查取舍

本次保持系统DNS与严格地址校验，不默认引入第三方公共解析服务。代价是当前 fake-IP 环境中，网页标题/摘要整理会被拒绝；链接保存、去重、查询、导出不受影响。需要额外解析服务时应作为明确配置能力另行添加。

## 官方资料

- [QQ 接入及事件方式](https://bot.qq.com/)
- [鉴权与当前 API 地址](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/api-use.html)
- [事件与 WebSocket 恢复](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/event-emit.html)
- [现行单聊发送 API](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)

当前单聊发送页的概述写60分钟，但 `msg_id` 字段写5分钟；本工程4分钟内回复，不依赖较宽松值。此处是兼容选择，不代表已经确认真实平台一定采用其中一种值。

## 尚需用户账户实测

QQ 鉴权、消息权限、真实 C2C 事件、分享卡片是否暴露网址、实际发送及持续运行稳定性。
Cockpit 的实际地址、模型与本地接口联调。没有用户配置时，仅使用模拟接口验证请求及格式校验，不宣称已连通真实 Cockpit。

## 桌面版（2026-11-04）

用户批准原生桌面窗口，已实现连接配置、运行与绑定、归档库三页。入口 `D:\Desktop\AI\qq-link-archive-bot\start-desktop.vbs`，共享配置路径为工程 `data\desktop-settings.json`。

- 配置测试：非密钥字段恢复；AppSecret/AI key 不以明文持久化；实际 Windows DPAPI 加解密往返；取消记住后移除密钥；损坏配置安全提示。
- 后台测试：启动、停止、立即停止、再次启动、防重复 runner、失败状态；一次性绑定命令使用后清除。
- 真实 Tk 控件测试：密钥遮罩、表单保存、缺失配置阻止启动、真实 SQLite 搜索/详情/复制/完整 JSONL 导出、绑定命令复制和失效、配置与数据库路径冲突、旧搜索结果不会覆盖新关键词、关闭窗口等待自身后台工作完成。
- 新独立代码审查发现3项 Important：停止时实例锁先于线程退出释放、已授权用户绑定命令未脱敏、旧搜索覆盖。3个回归用例修复前均失败，修复后通过；复审确认3项均解决，无残留 Important。
- 最终全套：`D:\CodexTools\python\Scripts\python.exe -m pytest -q --basetemp=D:\Cache\QQLinkArchiveBotDesktop-20261104\delivery-tests`，**64 passed in 9.97s**。
- PyInstaller 6.22.3 成功生成 windowed onedir 包：`D:\Desktop\AI\qq-link-archive-bot\dist\QQLinkArchiveBot\QQLinkArchiveBot.exe`。构建临时文件位于 `D:\Cache\QQLinkArchiveBotDesktop-20261104`。打包后 `--help` 退出码0；实际通过 `cscript.exe //nologo start-desktop.vbs` 启动，核对 EXE 路径及 `--config` 参数。
- 视觉验收未完成：computer-use 的窗口列表把独立 Python 及独立 EXE 的窗口均标记为 `OpenAI.Codex_2p2nqsd0c76g0!App`。按本机 AGENTS 规则，没有针对这些窗口截图或点击，也没有修改/重启 Codex。进程启动和真实 Tk 控件测试通过，不能据此声称已完成截图检查、真实桌面点击验收或缩放验收。

本次没有真实 QQ 凭据，未验证 QQ 实际收发；没有配置真实 Cockpit 接口。既有 fake-IP 网页抓取限制保持不变。密钥、数据库、测试缓存及二进制包不提交 Git。
