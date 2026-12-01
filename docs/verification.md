# QQ 通信中转验证记录

日期：2026-11-05。工程：`D:\Desktop\AI\qq-link-archive-bot`。Python：`D:\CodexTools\python\Scripts\python.exe`。用户已批准纯中转修订方案。

## 本轮复查：0.2.1

用户要求再次检查后的结果：**47 passed in 16.84s**，独立代码复核无遗留Critical/Important。本轮先复跑41项基线全部通过，再通过额外的并发实验发现并修复以下问题：

| 问题 | 修正及验证 |
|---|---|
| 保留期清理与游标读取交错，可能静默跨过缺口 | 水位与事件列表使用同一SQLite读快照；真实双线程回归用例通过 |
| pending附件过期后仍下载，产生配额外残留文件 | 条件事务领取pending→downloading，领取失败不访问网络；过期选择回归通过 |
| Windows正在HTTP下载的文件无法删除，异常使整个中转停止 | 按文件延后重试；物理文件删除前保留配额；真实Windows句柄锁和本机HTTP慢读复测通过 |
| 手工API密钥包含中文、换行或超长字符，保存后无法用于HTTP鉴权 | 限制24至256个可见ASCII字符；3个输入回归用例通过 |

全量测试命令：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --basetemp=D:\Cache\QQMessageRelay-20261105\recheck-fixes-all
```

真实HTTP慢读实验：`recheck-review/http_open_handle_probe.py`返回HTTP200；文件占用期间记录`Cache cleanup deferred (PermissionError)`，清理调用正常返回。关闭占用句柄后再次清理会删除文件并释放配额，已由回归测试验证。

0.2.1构建脚本退出0，产物为`D:\Desktop\AI\qq-link-archive-bot\dist\0.2.1\QQMessageRelay\QQMessageRelay.exe`，`--help`退出0。SHA256：`2DE7D1C8A72406D1C211513FF4A621F9875E579BCCBC84E3AC075123BAAEEC47`。Analysis清单仅含新中转包，没有旧归档包。`start-desktop.vbs`已指向0.2.1；版本目录保留正在运行的上一版程序，不原地覆盖它。

本轮日志及假数据均在`D:\Cache\QQMessageRelay-20261105`，包括`recheck-build.log`、`recheck-review/`。没有读取真实凭据或聊天数据，没有向真实QQ发送测试消息，也没有操作工具误归属Codex的窗口。真实QQ联调及视觉验收仍见本文末尾待验收清单。

## 首轮验证

首轮命令：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --basetemp=D:\Cache\QQMessageRelay-20261105\final-pytest
```

结果：**41 passed in 15.93s**。`git diff --check` 通过。旧归档实现删除前曾运行原有与新增全套测试，94项通过；切换后删除归档专用用例，迁移保留TLS、心跳、网关超时等协议用例。

| 范围 | 实际验证 |
|---|---|
| 原始事件 | 正文空白/标点/链接、空正文附件、卡片、引用、未知字段保真；重复事件去重 |
| 持久化 | 事件/网关checkpoint原子提交；容量失败回滚附件预留；跨重启读取；清空全部事件后的游标缺口 |
| 本机API | 真实127.0.0.1 HTTP鉴权、Origin拒绝、长轮询唤醒、独立游标、不生成业务回复 |
| 发送 | 回执、稳定msg_seq、幂等重复/冲突、过期拒绝、主动目标限制、网络unknown、重试历史保留不确定性 |
| 文件 | HTTP实际字节上传/下载，分片prepare/PUT/part_finish/merge，大小/总额预留、失败状态、路径隔离 |
| 下载安全 | 实际本机测试服务器流式字节、大小失败、重定向到私网被拒绝、慢响应头IO截止时间、TLS目标IP与域名校验 |
| 恢复边界 | 上传/下载崩溃的受管文件对账、终态清理、队列引用文件保护、撤销目标后积压请求失败、AppID目录隔离 |
| 配置/桌面 | Windows DPAPI往返、取消记住后清除、旧QQ配置迁移、旧CLI配置缺API密钥时拒绝、真实Tk控件保存/掩码/绑定命令复制 |
| 生命周期 | 真实API启动、端口占用、立即停止/重启、在途同步任务退出前保持实例锁 |
| 外部模块 | 独立Python进程仅经HTTP接收WebSocket投递事件，回传原样文本与文件；重启读取自身游标不重复处理 |

测试仅使用虚构消息、临时数据库和模拟QQ API；没有向真实QQ用户发送测试消息。

## 审查修正

独立代码审查没有遗留Critical/Important项。收到的具体问题经本地复现与回归测试后修正：

1. 首次发送超时、后续明确报错时，保留之前的送达不确定性，最终为unknown。
2. 允许目标撤销后，在QQ上传或发送前阻止旧队列请求。
3. 启动时只对账受管UUID文件，清除中断上传、过期提交后未删除等遗留.part/.bin，避免绕过配额；非受管文件不动。
4. 不同AppID共用旧传输库时拒绝启动，提示选择独立目录。
5. 旧版仅加密AppSecret时，CLI要求显式提供API密钥或先在桌面记住新版密钥。

桌面测试中反复创建Tk根解释器出现`tcl_findLibrary`错误，测试夹具改为单个根解释器及独立Toplevel窗口后全套通过。

## 打包与入口

- 构建脚本：`build-desktop.ps1`，退出0。
- 产物：`D:\Desktop\AI\qq-link-archive-bot\dist\QQMessageRelay\QQMessageRelay.exe`。
- EXE SHA256：`1CB37370916EC49FFC3F7C5442C0AA6FFE6B603C3A421D26A43A0CE1B82BB417`。
- 打包EXE执行`--help`退出0；Analysis清单包含qq_relay.desktop/api，不包含qq_link_archive。
- `start-desktop.vbs`优先新版EXE，显式使用工程data/desktop-settings.json；源码回退入口为qq_relay，不选择旧归档EXE。
- 最终EXE实际启动后，工具列出了“QQ 通信中转”窗口；工具把该窗口App标识归到Codex，因此按本机规则停止截图与点击，没有完成布局、缩放的视觉验收。

构建/测试缓存及日志：`D:\Cache\QQMessageRelay-20261105`。分发产物在工程dist中，测试数据库与构建物不进入Git。已有`data/archive.sqlite`保留，没有做迁移或删除。

## 待实际环境联调

- 用户真实QQ账号的token/gateway/WebSocket连接、允许目标、主动发送权限、文本/文件实际送达、平台格式限制与回复有效期。
- 真正平台附件URL下载：本机fake-IP/保留地址会按安全规则拒绝，raw仍交付，文件状态显示失败；没有修改系统DNS或代理。
- 最终窗口的人工视觉检查和显示缩放检查。

QQ平台离线消息可恢复范围由平台决定；本机游标恢复已验证，无法补齐平台未交付的事件。当前实现仍沿用已批准的官方QQ机器人C2C单聊范围。

## 2026-11-06：独立 Cockpit 聊天模块与中转0.2.2

