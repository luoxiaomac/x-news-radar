# x-news-radar

<p align="center">
  <a href="#中文说明">中文说明</a> · <a href="#english">English</a>
</p>

> 面向 AI 协同开发的个人 X（Twitter）情报雷达：支持在本地或 VPS 独立运行，核心接口专为配合 Grok Bot 接管而设计，可部署在 **Grok Bot 云端环境** 或 **你自己的 VPS**。
>
> An AI-first personal X (Twitter) intelligence radar: runnable standalone via CLI, designed for autonomous operation by a Grok Bot — deployable on **Grok Bot's cloud machine** or **your own VPS**.

---

<a id="中文说明"></a>
## 中文说明

运营 X 账号最消耗精力的环节，往往在于每天花两小时刷信息流，却依然找不到一条值得动笔的线索。

大多数新闻工具在制造另一种噪音：它们把一百条通稿压缩成一百条摘要，而一条好帖子的起点是信息差和切口。更常见的问题是，你每天实际发出去的帖子、拿到高互动的题材，和新闻工具推给你的东西完全脱节——工具不知道你昨天写了什么，也不知道它漏掉了什么。

`x-news-radar` 是一个面向 AI 协同开发的个人情报雷达。你可以在本地终端或 VPS 上直接独立运行它的命令行脚本，但它的核心接口、JSON 输出和文档协议，都是为了让 Grok Bot 这类 AI 代理能够直接接管整个工作流而设计的。它可以零运维部署在 Grok Bot 的云端环境，也可以单进程跑在你自己的 VPS 上。

### 职责分工与 API Key 说明

雷达把工作拆成两层：体力活交给确定性的本地 Python 代码，主观筛选交给大模型 API（默认配置为 DeepSeek，在 `config.yaml` 中也可替换为任意兼容 OpenAI 接口的模型 API）。

运行打分和摘要需要消耗少量模型额度，因此你需要自备大模型 API Key。这个 Key **不会交给 `x-news-radar` 项目方**，也不会写进仓库或配置文件，而是**只输入并保存在你自己的 Bot 环境（或你自己的 VPS 环境变量）中**，由本地脚本在运行时读取。

### 雷达负责筛选与排序

抓取、URL 清洗、去重和 SQLite 状态管理全部由本地 Python 完成，不消耗 Token。接入的大模型只按 `taste.md` 里的标准做批量打分，再结合「精准（exploit）、跨界（explore）、盲盒（random）」三种槽位配比以及 `breaking`（突发）/ `evergreen`（常青）双轨时效衰减，每次挑出 6 到 8 条推送。软去重窗口：突发 12 小时、常青 48 小时；展示顶部最多 2 条 ⚡快讯。

每条推送只包含三样东西：一句反差事实、一个切口、一条由数据库直接回填的原始链接，外加一句不带修辞的客观内容说明（`form_blurb`）。先看事实再决定点不点开，避免被标题党浪费时间。

### Grok Bot 负责调研、屏蔽与权重校准

1. **点选深挖**：Bot 定时推卡。你只勾想写的那几条，没勾的直接跳过，不做任何惩罚。勾中后，Bot 会联网查证一手出处、关键数据、反方争议和同类历史案例，同时给出三种不同站位的开头切口，帮你跳过空白文档的前五分钟，把判断和人味留给你自己。
2. **即时屏蔽**：看到不想再看的类型，回一句 `#编号 别推 原因`。该条目对应的信源和分类会降权，同时生成一条屏蔽规则写进 `taste.md`，下一轮打分直接从源头过滤。
3. **夜间复盘与漏推校准**：每天晚上，Bot 会读取你当天实际发在 X 上的帖子和互动数据。它会把来自雷达的高互动推文反馈给排序算法；同时对照你自发发布的帖子，评估有哪些你真正关心的相关消息没有推给你，据此提炼新的偏好规则、调整第二天各信源与题材的推送权重，并输出一份复盘报告。

