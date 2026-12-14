# OpenLynx

[![PyPI](https://img.shields.io/pypi/v/openlynx?color=2ea44f&label=pypi)](https://pypi.org/project/openlynx/)
[![Downloads](https://img.shields.io/pepy/dt/openlynx?color=2ea44f&label=downloads)](https://pepy.tech/project/openlynx)
[![License: MIT](https://img.shields.io/badge/license-MIT-2ea44f)](https://github.com/by123/OpenLynx/blob/main/LICENSE)

[English README](https://github.com/by123/OpenLynx/blob/main/README.md)

OpenLynx 让 [Claude Code](https://claude.com/claude-code)、Codex 和 Antigravity
共享长期记忆。安装对应的 hook 后，助手会保存对话，并在后续提问时收到相关片段。
使用[本地检索](#本地检索)时，由当前助手判断哪些片段有用，无需另调模型。

```text
你       : 明天天气好的话，我可以有哪些活动，比如遛狗
Claude   : 结合你有蛋蛋（金色边牧）这个大运动量的伙伴，可以安排长距离散步、
           玩飞盘、城市绿道骑行带它跟跑…… 🐶
            （你没提"蛋蛋"，也没说自己养狗——记忆从过往聊天里自动召回）
```

## 工作原理

以 Claude Code 的 [hooks](https://docs.claude.com/en/docs/claude-code/hooks) 为例。

| Hook | 作用 |
| --- | --- |
| `UserPromptSubmit` | 通过本地关键词检索选出相关记忆，注入当前会话。 |
| `Stop` | 保存本轮对话。开启摘要时，后台任务会尝试生成本轮笔记。 |
| `SessionEnd` | 开启摘要时，后台任务会尝试生成或更新会话笔记。 |

在此之上，**[工作日志](#工作日志)**（`lynx-memory worklog`）把全部记录汇总成「每个项目 ×
每一天到底做成了什么」，并为每个项目维护一张持续更新的项目卡——由定时任务每晚自动构建。

存储方式：

- **SQLite** — 原始对话、每轮摘要、会话级摘要的真实数据源。
- **Claude**（无头 Claude Code `claude -p`，用 `SUMMARY_BACKEND=claude` 显式开启——走你自己的 Claude 登录，无需 API key），或 **OpenAI**（`gpt-4o-mini`）、**DeepSeek**（`deepseek-chat`）、**Qwen**（`qwen-turbo`）— 负责各级摘要，任选其一即可。
- **Turso / libSQL**（可选，默认关闭）— 开启[云端同步](#云端同步)后，对话和摘要会同步到你自己的远程数据库，实现跨电脑召回。

## 安装或升级

使用 Python 3.10 或更高版本。安装包名为 `openlynx`，命令名为 `lynx-memory`。

```bash
python -m pip install --upgrade openlynx
lynx-memory --version
```

按使用的助手选择初始化命令。只使用 Codex 和 Antigravity 时，分别运行这两行即可。

| 助手 | 安装或更新 hook |
| --- | --- |
| Codex | `lynx-memory init --target codex` |
| Antigravity / AGY | `lynx-memory init --target agy` |
| Claude Code（默认） | `lynx-memory init` |
| 全部三个助手 | `lynx-memory init --target all` |

**从 0.8.x 升级到 0.9.0** 时，沿用现有数据库和同步副本，无需重新导入对话或生成摘要。
更新 hook 后重启对应助手，在 Codex 的 `/hooks` 中核对变更的命令。
如果本地网页正在运行，在原终端按 `Ctrl+C` 停止服务，再运行 `lynx-memory web`。

### 验证安装

以 Claude Code 为例，首次运行 `lynx-memory init` 会完成以下步骤。

1. 创建共享的 OpenLynx 主目录 `~/.openlynx/`。
2. 写入默认配置 `MIN_SCORE=0.7`、`SUMMARY_ENABLED=1`、`SUMMARY_BACKEND=auto`；设置 `OPENAI_API_KEY`、`DEEPSEEK_API_KEY` 或 `QWEN_API_KEY` 以启用每轮摘要（也可之后在 Web UI ⚙ 设置面板里配置）。
3. 备份现有的 `~/.claude/settings.json`，注入三个 hook。
4. 把共享 commands 和 OpenLynx skill 链接到支持的宿主目录。
5. 打印验证步骤。

如果旧版 `~/.claude/lynx-memory/` 存在且 `~/.openlynx/` 不存在，`init` 会先迁移到
`~/.openlynx/` 再安装 hooks。如果两个目录都存在，OpenLynx 会使用 `~/.openlynx/`，
并保留旧目录不做自动合并。

共享主目录不属于任何单一宿主：

```text
~/.openlynx/
  .env
  db/
  commands/
  skills/
```

Claude Code 和 Codex 仍保留各自的 hook 配置文件，但 OpenLynx 可复用文件会从这个
共享主目录链接到 `~/.claude/commands/`、`~/.claude/skills/`、`~/.codex/commands/`、
`~/.codex/skills/` 等宿主目录。

然后开一个新的 Claude Code 会话，聊几轮后跑：

```bash
lynx-memory status
```

新对话保存后，`turns` 计数应增加。

## 本地检索

记忆检索在本机完成，无需 API 密钥或下载模型。可选的摘要和目标判定可能产生服务费用。如需同时关闭 hook 的摘要和目标判定，请在 `~/.openlynx/.env` 设置以下两项。

```dotenv
SUMMARY_ENABLED=0
GOAL_GATING_ENABLED=0
```

`lynx-memory recall "数据库 端口" --limit 5` 只读查询本机记录。默认按当前目录选择项目库或全局库，加 `--scope merged` 可同时查询当前项目库和全局库。支持中文相邻双字、英文关键词和代码标识符。短句“继续”“上次呢”只取同一工作目录最近两轮。词义相近但用词不同的记录可能漏掉，可换关键词再查。

本地检索按词项覆盖率和稀有程度排序，由当前会话判断相关性。候选片段会占用当前会话上下文。本地 hook 召回和 `lynx-memory recall` 不会写入检索历史或触发远程拉取，启用同步的库读取本地副本。原有对话保存与 Turso 同步设置仍然有效。单独配置的定时任务不受这些 hook 设置控制。

## Codex CLI（跨宿主记忆）

```bash
lynx-memory init --target codex
```

使用支持 [SessionEnd 的 Codex 版本](https://developers.openai.com/codex/hooks)。重启后在 `/hooks` 检查并信任新增或变更的命令。安装保留显式关闭的 `features.hooks` 设置。

- `UserPromptSubmit` 通过 `additionalContext` 提供候选记录。
- `Stop` 按 `turn_id` 保存最终回答。下一轮提交时可补写迟到的内容。
- `SessionEnd` 只提交当前会话的后台任务。升级时，若删除旧 `SessionStart` 会挪动其他 hook 的位置，该注册会保留并直接退出。

## Antigravity / AGY（跨宿主记忆）

同一份记忆库也支持接入 Google Antigravity（`agy` CLI、Antigravity 2.0 桌面端与 IDE）：

```bash
lynx-memory init --target agy     # 或 --target all 同时安装 Claude Code、Codex 和 AGY
```

会在 `~/.gemini/config/hooks.json` 写入独立的 `"openlynx"` 命名 hook（保留已有其它 hook），
并把 OpenLynx skill 链接到 `~/.gemini/config/skills/openlynx`：

- `PreInvocation`（仅在每轮首次调用 `invocationNum == 0` 且为主会话时触发）→ 通过 `injectSteps`（`systemMessage`）注入 `<project-brief>` 与 `<memory>`。
- `Stop` → 从宿主提供的 transcript 读取已完成对话，跳过取消、出错及仍有后台任务的轮次。
- `SessionStart` → 开启摘要后，仅考虑同一工作目录、至少两轮且空闲超过 30 分钟的 AGY 会话。

**请重启正在运行的 `agy` / Antigravity 会话使 hook 生效。**
Claude Code、Codex 与 AGY 共享同一份 `~/.openlynx/`（及项目级 `.lynx-memory/`）记忆库，三端可互相召回。

## 命令

| 命令                       | 作用                                                                            |
| -------------------------- | ------------------------------------------------------------------------------- |
| `lynx-memory init`         | 安装 hooks、slash 命令与 skill 链接（`--goal "…"` 设置全局目标）。               |
| `lynx-memory init-project` | 在当前目录创建 `.lynx-memory/` 标记，启用项目级存储（`--goal "…"` 设置项目目标）。 |
| `lynx-memory recall "数据库端口" --limit 5` | 只读检索本地记忆。加上 `--scope merged` 可同时查询当前项目和全局库。 |
| `lynx-memory web` | 启动[本地记忆库](#web-ui)，可用 `--no-open` 跳过自动打开浏览器。 |
| `lynx-memory status`       | 查看数据目录、hook 注册情况、数据库统计、当前目标。                             |
| `lynx-memory goal`         | 查看 / 设置 / 清除按 scope 划分的目标（`goal show \| set "…" \| clear`，可选 `--scope`）。 |
| `lynx-memory worklog`      | 工作日志：`backfill`（全部历史）、`run`（最近 14 天，定时任务用它）、`status`、`show [--day D \| --project P]`、`export`。详见 [工作日志](#工作日志)。 |
| `lynx-memory resummarize`  | 用当前后端重写所有历史的逐轮笔记和会话笔记（例如把旧模型写的历史全部换成 Claude 写）：`--jobs N` 并发，可断点续跑（已重写的自动跳过），`--what turns,sessions`，`--dry-run`。 |
| `lynx-memory restore-pruned` | 撤销裁剪：恢复被判为无价值而删除的 turn（`--store`、`--since`、`--dry-run`）。 |
| `lynx-memory schedule`     | 自动运行工作日志：`install [--at HH:MM …]`（默认 20:30 + 08:30）、`uninstall`、`status`、`run-now`——macOS 用 launchd，Linux 用 cron。 |
| `lynx-memory daily`        | 汇总项目当天的对话生成日报，可选推送到手机（`--notify`、`--all`、`--project`、`--since-hours`）。 |
| `lynx-memory doctor`       | 自检 Python、依赖、本地召回、`settings.json`。                                    |
| `lynx-memory merge`        | 在项目级 / 全局两个仓库之间合并记忆（`--from` / `--to` 选 `project\|global`，可选 `--dry-run`）。 |
| `lynx-memory retag`        | 给历史 turn 回填结构化自动标签（`--scope project\|global\|both`，可选 `--dry-run` / `--limit`）。 |
| `lynx-memory sync`         | 通过 Turso 把记忆同步到云端（`init` / `init --all` / `status` / `reconcile`）。详见 [云端同步](#云端同步)。 |
| `lynx-memory delete`       | 永久删除某个 scope 的记忆（`--scope project\|global\|both`，默认带二次确认）。   |
| `lynx-memory uninstall`    | 卸载 hooks、slash 命令与 skill 链接（保留数据）。                               |

## 目标（Goals）

**目标**是按 scope（项目级或全局）设置的、描述你当前在做什么的一句话，可选。可以在
安装时设置（`lynx-memory init` / `init-project` 会询问，或用 `--goal "…"`），也可以
随时设置：

```bash
lynx-memory goal set "上线 v2 计费 API 并迁移现有客户"
lynx-memory goal show          # 查看项目级 + 全局目标、gating 状态
lynx-memory goal clear         # 清除当前 scope 的目标（需确认）
```

设置目标后，该仓库会改变两个行为：

- **存储 gating**：每个 turn 写库前，由配置的摘要 LLM（OpenAI / DeepSeek / Qwen）判断
  它是否与目标相关；判定为无关的 turn 不会进入数据库。默认采用**严格**判定，且**失败
  时放行**——若没有配置 LLM key 或调用出错，turn 仍会被存储，绝不因抖动丢记忆。每条
  被丢弃的 turn 都会记录到 `db/hook.log`。
- **结合目标的摘要**：单轮与整段会话的摘要都会优先保留推进目标的信息。

未设置目标时，行为与之前完全一致（所有 turn 照常存储与摘要）。修改目标不会删除已
存储的 turn，只影响之后哪些 turn 会被保留。可调项（`.env`）：

| 变量                  | 默认值   | 用途                                       |
| --------------------- | -------- | ------------------------------------------ |
| `GOAL_GATING_ENABLED` | `1`      | 设 `0` 则即使设了目标也照常存储所有 turn   |
| `GOAL_STRICTNESS`     | `strict` | `loose` \| `balanced` \| `strict`          |
| `GOAL_JUDGE_TIMEOUT`  | `8`      | 相关性 LLM 调用超时（秒，`0` = 不限）       |

## 工作日志

原始记忆回答的是「我们说过什么」；工作日志回答的是「我交付了什么、定了什么、学到了什么、还有什么没收尾」——
覆盖每个项目、每一天。`lynx-memory worklog` 读取本机所有记忆库，由 Claude（无头 `claude -p`）逐层写成：

```text
turns（+ 每轮笔记）
  └─► 单元 = 一个项目 × 一天 ─────────────────────► 项目卡（持续更新）
        工作项  状态：done │ done-unverified │             一句话定位 · 现状 · 未闭环
              uncommitted │ blocked:<谁> │                 现行决策 · 踩坑
              discussed-only │ abandoned                    口径/定义 · 指标 · 里程碑
        知识    踩坑 · 口径定义 · 结论 · 偏好（+ 证据 turn id）
```

「留什么、怎么写」是让多个 agent 基于真实记忆数据讨论定下来的（知识价值 / 管线架构 / 消费端三个视角）：

- **状态诚实**——想清了≠做了；改了没测是 `done-unverified`；没提交是 `uncommitted`；
  卡在别人那里是 `blocked:<谁>`。
- **没有锚点就不写**——每条都要带文件、commit、版本、数字或表名；「优化了 X」这类空话直接丢弃。
- **决策带理由**，也写被否掉的方案；当天反转的只记最终状态；返工次数会被记录。
- **两路输出**——「进展」用于复盘，「知识」（踩坑、指标口径、带口径的结论）用于检索「上次怎么解决 X 的」。
- **噪音不进模型**——CLAUDE.md 注入、skill 正文、子 agent 通知会先被清洗；被记成记忆的模板化批处理
  （例如 `claude -p` 流水线）会被识别出来，只计数不总结。密钥类信息会被脱敏。

### 先回填一次，之后自动运行

```bash
echo "SUMMARY_BACKEND=claude" >> ~/.openlynx/.env   # 用无头 Claude Code 总结

lynx-memory worklog backfill --dry-run   # 先看要建多少单元、调多少次 LLM
lynx-memory worklog backfill --jobs 5    # 总结全部历史（可断点续跑）
lynx-memory schedule install             # 之后每天 20:30 + 08:30 自动跑
lynx-memory resummarize --jobs 16        # 可选：用 Claude 重写所有旧的逐轮 / 会话笔记
                                         #   （加 --prune 顺带删除被判为无价值的 turn）

lynx-memory worklog status               # 覆盖范围、后端、定时任务
lynx-memory worklog show                 # 今天的日志
lynx-memory worklog show --project app   # 某个项目的项目卡
```

每个单元都带一份输入指纹，所以每次只重建有变化的部分：每晚的增量很便宜，重复运行不花钱，
电脑睡眠或关机错过的那几天会在下次运行时自动补齐（定时任务覆盖最近 14 天）。单元并行构建；
中途崩溃会从 `~/.openlynx/worklog/.staging.jsonl` 续跑。结果在**一个事务**里写入全局库
（`worklog_units`、`work_items`、`project_cards`），并渲染成普通文件——给人看，也给其他 agent 用：

```text
~/.openlynx/worklog/
  days/YYYY-MM-DD.md     每日日志，按项目分组
  projects/<名称>.md      项目卡（另有 <名称>.json）
  open-loops.md          所有项目的未闭环事项
  latest.md · index.json
```

**在哪里用到**

- **Web UI → 工作日志**：按天浏览、看项目卡和未闭环，并可搜索工作项和知识。
- **新会话**：在第一条提问时注入一次当前项目的项目卡（`<project-brief>`，最多约 1.4k 字符，
  并标明「可能过时，以代码 / git 为准」）。用 `WORKLOG_INJECT_BRIEF=0` 关闭。

**项目归属。** 项目级记忆库的 turn 都归该项目。全局库按工作目录归属——位于某个已有项目库内的目录归到该项目；
临时目录、`~` 和 `~/Desktop` 归入杂项桶，不算项目。用 `WORKLOG_EXCLUDE="*/scratch*,*/private"` 排除路径。

**`claude` 后端。** 每次调用都是隔离的 `claude -p`（无工具、无 MCP、禁用 hooks、`LYNX_MEMORY_NO_HOOK=1`、
不落会话文件），所以总结过程永远不会把自己记成记忆。模型：`CLAUDE_MODEL`（默认 `sonnet`）用于工作日志单元、
项目卡、会话笔记；`CLAUDE_FAST_MODEL`（默认 `haiku`）用于每轮笔记和目标判定。使用该后端时，目标相关性判定
挪到后台进程执行（turn 先入库，判为无关再软删除），`Stop` hook 不会变慢。`SUMMARY_BACKEND=auto` 永远不会自动选
`claude`——它消耗的是你的 Claude 套餐额度，需要显式开启。设置 `CLAUDE_USAGE_CAP=0.8`，可避免 OpenLynx 用掉 5 小时窗口最后的 20%（`lynx-memory worklog status` 会显示当前用量）。定时任务场景下请先 `claude setup-token`，把
`CLAUDE_CODE_OAUTH_TOKEN=…` 写进 `~/.openlynx/.env`；launchd 任务无法可靠地刷新钥匙串里的登录态。

## 每日日报

> [工作日志](#工作日志) 是它的持久化、结构化升级版：会落库、覆盖所有项目，也是定时任务构建的内容。
> `daily` 保留用于临时快速回顾和推送到手机。

`lynx-memory daily` 把项目当天的对话（本地 00:00 起，或 `--since-hours N`）汇总成一段
简短的「今天我做了什么」日报——优先复用每条已有的摘要，设了目标的话会围绕目标。
默认只打印，加 `--notify` 推送到手机。

```bash
lynx-memory daily                                  # 打印当前项目今天的日报
lynx-memory daily --project ~/code/app --notify    # 单个项目生成并推送
lynx-memory daily --all --notify                   # 聚合全机所有库
```

`--all` 会扫描全机所有库（全局库 + 每个项目的 `.lynx-memory/`），生成一份**按项目
分组**的跨项目日报——看到今天在所有项目做了什么，而不止某一个。扫描默认遍历 `$HOME`
（可用 `LYNX_SCAN_ROOTS` 改根目录、`LYNX_SCAN_DEPTH` 改深度），并跳过大 / 噪声目录。

推送渠道（从 env 自动识别，或用 `DAILY_NOTIFY_BACKEND` 强制指定）：

| 渠道         | env                  | 说明                                 |
| ------------ | -------------------- | ------------------------------------ |
| `serverchan` | `SERVERCHAN_SENDKEY` | 通过 Server酱推送微信                |
| `webhook`    | `DAILY_WEBHOOK_URL`  | 通用 JSON `POST {"title","body"}`    |

要每晚自动跑，用系统定时器调度即可。macOS 推荐用 `launchd`（LaunchAgent +
`StartCalendarInterval`，如 `Hour 21`）运行 `lynx-memory daily --all --notify`；用
`caffeinate -i` 包住，并提前两分钟加一条 `pmset repeat wakeorpoweron`，这样 Mac
休眠时也能按时触发。Linux 用 `cron`。

## Slash 命令

`lynx-memory init` 会把以下六个全局 slash 命令写入 `~/.openlynx/commands/`，再链接到
`~/.claude/commands/`、`~/.codex/commands/` 等宿主命令目录：

| 命令                       | 作用                                                  |
| -------------------------- | ----------------------------------------------------- |
| `/lynx-memory-status`      | 查看当前是项目级还是全局，并显示两个仓库的统计。      |
| `/lynx-memory-goal`        | 查看或设置按 scope 的目标（gating 存储、聚焦摘要）。  |
| `/lynx-memory-pull-global` | 把全局历史会话合并到当前项目（global → project）。    |
| `/lynx-memory-push-global` | 把当前项目的历史会话合并到全局（project → global）。  |
| `/lynx-memory-delete`      | 永久删除记忆，对话里强制双重确认（输 `DELETE` + `y`）。|
| `/lynx-memory-history`     | 打开本地 Web UI 浏览历史，支持搜索、打标签、删除。    |

这些命令是 Claude 自然语言执行模板，会自动跑 `lynx-memory status` /
`merge --dry-run` 预览，并在合并 / 删除前征得你的同意。

## Skills

`lynx-memory init` 会把内置 OpenLynx skill 安装到 `~/.openlynx/skills/openlynx/`，再
链接到 `~/.claude/skills/openlynx`、`~/.codex/skills/openlynx` 等支持的宿主 skill 目录。

## Web UI

运行 `lynx-memory web`，或在 Claude Code 中输入 `/lynx-memory-history`。
默认会打开[本地记忆库](http://127.0.0.1:9527/)。端口已占用时，以终端打印的地址为准。
用 `--port 8080` 指定其他端口，`--port 0` 自动选择空闲端口，`--no-open` 只启动服务。
在启动服务的终端按 `Ctrl+C` 可停止服务。

### 查找一段对话

1. 在侧栏的**项目空间**选择一个库。**全局记忆**只包含全局库的记录。
   要查某个项目，请选择对应目录。可以在**设置 → 记忆目录**中重新扫描或隐藏目录。
2. 选择 **Codex**、**Antigravity** 或 **Claude Code** 筛选来源。
   点击热力图中有记录的日期，或使用日期和标签筛选。热力图统计整个所选库。
3. 按 `⌘K` 或 `Ctrl+K` 聚焦搜索框，输入关键词后按回车。
   例如，要找 Codex 保存的 hook 修复记录，可以选择 **Codex**，输入 `SessionEnd`。
4. 切换网格或列表视图，点开记忆查看完整对话、复制回复或编辑标签。
   启用摘要后可以在详情中重新生成摘要。单条和批量删除都会将记录标记为已删除。

| 搜索方式 | 适用场景 |
| --- | --- |
| 关键词 | 在提问和回复中匹配原文，适合查找报错、文件名和标识符。 |
| 相关性 | 按词项覆盖率和稀有程度排序。先应用来源、日期和标签筛选，最多显示 30 条结果。 |

两种搜索都在本机完成。在侧栏**设置 → 记忆注入**可调整注入条数和最低相关度。配置保存到 `~/.openlynx/.env`。
要同时关闭 hook 的摘要和目标判定，请参见[本地检索](#本地检索)。

**检索记录**展示已保存的历史命中。本地只读召回不会新增记录，“最常被检索”也只统计已有记录。
**[工作日志](#工作日志)**可按天或项目浏览工作项、知识和未闭环事项。
首次打开默认使用中文，顶栏可切换语言和明暗主题，浏览器会保留偏好。

### 全局记忆返回 HTTP 500 时怎么办

如果启用了 Turso 同步，旧版网页服务可能在 hook 更新副本后继续使用旧连接。
此时列表和统计接口可能报告 `database disk image is malformed`。
新版服务为每个请求重新打开副本。刷新失败时，仍可只读浏览已有且表结构兼容的副本。
写入需要同步连接可用。

更新后停止旧的网页服务，重新运行 `lynx-memory web`，再刷新页面。
在另一个终端检查列表和统计接口。按实际端口替换 `9527`。
以下命令只打印 HTTP 状态码，正常时两项均为 `HTTP 200`。

```bash
curl -fsS -o /dev/null -w 'HTTP %{http_code}\n' 'http://127.0.0.1:9527/api/turns?scope=global&page_size=1'
curl -fsS -o /dev/null -w 'HTTP %{http_code}\n' 'http://127.0.0.1:9527/api/overview?scope=global'
```

若仍报错，先备份整个 `~/.openlynx/db/`，保留副本及其配套文件。
在备份上只读检查数据库完整性。不要仅凭这条报错删除或重建副本。

### 从源码更新网页

更新前端依赖或界面后，在仓库根目录重新构建并启动服务。

```bash
npm --prefix web ci
npm --prefix web run build
lynx-memory web
```

### 标签类型

为了让记忆更稳定地被组织和召回，标签分为几类更细的 taxonomy：

- `user.role`：用户级角色信息，例：`role:产品经理`
- `user.preference`：用户偏好 / 习惯，例：`preference:偏好简洁回答`
- `project.repo`：项目或仓库身份，例：`repo:openlynx`
- `project.stack`：稳定技术栈，例：`stack:react`、`stack:fastapi`
- `module.feature`：当前轮对话关联的模块 / 功能域，例：`module:storage`
- `custom`：手工补充标签，继续兼容原来的自由标签

保存对话时，本地规则会自动添加 `user.*`、`project.*` 和 `module.*` 标签。可以在网页中按标签筛选记忆。

历史数据可以用下面的命令回填：

```bash
# 先预览会影响多少条
lynx-memory retag --scope both --dry-run

# 正式写回
lynx-memory retag --scope both
```

## 项目级 vs 全局

默认全局共享。在某个项目根目录跑：

```bash
cd ~/code/my-project
lynx-memory init-project
```

会创建 `.lynx-memory/` 标记目录。之后只要 cwd 在该项目内，记忆就自动切到项目级仓库
`<project>/.lynx-memory/db/`，与全局 `~/.openlynx/` 互不污染。

随时用 `/lynx-memory-status` 查看当前 scope，用 `/lynx-memory-pull-global` /
`/lynx-memory-push-global` 在两层之间搬运历史。

## 云端同步

OpenLynx 使用 [Turso](https://turso.tech) 的 libSQL 嵌入式副本实现跨设备召回。
启用同步后，网页从本地 `db/sync-memory.db` 读取记忆，按配置的间隔尝试拉取更新。
网页写入通过同步连接提交到远端主库。

每个项目有**独立**数据库，全局库也单独一个，历史互不混淆。项目的稳定身份从其
**git remote** 派生，因此同一个仓库在两台电脑上会映射到同一个数据库；没有 remote
的项目则回退到基于路径的 id。

**配置步骤**——注册一个免费的 Turso 账号并创建 **API token**，然后把凭证填进
`~/.openlynx/.env`，或在 Web UI **⚙ 设置 → 云端同步 (Turso)** 面板里填写
（`TURSO_API_TOKEN`、`TURSO_ORG`、`TURSO_GROUP`）。之后创建并上传某个仓库：

```bash
cd ~/code/my-project
lynx-memory sync init          # 当前项目：创建数据库并上传本地数据
lynx-memory sync init --all    # 本机所有项目仓库
lynx-memory sync status        # 查看已配置情况（全局 + 当前项目）
```

`sync init` 会写入 `<project>/.lynx-memory/sync.json`（自动加进 gitignore——里面
含该项目数据库的 token）。换台电脑时，clone 仓库后再跑一次 `lynx-memory sync
init`：基于 git remote 派生的 id 会把它绑定到同一个数据库，下次同步即把已有记忆拉
下来。

**全局**库则通过 `OPENLYNX_SYNC_*` 环境变量单独同步（同样可在设置面板里改，那里的
**开启云端同步**开关对应 `OPENLYNX_SYNC_ENABLED`）。副本更新后，即可在本机检索其他设备保存的对话。

如果 hook 没能及时拿到副本锁（或远端不可达），它会把这一轮写进本地的 `db/memory.db`，避免丢数据。
`lynx-memory sync reconcile [--dry-run]` 会把这些滞留行合并回同步副本（同一轮的新版本覆盖旧版本；
早于副本创建时间的行不会被"复活"），每次运行 `worklog` 也会自动做这一步。

## 配置

全部可选，写在 `~/.openlynx/.env`：

| 变量                | 默认值                        | 用途                              |
| ------------------- | ----------------------------- | --------------------------------- |
| `TOP_K`             | `5`                           | 每次注入的最多记忆条数            |
| `MIN_SCORE`         | `0.7`                         | 召回分数下限（0–1）                 |
| `SUMMARY_ENABLED`   | `1`                           | 设为 `0` 或 `false` 可关闭自动生成的逐轮摘要和会话摘要。 |
| `SUMMARY_BACKEND`   | `auto`                        | `auto` 按 OpenAI → DeepSeek → Qwen 顺序选择首个已配置密钥的服务。设为 `claude` 可使用 Claude Code。指定某个 API 服务后，若已配置其密钥则优先使用。 |
| `CLAUDE_MODEL`      | `sonnet`                      | `claude` 后端：工作日志单元、项目卡、会话笔记 |
| `CLAUDE_FAST_MODEL` | `haiku`                       | `claude` 后端：每轮笔记、目标判定 |
| `CLAUDE_BIN`        | `PATH` 中的 `claude`          | Claude Code CLI 路径              |
| `CLAUDE_TIMEOUT`    | `300`                         | 每次 `claude -p` 调用的超时（秒） |
| `CLAUDE_USAGE_CAP`  | —                             | 例如 `0.8`：套餐用量窗口达到 80% 后，OpenLynx 停止所有 `claude -p` 调用直到窗口重置（用量取自每次调用返回的限额信息；批处理会安全停下、之后续跑，hook 只是暂不写笔记） |
| `CLAUDE_USAGE_CAP_WINDOWS` | `five_hour`            | 上限监控哪些窗口（`five_hour`、`seven_day`，逗号分隔） |
| `CLAUDE_CODE_OAUTH_TOKEN` | —                       | `claude setup-token` 生成的长期 token，供定时任务（launchd/cron）使用 |
| `PRUNE_NO_VALUE`    | `0`                           | 设为 `1`：笔记模型可对没有长期价值的 turn（寒暄、空的或中断的交互、模板化批处理）回答 `NO_VALUE`，这些 turn 会被软删除并记录到 `~/.openlynx/worklog/pruned.jsonl`，可用 `lynx-memory restore-pruned` 恢复 |
| `WORKLOG_DIR`       | `~/.openlynx/worklog`         | 工作日志导出目录                  |
| `WORKLOG_EXCLUDE`   | —                             | 逗号分隔的项目路径 glob，命中的不进工作日志 |
| `WORKLOG_INJECT_BRIEF` | `1`                        | 会话第一条提问时注入项目卡        |
| `WORKLOG_LANG`      | 自动                          | 导出 Markdown 的标签语言 `zh` / `en` |
| `OPENAI_API_KEY`    | —                             | 使用 OpenAI 生成摘要时需要   |
| `OPENAI_MODEL`      | `gpt-4o-mini`                 | OpenAI 摘要用的模型               |
| `OPENAI_BASE_URL`   | `https://api.openai.com/v1`   | 兼容 OpenAI 协议的自定义端点      |
| `DEEPSEEK_API_KEY`  | —                             | `SUMMARY_BACKEND=deepseek` 时必填 |
| `DEEPSEEK_MODEL`    | `deepseek-chat`               | DeepSeek 摘要用的模型             |
| `DEEPSEEK_BASE_URL` | `https://api.deepseek.com/v1` | DeepSeek 端点覆盖                 |
| `QWEN_API_KEY`      | —                             | `SUMMARY_BACKEND=qwen` 时必填（也接受 `DASHSCOPE_API_KEY`） |
| `QWEN_MODEL`        | `qwen-turbo`                  | Qwen 摘要用的模型                 |
| `QWEN_BASE_URL`     | DashScope 兼容模式地址        | Qwen/DashScope 端点覆盖           |
| `LYNX_MEMORY_DIR`   | `~/.openlynx`                 | 全局记忆目录          |
| `TURSO_API_TOKEN`   | —                             | Turso API token；`lynx-memory sync init` 用它创建各项目数据库 |
| `TURSO_ORG`         | —                             | Turso 组织标识                    |
| `TURSO_GROUP`       | `default`                     | 新建项目数据库所属的 Turso 分组   |
| `OPENLYNX_SYNC_URL` | —                             | **全局**库 Turso 数据库的 libSQL 地址 |
| `OPENLYNX_SYNC_TOKEN` | —                           | 全局库数据库的鉴权 token          |
| `OPENLYNX_SYNC_ENABLED` | `0`                       | 设为 `1` 开启全局库同步           |
| `OPENLYNX_SYNC_INTERVAL` | `60`                     | 打开副本时两次拉取的最小间隔（秒）      |

「云端同步」「目标」「工作日志」与「每日日报」的专属环境变量见对应章节。

## 可选：MCP 服务

也可以把记忆暴露为 MCP 工具（`search_memory` / `list_recent` / `stats` / `forget`），
让 Claude 主动检索。在 `~/.claude.json` 或 `.mcp.json` 加：

```json
{
  "mcpServers": {
    "lynx-memory": {
      "command": "lynx-memory-mcp"
    }
  }
}
```

## 卸载

```bash
lynx-memory uninstall                   # 移除 hooks、slash 命令与 skill 链接
lynx-memory delete --scope global       # 删除全局存储数据（带确认）
# 或
rm -rf ~/.openlynx                       # 直接 rm（不可逆）
```

## 隐私说明

- 全局记忆默认保存在 `~/.openlynx/`，项目记忆保存在项目的 `.lynx-memory/`。
- [本地检索](#本地检索)命中的片段会进入当前助手的上下文。使用远程摘要服务时，相应文本会发给配置的服务商。
- [云端同步](#云端同步)默认关闭。启用后，记忆、摘要和标签会同步到你配置的 Turso 数据库。
- 如需静态加密，可将 `LYNX_MEMORY_DIR` 指向已加密的卷。

## Roadmap

- [x] **项目级 / 全局双层存储**
  默认全局共享，进入含 `.lynx-memory/` 标记的项目目录后自动切换到项目级，避免不同项目的历史互相污染。在项目根目录运行 `lynx-memory init-project` 创建标记。检索支持 `scope=auto|project|global|merged`（hooks 通过 `LYNX_MEMORY_SCOPE` 环境变量切换；MCP 工具直接传 `scope` 参数）。

- [x] **Codex CLI** — 已通过 hooks 接入，与 Claude Code 共用同一套存储；使用 `lynx-memory init --target codex`（或 `--target all`）。详见上文「Codex CLI（跨宿主记忆）」一节。

- [x] **本地 Web UI 记忆浏览器**
  在 [Web UI](#web-ui) 中切换记忆库、按助手和日期筛选、搜索、编辑标签或批量删除。

- [x] **目标与每日日报** — 设置按 scope 的目标来 gating 存储、聚焦摘要；`lynx-memory daily` 生成当天日报（单项目或 `--all` 全机聚合），并可推送到手机。

- [x] **工作日志** — 由 Claude 写的「项目 × 天」工作记录（状态诚实、可复用知识、持续更新的项目卡）；支持全量回填、定时补跑、Web UI 视图和会话开场项目简报。详见 [工作日志](#工作日志)。

- [ ] **周报 / 月报** — 把每日单元再汇总成周、月回顾。

- [ ] **其他 CLI（Cursor、Gemini CLI 等）** — 尚未接入。**Cursor**：需等待官方开放可用的 hooks 能力后再对接（当前策略是先等 hook）；在此之前仍可按需使用 MCP 等方式。

- [ ] **统一多客户端安装器**
  未来提供 `lynx-memory install --client <name>` 一键写入 MCP 配置，并为支持的客户端附带强制召回的 rules 模板。

- [x] **跨设备云端同步** — `lynx-memory sync init` 通过本地优先的嵌入式副本，把每个
  仓库同步到各自的 Turso（libSQL）数据库，并以 git remote 为键，让同一个仓库在任意
  电脑上都能召回同一份记忆。详见 [云端同步](#云端同步)。

- [ ] **记忆导入 / 导出** — 提供 `lynx-memory export` / `import` 命令，支持 JSONL 格式
  备份与恢复，独立于上面的云端同步。

- [ ] **更强的自动打标签（精准 / 联想）**
  在现有规则式 `retag` 与类型化标签体系之上，增强对对话的自动打标能力；支持在 **精准模式**（紧贴字面、便于核对）与 **联想模式**（更宽关联、利于召回）之间切换。

- [ ] **召回模式与可配置优先级**
  在关键词匹配之外，支持按 **召回次数**、**最相关**（相关性得分）、**最近使用**（最近命中 / 注入）等信号组合排序；提供预设模板，并允许手动调节权重或优先级规则。

## 更新日志

[查看版本标签](https://github.com/by123/OpenLynx/tags)

### 0.9.0

- **本地召回**。Hook、CLI、MCP 和网页按本地文本匹配。召回无需密钥，当前助手判断哪些片段有用。可选的摘要和目标判定仍可调用模型。
- **Codex 和 Antigravity**。Codex 按轮次保存最终回复，下一次提问时可补录延迟写入的内容。AGY 跳过取消、失败和未完成的后台任务。关闭摘要后，会话结束时也会跳过摘要生成。
- **记忆库网页**。新增助手筛选、日期热力图和相关性排序。修复同步副本更新后全局记忆列表和统计接口可能返回 HTTP 500 的问题。
- **笔记维护**。`resummarize` 支持并发和断点续跑，逐轮笔记保留长回复末尾。可用 `CLAUDE_USAGE_CAP` 限制 Claude 调用。启用 `PRUNE_NO_VALUE=1` 或 `resummarize --prune` 后，可用 `restore-pruned` 恢复被清理的对话。

### 历史版本

- **0.8.0** — **工作日志**（`lynx-memory worklog`）：把所有记忆库的历史由 Claude 总结成「项目 × 天」单元（带诚实状态的工作项、可复用知识、证据）和持续更新的项目卡；`backfill` 回填全部历史，按输入指纹增量运行，可断点续跑，单事务写入；导出 Markdown/JSON；Web UI 新增 **工作日志** 视图；会话第一条提问注入项目简报。新增 **`claude` 总结后端**（无头 `claude -p`，需显式开启），用于每轮笔记、会话笔记和目标判定（判定挪到后台进程）。**`lynx-memory schedule`** 安装每晚任务（launchd / cron），自动补跑。可靠性：后台进程调 LLM 时不再占用副本锁；`lynx-memory sync reconcile`（以及每次工作日志运行）把滞留在本地兜底库的行合并回同步副本；记忆库发现能识别只有副本的库。质量：总结前清洗 CLAUDE.md 注入、skill 正文、task-notification 等噪音，这类消息也不再触发召回；笔记改用带类型的格式（`[decision]`、`[pitfall]`、`[todo]` …）；每个会话只保留一份会话笔记，且取材于回复结尾的结论而不是开头。
- **0.7.2** — libSQL 副本的跨进程锁；批量操作改为集合式写入。
- **0.7.1** — turn 与摘要支持软删除，并随同步传播。
- **0.7.0** — Web UI：每个项目一个标签页、批量删除、项目可见性。

- **0.6.0** — **云端同步**（基于 Turso / libSQL 嵌入式副本）：`lynx-memory sync init` 为每个项目创建独立数据库（以 git remote 为键，保证跨电脑稳定召回），`--all` 同步本机所有仓库。Web UI ⚙ 设置面板重排为**左侧菜单**，其中 **云端同步 (Turso)** 分区把全局库同步与项目建库两种情况分开。
- **0.5.0** — Web UI 重做：全宽卡片画廊 + 右侧详情抽屉，暖色主题；界面国际化（**默认英文**，一键切**中文**）；记忆列表支持**按日期筛选**（`/api/turns` 新增 `since` / `until`）。

## 协议

MIT — 详见 [LICENSE](https://github.com/by123/OpenLynx/blob/main/LICENSE)。