完整测试命令：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short --basetemp=D:\Cache\QQChatModule-20261105\final-pytest
```

结果：**72 passed in 43.88s**。原47项中转测试回归通过；新增聊天状态、真实本机HTTP集成、Tk控件/独立入口/生命周期与中转来源标识测试。日志在 `D:\Cache\QQChatModule-20261105\final-tests.log`。

验证了首次启用不补答历史、用户与账户历史隔离、10轮与字符上限、回答先保存后发送、发送回执丢失同键重试、重启查询已提交发送而不重新生成、unknown不进成功历史、401暂停且日志无凭据/原文、附件/超长/过期消息继续推进、读取位置410缺口处理、AI生成中取消后保留进度、独立实例锁及立即启停。

独立审查先后复现并修复两项问题：目标取消授权的403被误当成全局配置错误；同地址更换中转库后，旧本地编号可能指向另一用户。后者通过持久随机stream_id绑定、状态检查及发送前校验修复，来源校验先于幂等查找和目标解析。审查复验原跨用户场景及4项针对性测试通过，无遗留Critical/Important。

两份构建脚本均退出0，打包EXE执行 `--help` 均退出0：

| 产物 | SHA256 |
|---|---|
| `D:\Desktop\AI\qq-link-archive-bot\dist\0.2.2\QQMessageRelay\QQMessageRelay.exe` | `7B1DF8558F24341D5A43DB96C1CCD8B260FF1B1C9C15C2E99C06CE2DCFBE98DD` |
| `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.1.0\QQCockpitChat\QQCockpitChat.exe` | `7175767021FE21F73E3867DB73D03FCAFA8760346C63C3CFA0DCB678AA396B54` |

中转启动脚本指向0.2.2，聊天模块使用独立启动脚本与配置目录 `data/chat/`。构建与验证缓存位于 `D:\Cache\QQChatModule-20261105`；配置、凭据、数据库和构建产物均不提交。

这一轮只使用假消息和模拟QQ/AI服务。此前真实QQ在线、绑定及一条文字入站已现场确认；**新版聊天模块的真实Cockpit生成与QQ回答送达仍待用户填写配置、启动后发送新消息验收**。Tk控件行为已自动验证，最终窗口外观和缩放仍待人工检查。现有运行中的0.2.1进程没有被关闭或重启；用户使用聊天模块前需关闭旧中转窗口，再通过 `start-desktop.vbs` 启动0.2.2。

## 2026-11-06：默认中转，显式 `/chat` 闲聊（聊天0.2.0）

用户确认主要用途为信息收发，偶尔闲聊。聊天模块调整为只有正文开头的精确 `/chat` 命令才调用AI；其他文字、链接、附件原样保留在中转API供外部业务模块读取，不产生AI请求或自动QQ回复。没有新增分类/归档接收方。

验证命令：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short --basetemp=D:\Cache\QQChatCommand-20261106\full
```

结果：**88 passed in 57.15s**。其中36项聊天针对性测试独立复跑也通过。新增测试先观察到16项预期失败，再验证命令边界、原文保留、空命令不调用AI、命令正文及历史去前缀、普通信息不进入上下文、旧通用历史隔离，以及旧pending回答不重新提交/已提交只查询。

独立代码审查未发现可复现Critical/Important。原中转、文件、来源绑定、幂等发送与停止恢复测试均回归通过。测试只使用模拟QQ/AI和虚构消息。

聊天构建脚本退出0，`D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.2.0\QQCockpitChat\QQCockpitChat.exe` 的 `--help` 退出0。SHA256：`5EF32BB39754318E6654CC06F8B60E06C6BB9F892EFCBD4A10BCDFD884BC79C7`。双击入口已指向聊天0.2.0；旧构建保留。

本机配置 `data/chat/settings.json` 已应用现有六喰日常聊天角色卡，保留原密钥的Windows用户加密存储；角色卡只在显式闲聊请求中使用。通过已核实的Python路径、命令行和进程身份，仅向本次配置的旧聊天窗口发送正常关闭请求，保留QQ中转进程，再打开聊天0.2.0源码窗口并自动启动。

实际运行状态：聊天0.2.0运行中、等待 `/chat`，QQ在线，中转API鉴权通过、发送积压0。没有向真实QQ主动发送测试消息；用户下一条 `/chat 你好` 可完成命令闲聊的实际送达验收。未做最终窗口截图及缩放的人工视觉验收。

测试日志、一次性启动脚本与无敏感字段的运行状态在 `D:\Cache\QQChatCommand-20261106`；构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.2.0`。本地配置、用户数据库、密钥、缓存和构建物均排除提交。

## 2026-11-06：连续闲聊开关（聊天0.3.0）

用户要求降低逐条输入 `/chat` 的负担。本轮改为单独发“聊聊天”开启，之后普通文字可直接闲聊；单独发“回到中转”结束。开关按用户持久保存，文件、HTTP/HTTPS/www链接及其他 `/` 业务命令始终不交给AI，原 `/chat 内容` 保持单次兼容。

完整测试：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short --basetemp=D:\Cache\QQChatSwitch-20261106\final
```

结果：**106 passed in 70.49s**。新开关用例先观察到15项预期失败，再验证连续回复、用户隔离、重启持久化、控制确认不调用AI且不进历史、业务内容旁路与过期控制。审查发现开启确认failed/unknown也可能打开模式，补充3项失败用例后修复为仅sent开启；退出始终关闭。独立复验18项开关测试全部通过，未发现遗留重要问题。

聊天0.3.0构建退出0，`--help`退出0。产物：`D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.3.0\QQCockpitChat\QQCockpitChat.exe`；SHA256：`4715F01E76268B36648F9D7E91755E97F7999D5EB228E22F02E041D754D3B31D`。启动脚本已指向新版本，旧构建保留。

本机沿用原加密密钥与六喰角色卡。只向核实Python路径与本次启动脚本的旧聊天窗口发正常关闭请求。应用时发现中转服务不在运行，随后恢复中转并重新打开聊天0.3.0。最终实测运行状态：聊天开关就绪、进程运行中、QQ在线，中转API鉴权通过。

测试使用模拟QQ/AI与假消息，没有向真实QQ发测试消息。实际切换确认及连续聊天送达需用户发送“聊聊天”后验证。未进行窗口截图或显示缩放的人工视觉检查。

日志、模拟数据和本次启动脚本位于 `D:\Cache\QQChatSwitch-20261106`；构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.3.0`。源码、测试与必要文档之外的密钥、配置、用户数据库、缓存、EXE均不提交。

## 2026-11-06：自然称呼与空闲超时（聊天0.4.0）

用户确认自然称呼与上下文方案，继续保持无窗口后台运行。本地规则识别“六儿，在吗”“六喰，陪我聊会儿”等直接称呼，成功回复后可连续说话；自然道别、明确业务任务、文件/链接/业务命令或空闲600秒结束会话。不开启全量AI意图分类。

最终测试：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short --basetemp=D:\Cache\QQNaturalChat-20261106\final
```

**145 passed in 86.80s**。覆盖自然招呼与变体、引用/介绍不唤醒、道别、明确任务优先及任务后续不进AI、按用户隔离、600秒超时与续期、旧布尔模式迁移、旧业务历史过滤和三类旧pending缓存安全否决。原有发送恢复、幂等、来源保护、文件、桌面与生命周期测试均回归通过。

