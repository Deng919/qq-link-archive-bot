# QQ 通信中转验证记录

日期：2026-11-05。工程：`D:\Desktop\AI\qq-link-archive-bot`。Python：`D:\CodexTools\python\Scripts\python.exe`。用户已批准纯中转修订方案。

## 已验证

最终命令：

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
