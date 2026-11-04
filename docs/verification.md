# 实施与验证记录

日期：2026-11-04。

## 范围与决定

- 用户确认独立工程，并指定放在 AI 文件夹；最终目录 `D:\Desktop\AI\qq-link-archive-bot`。
- 归档保存到独立 SQLite；本次不改旧项目代码，也不写旧项目数据库。
- 原消息立即保存并回复，网页/AI在独立异步任务中逐条整理；通过 QQ 查询查看结果。
- 当前官方新旧发送文档的被动回复上限、时间描述有差异，首版最多一条业务回复，并保守使用原消息4分钟内的窗口。
- 未指定独立 GitHub 仓库：代码只提交新工程本地工作分支，未把它推到旧项目远端。

## 分阶段测试

1. 归档核心：6项测试，先观察缺失实现失败，完成后6项通过。
2. 网页与 AI：17项新增测试先失败，完成后全套23项通过。
3. QQ API/事件/恢复：10项新增测试先失败，完成后全套33项通过。
4. CLI/配置/单实例锁：5项新增测试先失败，完成后全套38项通过。

本机测试解释器：`D:\CodexTools\python\Scripts\python.exe`，版本3.13.9。
从第二次测试起临时数据库统一放在 `D:\Cache\QQLinkArchiveBotTests-20261104`。

## 官方资料

- [QQ 接入及事件方式](https://bot.qq.com/)
- [鉴权与当前 API 地址](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/api-use.html)
- [事件与 WebSocket 恢复](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/interface-framework/event-emit.html)
- [现行单聊发送 API](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_users_user_openid_messages.post.html)

当前单聊发送页的概述写60分钟，但 `msg_id` 字段写5分钟；本工程4分钟内回复，不依赖较宽松值。此处是兼容选择，不代表已经确认真实平台一定采用其中一种值。

## 尚需用户账户实测

QQ 鉴权、消息权限、真实 C2C 事件、分享卡片是否暴露网址、实际发送及持续运行稳定性。
Cockpit 的实际地址、模型与本地接口联调。没有用户配置时，仅使用模拟接口验证请求及格式校验，不宣称已连通真实 Cockpit。