独立审查模拟复现了任务前缀覆盖不足：裸“查询订单123”、礼貌“可以帮我归档”和无标点/第二人称请求可能触发AI。补充失败测试后修复；审查复验原链路为AI0/发送0/活跃会话0，旧缓存三例与新增人称三例通过，无遗留已报重要问题。测试使用假消息与模拟QQ/AI服务，不向真实QQ发送测试消息。

构建脚本退出0，EXE `--help`退出0。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.4.0\QQCockpitChat\QQCockpitChat.exe`；SHA256：`47F9CFC6EC4D4C28C8F9347D51C331D84B9624CC41C350110B3AAC25C7B0E8A0`。

部署前只读确认聊天在途记录为0，按进程清单、解释器路径、命令行模块与配置文件路径核实身份，仅终止该空闲聊天命令行实例并以CREATE_NO_WINDOW重启0.4.0；中转与Cockpit进程未重启。配置、密钥和聊天历史保持原位。部署后中转QQ在线、API鉴权通过、Cockpit模型接口200、聊天实例锁被运行实例持有，可见服务窗口为0。

当前后台信息与日志为 `D:\Desktop\AI\qq-link-archive-bot\data\background\processes.json`、`chat.log`、`relay.log`。本轮测试日志在 `D:\Cache\QQNaturalChat-20261106`，构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.4.0`。这些本地配置/数据/日志/缓存/构建物不进入Git。

真实自然招呼及连续回答送达由用户发送新消息验收；本轮未向真实QQ主动发测试消息，也未打开管理窗口或做截图/缩放视觉验收。

## 2026-11-06：中转收件回执与直接邀请（聊天0.5.0）

修复独立“陪我聊天”邀请漏判。用户要求中转也应回复后，为新文字、链接和文件加入本地固定收件回执，不调用AI、不写闲聊历史、不续期会话。回执仅确认消息已保存在中转，供业务模块读取；分类和归档仍需接入实际业务程序。

先观察到邀请识别5项、收件回执5项预期失败后实现。独立审查另复现空白消息回执会延长活跃会话，补充空字符串/纯空白2项失败测试后，将连续闲聊限定为非空白正文；审查独立复验2项通过，无遗留已报重要问题。

最终完整回归：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short --basetemp=D:\Cache\QQChatInviteFix-20261106\final
```

结果：**161 passed in 96.09s**。覆盖明确邀请、普通文字/链接/附件回执、无AI依赖、历史与会话隔离、过期跳过、丢失发送回执复用键和正文、重启只查询已提交回执、旧版业务pending保护及原有完整回归。独立审查相关101项回归通过。测试使用假消息与模拟QQ/AI，不向真实QQ主动发送测试消息。

最终桌面构建退出0，EXE `--help`退出0。产物：`D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.5.0\QQCockpitChat\QQCockpitChat.exe`；SHA256：`2556c78efbd72838bd9c9ee7ac52288ab507dfd609e87fd1ceee60f0909d0a79`。通过已保存的加密配置向Cockpit发送固定测试提示，确认模型实际可生成文字。

部署前确认聊天在途记录为0，按解释器、模块、配置路径核实旧实例，仅重启聊天模块。新0.5.0使用CREATE_NO_WINDOW运行，实例锁持有、在途记录0、QQ在线、中转鉴权200、Cockpit模型接口200；中转和Cockpit原进程保持运行。只读窗口枚举确认聊天进程可见窗口0；同一Cockpit进程有2个可见窗口，因此“所有服务窗口为0”的初次检查未通过，未操作这些窗口，复验按实际情况记录。

此前漏判消息已超出QQ回复时限，未回退读取位置或改用主动消息补发。修复后的真实QQ回执及闲聊送达，需由用户发送新消息验收。

本轮日志、模拟数据和本机部署/验证辅助脚本位于 `D:\Cache\QQChatInviteFix-20261106`，构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.5.0`。本机配置、数据库和后台进程信息仍在工程 `data/`；以上个人数据、凭据、缓存与构建产物均排除在Git提交之外。

## 2026-11-06：AI输入输出中理解用途（聊天0.6.0）

用户确认消息用途由AI在一次正常输入输出中判断。移除固定收件回执、本地业务关键词分流、唤醒门槛和有时限的聊天开关；所有有效C2C文字和有限附件元信息进入现有Cockpit回答。原始消息仍由中转保存，不新增业务执行或单独分类请求。`/chat 正文`兼容去前缀，空命令本地帮助，纯空白跳过。

本轮修改前完整基线 **161 passed in 108.34s**。新用例在实现前观察到 **21 failed / 20 passed**，包括普通短句未进入AI、固定回执误发、附件元信息缺失及旧pending保护。实现后聊天相关61项通过；最终完整回归：

```powershell
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short -o cache_dir=D:/Cache/QQChatPurpose-20261106/pytest-cache --basetemp=D:/Cache/QQChatPurpose-20261106/final2
```

结果 **113 passed in 105.19s**。旧唤醒/业务分流/模式测试被新输入输出行为替换；中转、来源保护、发送恢复、丢失回执同键同正文重试、unknown处理及桌面/CLI等原有测试继续通过。新增验证覆盖无称呼短句、链接与任务、同用户任务补充、跨用户上下文隔离、新历史命名空间、旧历史保留、非C2C跳过、附件元信息隐私、过期及空白消息、旧pending无正文/有正文/已提交三态。

独立只读代码审查未发现Critical/Important问题；审查范围包含核心源码、差异、规格及相关测试，不读取私有实时数据，不重复执行测试。部署和实测结果由主执行者核实。

通过模拟中转配合真实Cockpit、实际角色配置验证4条合成消息的正常输入输出：测试得到自然回应，简短确认接上前文，报告要求被理解为待办，归档请求明确当前执行边界并整理可供复制的信息。每条只使用同一次AI回答；所有发送均落到模拟中转，真实QQ测试消息发送数为0。合成结果在 `D:\Cache\QQChatPurpose-20261106\cockpit-smoke.json`；未使用QQ私有消息作为测试输入。

