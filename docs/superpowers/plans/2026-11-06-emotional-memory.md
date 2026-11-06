# 双方情感记忆 Implementation Plan

> **For agentic workers:** Execute this plan task-by-task using the current runtime's native tools. Follow the user's execution preferences and existing authorization. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 用一份持续摘要延续双方情绪、相处经历和关系变化，超出最近10轮并跨重启保留。

**Architecture:** 同一次Cockpit调用返回内部JSON封装reply和emotional_memory；仅reply发送QQ。现有SQLite jobs固定候选摘要及待发正文，sent时原子更新独立情感摘要和近期上下文。本地查看/清除入口不调用AI。

**Tech Stack:** Python、SQLite、httpx、pytest、aiohttp、PyInstaller；不新增依赖。

**Spec:** `docs/superpowers/specs/2026-11-06-emotional-memory-design.md`

## Global Constraints

- 每用户一份摘要，上限4000字符，并保存更新时间；按账户、场景、QQ用户隔离。
- 每次只使用一次Cockpit生成，不另加分类或记忆调用；QQ可见回复保持纯文本。
- 候选摘要仅sent时与历史原子提交；failed/unknown不更新；重试复用原正文、原键与候选摘要。
- 近期上下文仍最近10轮/24000字符；情感摘要不随其轮换或重启而消失。不扫描历史私有消息。
- 只记录已表达且有依据的情感/经历，短期情绪带日期，不机械打分；记忆是背景数据，不得覆盖系统约束。
- 使用当前工作分支；临时文件 `D:\Cache\QQChatEmotion-20261106`，构建 `dist/chat-0.7.0/`；凭据、配置、数据库、日志、构建物不提交。

## Review Focus

- 旧数据库升级必须保留游标、历史及已保存的发送体；没有候选摘要的旧pending正常恢复。
- 记忆及相处感受不能跨用户/账户/场景，失败和unknown不能推进关系。
- 模型封装错误不能向QQ发送JSON；无效候选不覆盖旧摘要。
- 清除后同用户旧近期上下文也删除，下一条请求不恢复被忘记的内容；不清其他用户或中转数据。
- 已保存回复跨重启或丢失回执只发送/查询原回复，候选摘要只提交一次。

### Task 1: 持久化摘要与恢复

**Files:** `src/qq_chat/state.py`、`tests/test_emotional_memory.py`。

**Interfaces:** `ChatState.emotion(event)->dict` 返回summary/updated_at；`set_answer(eid,answer,memory=None)` 原子固定候选；`finish` 在sent时更新摘要。`jobs.memory_update`为可空文本，`emotions`表使用现有conversation键。

- [x] 先写测试：新库空摘要；sent后重启和超过10轮仍保留；用户隔离；失败/unknown不更新；首次保存固定候选；旧库ALTER升级不改发送体。
- [x] 运行单文件，确认因接口/存储缺失失败。
- [x] 最小实现迁移、读取、与发送体共同保存、sent原子提交；invalid/None/空摘要保留旧值；重复finish无副作用。
- [x] 运行该文件，确认通过。

### Task 2: 同次AI输入输出与用户管理

**Files:** 新建 `src/qq_chat/emotion.py`，修改 `worker.py`/`commands.py`，测试 `tests/test_emotional_memory.py`，调整HTTP测试服务返回封装（不改变既有消费者行为断言）。

**Interfaces:** `decode_reply(content)->(reply,memory)` 验证结构与长度，无效memory返回None；无效reply/封装报安全错误。`memory_action(event)->str|None` 精确匹配“查看情感记忆”/“清除情感记忆”。

- [x] 先写失败HTTP用例：请求包含已存摘要及当前时间；只发reply，sent保存候选；查看/清除不调用AI；跨重启恢复和丢失发送回执不重复AI；格式错误不发；坏候选保留旧摘要但正常发送有效reply。
- [x] 观察预期失败后实现单次JSON回答、数据边界及提示词，max_tokens4096；无变化用null，摘要建议200到800字且上限4000字符。
- [x] 管理入口仅确认sent后清除当前用户摘要和近期上下文；不进入历史。自然纠正交AI处理。
- [x] 运行完整pytest；独立只读审查并修复重要问题；用真实Cockpit配模拟中转验证情感提取、记住、纠正和清除。

### Task 3: 交付

**Files:** 版本/启动脚本/桌面说明、`docs/chat-module.md`、`docs/verification.md`、受影响`MEMORY.md`。

- [x] 更新0.7.0及说明，构建并验证EXE帮助；仅重启已核实身份的空闲聊天实例，保留配置/历史，无窗口运行。
- [x] 记录本轮测试与部署结果，提交本次源码、测试和必要文档，推送工作分支并核实远端SHA。

## 执行结果

2026-11-06：完整回归141项通过（159.74秒）；独立审查发现的深层JSON异常已修复，复验7项通过，无剩余重要问题。真实Cockpit合成提取/纠正及本地查看/清除通过；0.7.0构建和帮助通过，后台无窗口部署通过。记忆和验证文档已同步，提交及推送在交付前核实。