> **获取配套 Grok Bot**：可在 X 联系 **[@luoxiao42](https://x.com/luoxiao42)** 领取配置好的 Grok Bot，或按仓库内的 [`BOT.md`](./BOT.md) 与 [`AGENT.md`](./AGENT.md) 自行配置。

### 快速开始

```bash
git clone https://github.com/luoxiaomac/x-news-radar.git
cd x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. 无 Key 本地试跑（Mock 模式）
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch --json

# 2. 真实运行（API Key 仅在你自己的 Bot 环境或 VPS 环境变量中提供）
export DEEPSEEK_API_KEY="your-api-key"
.venv/bin/python3 run.py --json
```

### 架构与接口细节（供 AI 代理与开发者参考）

- **CLI 与结构化契约**：
  - `.venv/bin/python3 run.py --json`（及 `--next-batch --json`）：日志输出至 `stderr`，`stdout` 输出包含 `hook`、`cut`、`form_blurb`、`form_label`、`form_value`、`original_url` 的纯 JSON，并落盘 `data/last_briefing.json`。
  - `.venv/bin/python3 feedback.py "#编号 用了|好|垃圾|展开|写|滚|别推 [原因]"`：写入 `articles.feedback` 与 `feedback_reason`，并滚动更新 `taste.md` 的 `<!-- RADAR_EXAMPLES_START -->` 与 `<!-- RADAR_RULES_START -->` 区块。
  - `.venv/bin/python3 x_sync.py data/x-posts-sync.json`：按 `post_id` upsert 用户 X 发帖与互动数据至 SQLite `x_posts` 表，区分 `radar` 与 `organic` 来源。
  - `.venv/bin/python3 daily_report.py --json`：汇总漏斗与发帖战报，从高互动 `organic` 帖中提炼 `[偏好]` 规则写入 `taste.md`，并输出低产信源调整建议。
- **模型配置与密钥隔离**：
  - `radar/analyzer.py` 使用标准 Chat Completions JSON 接口，默认指向 `deepseek-chat`，可在 `config.yaml` 中修改 `api_url` 与 `model` 对接其他兼容 API；密钥仅通过环境变量 `DEEPSEEK_API_KEY` 在用户自己的 Bot 主机或 VPS 本地读取（推荐权限 `600` 的 `~/.secrets/deepseek.env`）。
- **排序与安全机制**：
  - 排序公式：`FinalScore = ai_base_score * (0.8 + 0.02 * health_score) * preference_multiplier / ((EffectiveAgeHours + hours_offset) / hours_offset)^recency_exp`。优先取 `published_at` 计算真实年龄。双轨 TTL：`breaking`（2 天，offset 4 / exp 2.2）与 `evergreen`（30 天，offset 168 / exp 0.35）；旧标签 `news` 视为 `breaking`。偏好乘数限定在 `[0.80, 1.25]`。
  - 防注入与防幻觉：喂给大模型的文章内容经 XML 转义并包裹在不可信数据标签内；模型禁止输出 URL，所有推送链接由 Python 按 `article_id` 从 SQLite 强回填。
- **AI 接管入口**：仓库根目录的 [`BOT.md`](./BOT.md) 与 [`AGENT.md`](./AGENT.md) 已包含完整的环境检测、自动部署、密钥隔离、定时例程与安全红线说明。

---

<a id="english"></a>
## English

The hardest part of running an X account is rarely writing—it is spending two hours scanning feeds every day without finding a single angle worth posting.

Most news tools add another layer of noise: they compress a hundred press releases into a hundred summaries, while a good post starts from an information gap and a clear mechanism. Worse, what you actually publish and get engagement on is completely disconnected from what your news tool sends you—the tool has no idea what you wrote yesterday or what signals it missed.

`x-news-radar` is an AI-first personal intelligence radar. You can run its CLI scripts standalone on a local machine or VPS, while its JSON contracts and markdown runbooks are built for autonomous operation by an AI agent such as a Grok Bot. It deploys cleanly on **Grok Bot's cloud machine** (zero ops) or as a single-process service on **your own VPS**.

### Architecture Split & API Key Ownership

The radar separates deterministic work from subjective judgment: Python handles all mechanical steps at zero token cost, and an LLM API handles scoring and summarization (configured for DeepSeek by default, or any OpenAI-compatible Chat Completions API via `config.yaml`).

Because scoring uses model tokens, you supply your own LLM API Key. You **never hand your key to `x-news-radar`** or commit it to any file—you enter and store it strictly inside your own Bot environment or VPS environment variables (`DEEPSEEK_API_KEY`), read locally at runtime.

### What the Radar Does

Fetching, URL cleaning, hard/soft deduplication, and SQLite (WAL) state management run in local Python. The LLM scores batches against `taste.md`, then the ranker applies dual-track freshness (`breaking`: 2d TTL, soft-dedup 12h; `evergreen`: 30d TTL, soft-dedup 48h; legacy `news` == `breaking`) and slot quotas (`11 exploit : 7 explore : 2 random`) to pick 6–8 items per run (displaying proportional slots such as `4 : 3 : 1`; at most two ⚡ breaking pins on top).

Each item returns a contrast hook, a writing angle, a SQLite-backfilled `original_url`, and a plain-fact `form_blurb` so you can judge the substance before clicking.

### What Grok Bot Does

1. **Research on selection**: Unselected cards expire silently with zero penalty. When you select items, the Bot researches primary sources, hard numbers, counter-arguments, and historical parallels, and drafts three distinct opening angles.
2. **Instant mute**: Reply `#id mute <reason>` (or `#编号 别推 原因`) to down-rank that source/category and append a mute rule into `taste.md` for future scoring.
3. **Nightly review & missed-signal calibration**: Every night, the Bot reads your actual published X posts and engagement metrics. It feeds high-performing radar-originated posts back into ranking weights, and compares your organic posts against what the radar pushed—identifying relevant news the radar missed, distilling new preference rules into `taste.md`, and calibrating next-day source/category weights.

> **Get the companion Grok Bot**: Reach out to **[@luoxiao42](https://x.com/luoxiao42)** on X to claim a pre-configured Grok Bot, or self-configure using [`BOT.md`](./BOT.md) and [`AGENT.md`](./AGENT.md).

### Quick Start

```bash
git clone https://github.com/luoxiaomac/x-news-radar.git
cd x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Key-free dry run (mock LLM)
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch --json

# Live run (provide your API key in your own Bot or VPS environment)
export DEEPSEEK_API_KEY="your-api-key"
.venv/bin/python3 run.py --json

# Run full unit test suite (92 tests)
.venv/bin/python3 -m unittest discover -s tests -v
```

### Technical & Agent Integration Details

- **CLI Contracts**:
  - `run.py --json` / `run.py --next-batch --json`: logs to `stderr`, structured JSON (`hook`, `cut`, `form_blurb`, `form_label`, `form_value`, `original_url`) to `stdout` and `data/last_briefing.json`.
  - `feedback.py "#id 用了|好|垃圾|展开|写|滚|别推 [reason]"`: updates `articles.feedback`, `feedback_reason`, and `taste.md` rolling examples / dynamic rules (`<!-- RADAR_RULES_START -->`).
  - `x_sync.py data/x-posts-sync.json`: upserts published X posts (`radar` vs. `organic`) and engagement metrics into SQLite `x_posts`.
  - `daily_report.py --json`: outputs daily funnel + top posts + low-yield source suggestions, and distills preference rules from high-performing `organic` posts into `taste.md`.
- **LLM & Security**: `radar/analyzer.py` uses a standard Chat Completions JSON endpoint configurable in `config.yaml` (`api_url`, `model`). Untrusted feed content is XML-escaped; LLMs are forbidden from emitting URLs—links are strictly backfilled from SQLite by `article_id`.
- **Agent Entrypoints**: See [`BOT.md`](./BOT.md) and [`AGENT.md`](./AGENT.md) for full autonomous setup, `~/.secrets/deepseek.env` handling, and cron schedules.

---

## License

[MIT](./LICENSE)