0.6.0桌面构建退出0；以子进程捕获确认EXE `--help` 退出0且输出应用标题。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.6.0\QQCockpitChat\QQCockpitChat.exe`；SHA256：`9649D3103522CCDBCE519C07BE33FBA09695417E23ECAAA96C8198FF03E696BB`。启动器已指向新版，旧构建保留。未做窗口布局/缩放视觉验收，本轮桌面变动仅说明文字及统计文案，现有桌面入口测试通过。

部署时核实旧聊天实例的解释器、模块、配置路径且无pending，仅重启本模块并使用CREATE_NO_WINDOW。配置和历史原位保留；中转和Cockpit未重启。部署观察：聊天0.6.0进程存在、实例锁持有、pending为0、聊天可见窗口0、中转鉴权200且QQ在线、Cockpit模型接口200。后台清单仅记录核实为qq_chat的Python进程，排除控制台宿主；后台信息仍在 `data/background/processes.json`。

本轮临时测试、构建日志、合成测试状态和部署辅助文件位于 `D:\Cache\QQChatPurpose-20261106`，构建缓存位于 `D:\Cache\QQChatModule-20261105\package\0.6.0`。不提交配置、数据库、日志、缓存或EXE。真实QQ中新消息的端到端回复由用户发送新消息验收，不回退游标或补发旧消息。

## 2026-11-06：QQ纯文本提示词（聊天0.6.1）

模块系统约束加入纯文本与自然换行要求，不输出Markdown加粗/斜体标记、标题前缀、反引号或代码围栏；需要强调时使用自然语言。每次AI请求均带此约束，已保存的角色配置无需改写。发送与用途理解逻辑未改动。

本次运行 `tests/test_chat_worker.py` 中普通输入输出及用户上下文、丢失发送回执复用正文与键、重启只查既有请求3项现有测试，结果 **3 passed in 8.09s**；临时测试目录为 `D:\Cache\QQChatPlainText-20261106\tests`。真实Cockpit配合模拟中转验证一条要求强调报告截止时间的合成消息，回复正常强调要点且不含加粗标记、反引号或标题标记；真实QQ测试发送数0，结果记录在 `D:\Cache\QQChatPlainText-20261106\cockpit-smoke.json`。本次仅改提示词及版本/文档，未重跑完整113项套件。

构建成功，EXE `--help` 退出0并输出应用标题。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.6.1\QQCockpitChat\QQCockpitChat.exe`，SHA256 `727a9feb886575c89a532e3a7bef18fcafe6f1bb0566f6a98ef61153425aa6c7`。启动脚本已指向0.6.1。仅重启身份已核实且pending为0的聊天实例；部署观察实例锁持有、无pending、QQ在线、中转及Cockpit接口200、聊天可见窗口0，中转和Cockpit未重启。验证辅助文件与构建日志位于 `D:\Cache\QQChatPlainText-20261106`，构建缓存位于 `D:\Cache\QQChatModule-20261105\package\0.6.1`；均不提交Git。

## 2026-11-06：双方情感与相处记忆（聊天0.7.0）

用户确认记住双方情绪、重要经历和关系变化，采用每用户独立的持续摘要。单次Cockpit调用内部生成可见回复与候选摘要，仅回复发送QQ，sent后原子更新情感摘要与成功对话。摘要4000字符上限，跨最近10轮轮换及重启保留，不增加依赖或第二次记忆生成调用。支持精确文字“查看情感记忆”及“清除情感记忆”，后者sent后同时清除本人近期AI上下文与旧jobs候选字段，不改中转原始记录及其他用户数据。

本轮基线 **113 passed in 116.48s**。先观察到情感接口/候选存储缺失与未解析封装的失败，再实现；边界测试另复现无效Unicode候选导致退出、清除后旧候选字段残留，并逐一修复。独立只读审查复现深层JSON使worker异常退出，新增失败用例后转为固定格式错误、单条failed并继续下一条；审查独立复验相关7项通过，无剩余Critical/Important。

最终完整回归：

```powershell
$env:PYTHONUTF8='1'
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short -o cache_dir=D:/Cache/QQChatEmotion-20261106/pytest-cache --basetemp=D:/Cache/QQChatEmotion-20261106/final2
```

结果 **141 passed in 159.74s**。新增28项覆盖摘要跨历史轮换/重启、身份隔离、候选与正文共同固定、sent原子提交及重复finish、failed/unknown/skipped不更新、旧库无损迁移、只发reply、无效候选保留原摘要、畸形封装/深层JSON安全失败、查看/清除、同用户派生候选清除、丢失回执与重启恢复、带附件/过期管理指令、Unicode与日志保护。原有中转、文件、来源保护、重试及桌面/CLI测试继续通过。

真实Cockpit配模拟中转测试5条合成消息：2条AI输入分别提取比赛经历/紧张时倾听偏好，并接受奖项事实纠正；3条本地管理消息验证查看、清除及再次查看为空。初次实测暴露AI仍沿用旧记忆能力表述，补充本机持久摘要能力说明后，以全新合成状态复测通过，回复与摘要均为自然文本，不输出内部封装或Markdown标记。结果在 `D:\Cache\QQChatEmotion-20261106\cockpit-smoke.json`，真实QQ测试发送数0。不会从历史私有消息批量构建情感记录；长期细节保留率尚未评估。

0.7.0构建成功，捕获EXE `--help` 确认退出0且输出应用标题。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.7.0\QQCockpitChat\QQCockpitChat.exe`，SHA256 `e76794d8cb8d79f38d7784f9baee67c3a47508f39442982b85458b74a67a2fe1`。启动器指向新版；桌面仅补充管理入口说明，现有桌面测试通过，未做窗口/缩放视觉验收。

仅重启已核实解释器、模块和配置路径且无pending的聊天实例。新版自动迁移原聊天SQLite，保留原配置、游标、历史和发送体。部署观察：0.7.0运行、实例锁持有、pending为0、QQ在线、中转鉴权200、Cockpit模型接口200、聊天可见窗口0，中转和Cockpit进程保持原样。实际QQ新消息端到端体验由用户发送新消息验收；不回退游标或补发旧消息。

本轮临时测试、独立审查、合成状态、构建日志和部署辅助文件位于 `D:\Cache\QQChatEmotion-20261106`，构建缓存位于 `D:\Cache\QQChatModule-20261105\package\0.7.0`；配置、数据、日志、缓存和EXE不提交Git。

## 2026-11-06：自然称呼与关系表达（聊天0.7.1）

按用户反馈补充角色和情感提示词：不每句话重复称呼用户，称呼只在自然、亲昵或需要强调时使用；关系可以根据真实相处自然变亲近，记录有依据的变化，不凭空跳级、不设机械等级。

先运行新提示词测试并观察旧提示词预期失败，加入约束后结果 **1 passed**。本轮为提示词和版本说明调整，另有情感专项测试 **29 passed in 34.30s**；0.7.0的141项完整回归作为最近完整基线，未重复运行全部套件。0.7.1构建及EXE `--help`重新验证，退出0、应用标题检查通过，SHA256：`6fcaa4e7bd9beff7d1d1da3c27ff592faed32caa889e9e6556eee9608488b87f`。聊天实例无pending后重启，QQ在线、Cockpit接口200、聊天可见窗口0；中转未重启。验证材料位于 `D:\Cache\QQChatRelationship-20261106`，构建缓存位于 `D:\Cache\QQChatModule-20261105\package\0.7.1`。

## 2026-11-07：Cockpit 图片生成（聊天0.8.0）

用户确认明确自然生图表达与 `/image 描述` 两种入口；采用现有Cockpit地址/密钥、`POST /images/generations`、模型 `gpt-image-2.5`，每次1张1024×1024。不调用额外文字AI分类，图片提示词不包含私有历史或情感摘要。文字报告/计划与普通图片讨论继续文字处理，参考附件编辑暂未实现。只接受实测支持的b64_json或base64 data URL，不下载任何外部图片URL；校验图片签名、解码后20MiB及HTTP响应32MiB上限。

先观察到意图函数缺失及HTTP未调用图片接口的预期失败，再实现。独立只读审查逐步复现了重试重复生图、结果不明时恢复重复调用、上传断线阻塞文字、图片格式恢复错误、临时缓存残留和报告/计划误判；补测试后修复。最终采用生成前开始标记、候选字节/MIME/文件名共同持久化、上传成功固定file_id和完整发送体；生成和上传各只尝试1次。中断无候选不重新生图；已提交的消息仍沿用原幂等键及request_id查询。非鉴权的图片/上传故障记单条失败并继续文字，终态及启动时补清本机临时缓存。外部URL下载分支已删除，关闭DNS重绑定及下载凭据风险。

最终发布版完整回归：

```powershell
$env:PYTHONUTF8='1'
& 'D:\CodexTools\python\Scripts\python.exe' -m pytest -q --tb=short -o cache_dir=D:/Cache/QQChatImage-20261107/pytest-cache --basetemp=D:/Cache/QQChatImage-20261107/release-final
```

结果 **181 passed in 165.93s**，其中图片专项39项。覆盖明确/歧义/超长/附件意图、复杂报告/计划、b64_json/data URL与真实MIME、外部URL/坏字节拒绝、超大/畸形响应、生成及上传断线、上传500/无效回执、过期、已开始任务重启不重复调用、缓存WebP格式恢复、已有file_id/request_id恢复、丢失消息发送回执同体同键重试、缓存清理及失败后文字继续。原有中转、附件、来源保护、文字聊天、情感摘要、CLI/桌面测试通过。审查最终复核无剩余Important，意图专项独立复验17项通过。

真实Cockpit端到端合成验证：生成一张1144069字节PNG，图片经本模块解码、签名检查和缓存后，上传模拟中转1次、发送文件消息1次并确认sent；缓存清理通过、情感历史未写入。真实QQ测试发送数0。结果为 `D:\Cache\QQChatImage-20261107\cockpit-smoke.json`，合成测试图片为同目录 `cockpit-image-smoke.png`；它们不进入Git。

0.8.0最终构建成功，EXE `--help` 退出0并输出应用标题。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.8.0\QQCockpitChat\QQCockpitChat.exe`；SHA256 `d6bb0e526b48ebd816f26074b313bd232f0fe86696dd45d42bbce697512ec885`。启动器指向新版。未做管理窗口/缩放视觉验收，本次桌面只补充使用说明，现有桌面测试通过。

部署先核实旧聊天解释器、模块、配置路径且pending为0；只重启该聊天实例，中转与Cockpit保持运行。原配置、读取位置、历史及情感摘要保留；新增jobs可空媒体列支持恢复。部署观察：聊天0.8.0运行、实例锁持有、pending为0、中转鉴权200且QQ在线、Cockpit模型接口200、聊天可见窗口0，中转与Cockpit原进程保持运行。实际QQ图片送达仍需用户发送新生图消息验收，本轮未主动向真实QQ发图，不补发旧消息。

临时测试、独立审查、合成状态、构建日志和部署辅助材料在 `D:\Cache\QQChatImage-20261107`，构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.8.0`。本机候选字节仅用于恢复，在聊天数据目录的generated-images中暂存，成功上传或终态后清理。上传回执丢失可能留下中转内未引用文件，由其既有保留策略清理；本模块不自动重试上传或付费生图。配置、凭据、数据库、图片、日志、缓存和EXE均不提交Git。

## 2026-11-07：自然生图前缀漏识别修复（聊天0.8.1）

用户截图显示明确绘画请求被回复成文字画。根因为图片入口只允许空前缀或“帮我”，含第二人称、礼貌用语及“给我”的请求未进入图片链路。运行清单确认后台为0.8.0。增加上述可选前缀，保留主体限制、附件限制和单次生成策略；未改动中转API或Cockpit调用方式。

先加入6项前缀解析用例及原句的真实worker/模拟HTTP文件链路用例，观察7项预期失败（解析None、图片调用0次）；修改后图片专项 **51 passed in 29.11s**。新增非生图用例覆盖同前缀的报告/计划、能力询问、图片评价和否定请求。

完整仓库回归 **193 passed in 167.52s**，命令：`D:\CodexTools\python\Scripts\python.exe -m pytest -q --tb=short -o cache_dir=D:/Cache/QQChatImageIntent-20261107/pytest-cache --basetemp=D:/Cache/QQChatImageIntent-20261107/full`；输出保存在同缓存目录的 `full.log`。

构建脚本退出0，0.8.1 EXE `--help`退出0。产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.8.1\QQCockpitChat\QQCockpitChat.exe`，SHA256 `9cbb1402ff0602af23f2b384a70c6993a28e16de18940ad39aae7a7aa3d7284b`。启动器同步0.8.1。部署只重启已验证路径和模块、无pending的聊天实例；观察版本0.8.1、实例锁持有、pending为0、QQ在线、中转和Cockpit接口200、聊天可见窗口0，中转与Cockpit进程未变。配置、历史和情感摘要保留。

本轮未调用真实付费生图，也未向真实QQ发送测试消息；当前前缀修复通过模拟HTTP验证完整生成/上传/发送路径，真实Cockpit图片接口沿用0.8.0的历史验证，QQ真实图片送达待用户新消息验收。日志、部署辅助脚本及结果在 `D:\Cache\QQChatImageIntent-20261107`，构建缓存在 `D:\Cache\QQChatModule-20261105\package\0.8.1`。

## 2026-11-07：本机回复预算放宽为1小时（仅配置）

用户要求放宽图片生成后的上传/回复窗口。本机 `data/desktop-settings.json` 的 `reply_seconds` 从240改为3600；其余配置字段保持相同，不改源码默认、凭据、聊天记录、游标或情感摘要。官方[单聊消息接口](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)和[概述](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html)正文均写单聊被动有效期60分钟，但参数表仍写msg_id有效5分钟，存在冲突，已向用户说明。该调整放宽本地限制，未证明平台能接受超过5分钟的实际回复；完全无限等待未实现。

运行 `D:\CodexTools\python\Scripts\python.exe D:\Cache\QQReplyWindow-20261107\verify_window.py` 成功：模拟中转接受10分钟前的消息并sent，61分钟前的消息返回409/reply_expired；模拟聊天读取3600秒预算，对10分钟前的生图请求完成一次生成、一次上传、一次文件发送并sent。未调用真实Cockpit生图或向QQ发消息。此次不改源码，未重跑前次193项完整回归。

确认聊天无pending及中转无队列任务、核实解释器/模块/配置路径后，仅重启中转和聊天，Cockpit进程保持。运行状态接口实际返回 `reply_seconds=3600`、QQ在线；两实例锁持有、pending为0、模块可见窗口0。脚本与结果位于 `D:\Cache\QQReplyWindow-20261107`。原有QQ上传错误 `qq_200_None` 在窗口仍充足时发生；此次延长预算未验证或修复该上传错误。

## 2026-11-07：QQ真实上传修复与生图主动完成通知（中转0.2.3 / 聊天0.9.0）

用户再次报告发图失败，并选择、确认“生图/任务完成后主动通知”。运行接口确认3600秒预算已生效，最新图片仍为 `qq_200_None`。只输出字段结构和安全数字的真实预上传探测确认：HTTP200约1秒，分片index从1开始，旧代码只接受从0开始，因此将成功响应判作错误。编号0/1兼容及无效/混合/布尔索引用例先复现2项失败，修复后通过；分片确认使用服务端原始index。

实际PUT又被本机非公网DNS解析结果拒绝。保留公网地址/TLS保护，依据QQ官方[文件上传接口](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_files.post.html)对不超过5,000,000字节PNG/JPEG采用file_data base64直传，srv_send_msg固定false。2项直传回归先观察旧分片调用失败，再实现。真实1144069字节合成PNG经生产QQClient.upload成功取得file_info、ttl=86400，约0.87秒；真实QQ测试消息发送0条，未输出token、接收人、签名URL或file_info内容。大文件仍走安全分片，当前本机非公网DNS是已知可用性限制，不能表述为已验证可上传大文件。

新生图任务持久chat_delivery标记，完成后主动发最终图片，target固定任务sender、无reply_to；保留stream_id、原体原键重试及request_id只查询，不在未知时更换模式。旧pending保持原交付方式，图片不写入对话或情感历史。开始前仍检查原消息时效；总任务预算固定jobs.created加3600秒，不因恢复或完成生成而刷新。任务预算过期且无request_id时不再POST，有body为unknown、无body为failed；已知request_id给予5秒查询恢复。独立审查复现的预算刷新问题由2项失败测试覆盖并修复，最终复查无剩余Critical/Important。

完成通知专项11项通过（17.26秒），包含真实本地中转API配FakeQQ的主动文件发送/幂等、原接收人、越过被动窗口、旧任务恢复、授权拒绝后文字继续、unknown不切换模式、总预算及已知回执恢复。此前首轮完整212项通过属于预算修复前结果，发布版最终完整回归记录另见下文。

发布版最终完整 **215 passed in 187.41s**。命令：`D:\CodexTools\python\Scripts\python.exe -u -m pytest -q --tb=short -o cache_dir=D:/Cache/QQUploadRepair-20261107/pytest-cache --basetemp=D:/Cache/QQUploadRepair-20261107/release-final`；日志 `D:\Cache\QQUploadRepair-20261107\release-final.log`。预算修复后的聊天EXE已重新构建后再部署；中转源码在其成功真实上传验证后未再改变。

中转0.2.3与聊天0.9.0构建及两份EXE帮助均退出0。产物分别为 `D:\Desktop\AI\qq-link-archive-bot\dist\0.2.3\QQMessageRelay\QQMessageRelay.exe`（SHA256 `2ae1be7d66615e82c0fa6b9b73bb1994a1e63a00ca674fce9d405632335c19db`）及 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.9.0\QQCockpitChat\QQCockpitChat.exe`（SHA256 `88473923bb5f944c1539b06c47c59e7b9ce571f51517ce1384d596576491188c`）。启动器同步新版。仅重启已核实空闲的中转/聊天，部署观察QQ在线、接口200、pending为0、两实例锁持有、模块无窗口、原3600秒配置和凭据/历史保留，Cockpit进程未变。

材料目录 `D:\Cache\QQUploadRepair-20261107`；构建缓存为 `D:\Cache\QQMessageRelay-20261105\package\0.2.3` 与 `D:\Cache\QQChatModule-20261105\package\0.9.0`。真实主动收图效果及QQ客户端接收开关由用户新请求验收，本轮没有主动发测试消息，也不补发旧失败图片。其他业务任务执行器尚未接入。

## 2026-11-07：正常对话中的可执行生图动作（聊天0.10.0）

用户截图显示明确绘画指令已收到猫图，确认0.9.0的图片与主动发送链路实际可用；其他自然说法仍被当作文字，模型否认工具。源码复现：本地正则只识别部分开头，正常回复封装只有reply/emotional_memory，模型没有可执行的生图字段。此次保留明确入口，在原来一次正常Cockpit调用中加入可空image_prompt动作，验证非空字符串、8000字符和UTF-8后先持久化动作，再复用图片生成/上传/主动交付；候选reply和情感更新均不发送/保存。兼容旧两字段文字JSON，图片动作允许空reply，普通空reply仍失败。

新事件保存附件布尔标记，附件编辑和旧事件缺少标记时保守拒绝模型动作。状态背景仅提供同conversation最新3个终态图片的state，不包含提示词、图片、账号或文件/请求ID；用于纠正旧的无工具能力自述和回答送达情况，不表示模型看过图片。

先新增15项用例全部观察旧实现失败。修复后补一项跨被动窗口恢复用例，复现已接受动作尚未开始生图时重启被skip；原子持久chat_image_accepted后修复，仍沿用原created加3600预算，未接受旧消息仍检查原时效。最终语义专项 **16 passed in 25.44s**，覆盖完整模拟图片链路、非法类型/空白/超长/Unicode、附件、持久动作恢复和状态隔离。最终独立复核无剩余Critical/Important。

真实Cockpit文字动作验证：3项自然生图要求（含合成历史错误工具否认）均返回可执行动作，经模拟图片/中转完成；能力询问、普通图像概念解释、取消请求均无动作；对已有sent状态的追问也正常文字回应且不否认生图能力。共7项真实文字调用案例通过，真实付费生图0次、QQ测试消息0条。前6项报告在 `cockpit-actions.json`，最后1项在 `cockpit-delivery.json`。合成种子曾因未固定发送体即finish(sent)失败，修正测试夹具后单独验证通过，该失败不作为产品故障；发布版最终回归另见下文。

0.10.0最终构建及EXE帮助退出0，产物 `D:\Desktop\AI\qq-link-archive-bot\dist\chat-0.10.0\QQCockpitChat\QQCockpitChat.exe`，SHA256 `e9e03d82c942cc394cc2819441f5425deab57e6f885b7746ed0a36f7d1e5c0ff`。材料目录 `D:\Cache\QQSemanticImage-20261107`，构建缓存 `D:\Cache\QQChatModule-20261105\package\0.10.0`。新语义说法在真实QQ的收图由用户新请求验收；不补发旧失败图片或额外读取历史私有消息。

仅重启已核实解释器、模块、配置路径且无pending的聊天进程，保留配置/历史/情感摘要；中转与Cockpit原进程不变。部署观察：聊天0.10.0、QQ在线、接口鉴权200、实例锁持有、pending为0、聊天可见窗口0。部署结果在同目录 `deployment.json`。本轮最终完整回归记录如下。

发布版最终 **231 passed in 209.01s**。命令：`D:\CodexTools\python\Scripts\python.exe -u -m pytest -q --tb=short -o cache_dir=D:/Cache/QQSemanticImage-20261107/pytest-cache --basetemp=D:/Cache/QQSemanticImage-20261107/final-verified`。最终日志为 `D:\Cache\QQSemanticImage-20261107\final-verified.log`，包含原有中转、图片、主动交付、情感/文字和本次16项语义用例。


## 2026-11-21：中转0.3.0 / 聊天0.11.0，微信与QQ统一聊天

本轮采用数据库增量接收和4.2.0.53原生发送，未使用OCR/UIA/模拟点击。用户确认同一联系人后显式关联QQ和微信，以原QQ hash为记忆锚点；私人配置后逐表确认原turns/emotions保留。

### 自动验证

```powershell
D:\CodexTools\python\Scripts\python.exe -m pytest -q --basetemp D:\Cache\WeChat-Unified-Chat-20261121\final-suite
```

结果：322 passed，32 subtests passed，219.40秒。覆盖旧库迁移、两平台路由、独立允许名单、来源绑定、queued重启、unknown、共享/隔离/映射变更、文件主动路由、接收游标事务、慢读取不持写锁、原生线程归属、HTTP在原生等待期间可响应、DPAPI拒绝明文、流式响应限额等。

完整回归进行期间最后补充两处检查：POST返回非对象时仍保留uncertain；发送回读前要求原生已进入（文件还要求submitted）。这些最后修改后另外运行 `tests/test_wechat_bridge.py tests/test_relay_multichannel.py`：18 passed，2.25秒。Python compileall和两份JS的node --check通过；wheel本地无隔离构建通过，资源清单另行检查。临时材料均在上述D盘缓存目录。

独立审查复现并修复：换源后旧回复误发、钩子过早cancel、启动未就绪导致queued永久failed、接收长写事务导致sender退出、不记住微信密钥后配置无法重载。修复后的合成恢复专项通过；审查没有调用真实微信或AI。

### 真实本机验证

- 部署 `D:\Apps\QQWeChatBot-2026-11-21`；本机入口 `start-local.ps1`，参数化入口源码 `start-unified.ps1`。使用默认工具Python，原生局部依赖复制到程序目录 `deps`，不依赖实验缓存的PYTHONPATH。
- 原中转/聊天配置、数据库、模型和角色保留原位；微信私人数据迁至原仓库 `data/wechat-native`，DPAPI密钥与账号绑定保留，目录ACL限制当前用户及SYSTEM。原配置和聊天库备份在其 `before-unified`。
- 核实原中转/聊天锁空闲后启动统一服务；QQ及微信均online。通过真实Cockpit完成合成文字请求。
- 经统一中转API向授权联系人发送一条合成微信测试文字，主中转和适配器均取得sent；原生后端已回读新消息及服务器ID。未换幂等键重发，未向QQ发送本轮测试消息。最后源码同步仅重启核实路径/参数且无待处理的本任务进程，未重启微信、Cockpit或Codex。
- 用户随后发来2条新的真实微信消息，两条均完成“数据库增量读取→统一中转→同一聊天worker→Cockpit→原生微信回复”。逐条检查chat/main relay/native三层均sent，原生回读取得服务器确认，回复目标为微信原联系人，成功turns与原QQ共同记忆锚点一致，情感摘要仍存在；没有把人工构造的测试入站消息注入聊天记忆。文件发送的真实证据仍来自前阶段，本轮未新增真实生图或文件发送。

### 能力边界

微信仅支持绑定小号/联系人及精确DLL版本，原生单条文字限制4095 UTF-8字节。图片原图、文件正文分析、朋友圈尚未实现；接收链接不会自动抓取网页。旧桌面EXE未重建，不应保存新增配置；使用新启动入口。QQ Digest业务归档和MyCortex没有因本次改动自动接通。

## 2026-11-21：SnowLuma QQ 小号与现有聊天共同记忆

### 自动验证与审查

新增 `tests/test_personal_qq.py` 14项：先复现配置/平台未接入失败，再实现；实机发现历史API去掉post_type/self_id后补失败用例；补充未记住密钥的配置恢复和附件URL过滤；独立审查复现多联系人游标跳过及默认sender绕过来源绑定，两个回归用例先失败后修复。游标现在不越过本轮查询开始时间，默认sender逐平台执行来源绑定检查。

最终源码完整回归命令：

```powershell
D:\CodexTools\python\Scripts\python.exe -m pytest -q --basetemp D:\Cache\SnowLuma-Unified-QQ-20261121\release-pytest -o cache_dir=D:\Cache\SnowLuma-Unified-QQ-20261121\pytest-cache
```

结果：336 passed，32 subtests passed，212.08秒。覆盖旧QQ/微信行为、小号入站去重和过滤、账号切换、三平台共同记忆及主动文件平台、模糊发送回执和不重试、配置加密与桌面保存、历史窗口缺口、附件元信息以及审查发现的两处恢复问题。`git diff --check` 通过。

审查复核相关专项33 passed，并独立验证早读联系人期间到达的消息下一轮能读到、重启恢复与去重，以及来源不一致/未就绪/来源报错时默认sender保持queued、不发HTTP请求。两项Important已关闭，未发现新增Important。审查未读私人配置或真实消息。

### 部署和真实验证

- 更新 `D:\Apps\QQWeChatBot-2026-11-21` 源码副本；核实解释器/模块/私人配置且pending为0后，仅重启中转与聊天的wrapper/worker。微信原生桥、QQ客户端、Cockpit和Codex未重启。启动成功，部署Python源码逐文件与工作区一致。
- SnowLuma仅载入已确认的小号，OneBot正式HTTP接口核对账号。用户真实测试私聊确认联系人，加入原identity_map；加入前后turns/emotions内容摘要完全一致，原官方QQ锚点保留。只有该明确测试消息的时间被设为首次接入验收起点，正常全新部署仍从当前时间开始。
- 真实链路“小号私聊→中转规范化事件→原聊天worker/Cockpit→小号回复”完成；chat job与中转收据均sent，服务器私聊历史回读确认新回复正文与接收目标一致，成功任务归属原共同记忆锚点。持续观察只产生1条入站和1条sent回复，没有重复答复；官方QQ、小号、微信均在线。
- 私人配置/历史仍保留原数据目录。本轮缓存和升级前备份在 `D:\Cache\SnowLuma-Unified-QQ-20261121`，限制当前用户与SYSTEM；`live-verification.json`仅记录布尔结果。新增账号标识、token和正文未写入项目文档或Git。
- 本轮真实验收为文字；小号文件/图片发送已实现，主动文件来源路由有合成验证，真实小号媒体送达待用户后续请求。最近100条轮询窗口越界会暂停；不支持群聊自动回复、链接抓取、附件正文分析或QQ Digest业务归档。运行依赖见 [QQ小号接入](personal-qq.md)。

## 2026-11-21：独立微信群本地只读归档

### 实现与自动验证

新增 `wechat_native/archive.py`、独立启动脚本及13项归档测试，复用现有 ReceiveAdapter；未修改现有私聊接收、发送或自动聊天行为。首次只读内存初始化经用户授权，正式运行 FileOnlyDB 仅使用绑定账号与 DPAPI 材料。

测试先观察模块缺失失败，再实现文件读取和归档；复现上游 WAL 跳过溢出页及未提交帧的问题后，实现当前采集器自己的 WAL 校验/合并。审查发现归一化可能丢弃不可解码正文，先以真实转换器复现原始字段缺失，再保存原始 message_content 并用 base64 保留二进制。修复后复核无剩余 Important。

最终命令：

```powershell
D:\CodexTools\python\Scripts\python.exe -m pytest tests/test_wechat_archive.py tests/test_wechat_receive.py tests/test_wechat_bridge.py tests/test_relay_wechat_recovery.py -q --basetemp D:\Cache\WeChat-GroupArchive-20261121\pytest-final -o cache_dir=D:\Cache\WeChat-GroupArchive-20261121\pytest-cache
```

结果：50 passed、32 subtests passed，4.86秒。覆盖只采目标群、历史与增量、重复/重新打开、跨分片发送者、sink失败时归档/游标回滚、原始卡片与二进制字段、账号/群/目录绑定、缺密钥禁止读内存、新分片离线派生或暂停、源变化/WAL失败拒绝及WAL已提交溢出页。此次为微信专项回归，没有重跑此前336项完整套件。

### 真实本机验证与部署

- 已核对用户指定账号和唯一群；第一次历史读取1722条，与源表COUNT一致；两次读取之间增加3条，最终归档1725条。最终逐条检查所有1725条的原始message_content均与源表一致，SQLite quick_check=ok。电脑现存记录时间范围为2026-11-11至2026-11-21，不代表手机全部历史。
- 重复轮询与重新打开增量均为0；先执行once保存500条，再由另一个后台进程恢复其余记录。正文修复后，只停止核实模块/配置属于本次采集器的两个Python进程，保留旧库为私人目录的 `archive-before-raw-preservation.sqlite`，从源重建并重新启动；最终心跳为running，进程模块/配置和存活均核对通过。
- 正式读取验证时将OpenProcess和ReadProcessMemory替换为遇调用即失败，仍能读取目标群；拦截Python文件打开检查源目录写模式，源读取9次、写入0次。没有调用发送接口、注入、抓链接、AI或MyCortex。
- 部署代码 `D:\Apps\QQWeChatBot-2026-11-21\src\qq_relay\wechat_native\archive.py` 与工作区一致；配置/DPAPI材料/归档在原项目 `data/wechat-group-archive`，限制当前用户与SYSTEM；日志在 `D:\Cache\QQWeChatBot\logs`。只取得逐库密钥，主材料未取得，新分片无密钥时会暂停。
- 脱敏验证在 `D:\Cache\WeChat-GroupArchive-20261121\live-verification-final.json`；原始试验包含私人缓存且已限制权限，不进入Git。独立审查合成材料位于 `D:\Cache\wechat-archive-review-20261121`。

范围：仅独立本地归档；QQ Digest界面/摘要和MyCortex尚未接入。没有新增开机启动，也没有保证游标前迟到插入或旧消息编辑的自动回补。运行与恢复见 [归档文档](wechat-group-archive.md)。

### 同日调整采集间隔

按用户反馈将空闲轮询和快照失败重试间隔从5秒调整为60秒，积压满批仍连续读取。归档专项13 passed（0.36秒）；核对本次采集进程后更新部署并重启，心跳为running、poll_seconds=60，原归档和游标保留。本次未重跑此前50项专项回归。


## 2026-11-22：小号手动聊天开关和微信群整理

### 小号默认静默

微信与个人QQ默认关闭聊天，只有可信原始纯文本精确“开启聊天”才启用，“关闭聊天”停用；按平台/账号/场景/联系人持久隔离，不以共同记忆hash作为开关。静默消息跳过并推进游标，不调用AI/生图/发送，不补答静默历史；控制确认不写入对话或情感摘要。官方QQ行为不变。

控制状态与确认正文同一事务保存；关闭在过期检查前持久执行，过期不发确认，过期开启无效。已取得request_id的旧任务只查询终态，无request_id的静默待发不重新发送。审查复现引用/卡片误开及过期关闭失效，先加失败用例后修复，聚焦复审无新增重要问题。

最初开关/状态/命令/多平台/小号专项85 passed（24.40秒）；最后边界修复后worker和开关20 passed（35.88秒）。最终组合测试42 passed（47.17秒，0失败），覆盖开关、状态、命令与worker。命令：`D:\CodexTools\python\Scripts\python.exe -m pytest tests/test_chat_gate.py tests/test_chat_state.py tests/test_chat_commands.py tests/test_chat_worker.py -q`；JUnit及日志在 `D:\Cache\WeChat-GroupArchive-20261121\chat-gate-final.*`。测试为合成HTTP与状态恢复，没有向真实联系人发送开关或测试回复。

核实pending为0后仅更新聊天三个源码并重启准确匹配模块/配置的wrapper和worker；部署路径 `D:\Apps\QQWeChatBot-2026-11-21`，原配置、共同对话和情感摘要保持原位。再次比较三个部署文件与工作区全部一致，匹配聊天进程两层存活；微信桥、中转、群采集器、QQ/微信客户端、Cockpit和Codex未重启。

### QQ Digest接入

相邻项目正式只读导入微信群归档，保留微信平台、原生群/成员和分片来源，以负数内部键复用群列表、搜索、摘要、资料候选审核、收藏与手动MyCortex入口。自动MyCortex和附件正文解析仍关闭；私聊资料自动业务归档仍待实现。

真实导入1731条、重复新增0条，源/目标数量一致，原QQ消息与备份逐条摘要一致。原Cockpit对162条真实微信消息生成1份范围摘要和1条候选，31个引文ID全部属于该群；较大日期首次分段后遇到502未发布报告。本轮未提交真实内容到MyCortex。相邻170项回归、最终14项微信专项及独立Chromium桌面/窄屏验证通过；这些是相邻项目测试，未当作本仓库测试。

桌面入口 `D:\Desktop\QQ Digest.lnk` 已切换到 `D:\Apps\QQDigestDesktop-2026-11-22-WeChat-Release\QQDigestDesktop.exe`。真实安装包健康、群列表、范围预览及报告读取通过。完整验证、边界和脱敏缓存见相邻项目 `docs/verification-wechat-2026-11-22.md`；采集器仍60秒、Digest导入默认10分钟。


## 2026-12-01：微信昵称与来源状态

- 新增FileOnlyDB批量联系人名称读取与`archive_sender_names`本群映射；备注优先昵称，无法取得则原生标识。空闲轮询可刷新旧名，联系人读取失败时消息/映射/游标一起回滚；源成功时间在暂停/重试后保留。
- 合成测试先复现缺失映射/历史回填/状态时间，再验证。父进程最终`tests/test_wechat_archive.py`18 passed（0.73秒），固定解释器`D:\CodexTools\python\Scripts\python.exe`，JUnit在`D:\Cache\QQDigest-WeChatNames-20261201\parent-final.xml`。代理此前358项/32subtests属于本轮代理的较宽回归，不能当父进程另跑完整仓库。
- 真机用原DPAPI材料解密联系人字段，101个实际发送者均有本地名字。仅替换D盘部署的archive.py，并重启核实模块/配置的微信归档进程；其他客户端、桥、中转、聊天、Cockpit和Codex未重启。source状态running且记录last_success_at。
- 相邻Digest通过只读新映射及重复ingest回填11043条：去重11011、新增32，10976条显示名称；之前11011条的身份/正文/时间hash一致。没有输出昵称/账号/聊天正文，也没有发送微信或QQ测试消息。
- 相邻Digest新增来源健康API、持续警示和去重弹窗，QQ实际刷新成败事件、微信源心跳和最后成功时间用于诊断，旧缓存重复导入不掩盖停更；不自动提取新密钥或换读取规则。其最终测试、浏览器、构建和数据补全结果以相邻`docs/verification-source-health-2026-12-01.md`为准，不把相邻测试合计为本仓库测试。
