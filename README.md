# x-news-radar

<p align="center">
  <a href="#中文说明">中文说明</a> · <a href="#english">English</a>
</p>

> 为 X（Twitter）内容创作者打造的轻量级个人情报雷达，**专为配合 Grok Bot 使用而设计**；支持部署在 **Grok Bot 云端机** 或 **你自己的 VPS**。
>
> A lightweight personal long-tail news radar built to **pair with a Grok Bot** for X (Twitter) creators — deployable on **Grok Bot's cloud machine** or **your own VPS**.

---

<a id="中文说明"></a>
## 中文说明

### 为什么做这个项目

X 上最不缺的是二手搬运和通稿，真正稀缺的是**注意力**和**信息差**：
- **0 Token 体力活**：RSS/Atom 并发抓取、纯文本快照、URL 参数清洗 + SHA256 硬去重、48 小时标题 Jaccard 软去重、SQLite 状态机，全部由确定性 Python 完成。
- **极低 Token 主观判断**：DeepSeek 只对 `pending` 条目做批量打分（跨源 round-robin，每批最多 80 条），只给入选展示的 6～8 条补全文、写摘要、生成 X Hook / 切口和客观事实说明（`form_blurb`）。
- **防茧房的槽位机制**：候选池 20 条按 **11 精准 : 7 跨界 : 2 盲盒** 分配；展示截断（默认 8 条）按比例抽选（**4 精准 : 3 跨界 : 1 盲盒**），宁缺毋滥。
- **越用越懂你的双向闭环**：
  - 未勾选默认**中性跳过**，零惩罚；
  - 明确说 `#编号 别推 [原因]` 直接写入 `taste.md` 动态屏蔽区，下一轮打分从源头过滤；
  - 每晚同步 X 发帖与互动数据（`x_sync.py`），雷达来源的高互动爆款反哺排序权重，非雷达自发高互动帖自动提炼成正向偏好规则（`daily_report.py`）。
- **安全与防幻觉设计**：仓库与配置中绝不存任何 API Key（`DEEPSEEK_API_KEY` 仅从环境变量读取）；输入经 XML 转义防 Prompt Injection；模型禁止输出 URL，所有推送链接由 Python 按 `article_id` 从 SQLite 强回填。

### 配合 Grok Bot 使用与部署方式

本项目是 **Grok Bot 的情报底座**，两端分工明确：
- **雷达（本仓库）**：负责并发抓 RSS、去重、DeepSeek 低成本打分、时效衰减与偏好排序、SQLite 状态存储、动态品味维护（`run.py --json`、`feedback.py`、`x_sync.py`、`daily_report.py --json`）。
- **Grok Bot**：负责定时推灵感卡片 + 勾选表单、用户点选后联网深挖背景并给 3 种 X 开头切口、接收 `#编号 别推` 反馈、每晚读取用户 X 主页互动数据并输出运营复盘日报（详见 [`BOT.md`](./BOT.md) 与 [`AGENT.md`](./AGENT.md)）。

**支持两种部署环境**：
1. **Grok Bot 云端机（推荐，零运维）**：直接把本仓库交给 Grok Bot，Bot 会自动克隆并部署到 `/workspace/x-news-radar`，配好虚拟环境与定时例程。
2. **你自己的 VPS / 本地机器**：任意 Linux / macOS 服务器均可单进程独立运行（也方便搭配本地 RSSHub 抓取财联社、澎湃、财新等源）。

> **如何获取配套 Grok Bot**：
> - 想直接领取配置好的 Grok Bot，欢迎在 X 上联系 **[@luoxiao42](https://x.com/luoxiao42)**；
> - 也可以直接复制本仓库的 [`BOT.md`](./BOT.md) 自行配置。

### 工作流一览

```text
RSS/Atom 并发抓取 (+ 可选 Reddit 采集)
        │
        ▼
URL 硬去重 + 48h 标题 Jaccard 软去重 ──▶ SQLite (data/radar.db)
        │
        ▼
DeepSeek 批量打分 (结合 taste.md 静态品味 + 动态偏好/屏蔽规则)
        │
        ▼
分档时效衰减 (news 7d / evergreen 30d) + 反馈与 X 互动加权
        │
        ▼
按槽位比例展示 6～8 条 (4 精准 : 3 跨界 : 1 盲盒) ──▶ run.py --json
        │
        ├── 勾选想挖 ──▶ feedback.py "#编号 好/写" + Grok Bot 深挖素材包与 3 种切口
        ├── 未勾选   ──▶ 中性跳过，零惩罚
        ├── 明确屏蔽 ──▶ feedback.py "#编号 别推 原因" ──▶ 写入 taste.md 动态屏蔽规则
        └── 每晚复盘 ──▶ x_sync.py 同步 X 互动 + daily_report.py --json 进化品味
```

### 快速开始

```bash
git clone https://github.com/luoxiaomac/x-news-radar.git
cd x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1. 无 Key 本地试跑（Mock 模式）
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch --json

# 2. 真实运行（DeepSeek Key 仅通过环境变量传入，切勿写入仓库）
export DEEPSEEK_API_KEY="your-deepseek-api-key"
.venv/bin/python3 run.py --json
```

### 核心命令速查

| 场景 | 命令 |
| :--- | :--- |
| 抓取 + 打分 + 推送（Bot 推荐） | `.venv/bin/python3 run.py --json` |
| 换一批（备胎池再取最多 6 条） | `.venv/bin/python3 run.py --next-batch --json` |
| 记录正向反馈 / 写稿标记 | `.venv/bin/python3 feedback.py "#104 好"` / `"#104 写"` |
| 屏蔽同类（写入 `taste.md` 规则） | `.venv/bin/python3 feedback.py "#104 别推 社会猎奇"` |
| 标记噪音 / 展开原文快照 | `.venv/bin/python3 feedback.py "#104 滚"` / `"#104 展开"` |
| 同步 X 发帖与互动数据 | `.venv/bin/python3 x_sync.py data/x-posts-sync.json` |
| 每日复盘与自发帖品味进化 | `.venv/bin/python3 daily_report.py --json` |
| 运行单元测试（92 项） | `.venv/bin/python3 -m unittest discover -s tests -v` |

### 排序与安全说明

```text
FinalScore = ai_base_score * (0.8 + 0.02 * health_score) * preference_multiplier
             / ((EffectiveAgeHours + hours_offset) / hours_offset)^recency_exp
```

- **真实发布时间 + TTL**：优先取 `published_at` 与 `first_seen_at` 中更早者；`news` 档 7 天过期，`evergreen` 档 30 天过期。
- **有界偏好乘数（`[0.80, 1.25]`）**：融合近 90 天 `used / good / garbage / muted` 反馈与雷达来源 X 高互动表现（`x_posts`），冷启动为 `1.0`。
- **安全红线**：`DEEPSEEK_API_KEY` 建议存于权限 `600` 的 `~/.secrets/deepseek.env` 中按需 `source`；`.gitignore` 默认忽略 `.env`、SQLite 数据库与简报缓存。

---

<a id="english"></a>
## English

### What is `x-news-radar`?

`x-news-radar` is a lightweight, single-process personal information radar built for X (Twitter) creators and designed to **work hand-in-hand with a Grok Bot**.

- **Zero-token heavy lifting**: Concurrent RSS/Atom fetching, plain-text snapshotting, tracking-param stripping + SHA256 hard dedup, 48h title Jaccard soft dedup, and SQLite (WAL) state management in deterministic Python.
- **Ultra-low-token scoring**: DeepSeek scores only `pending` items in round-robin batches (up to 80 items/batch), and only enriches/summarizes the final 6–8 displayed items into punchy X hooks, angles, and plain-fact form blurbs (`form_blurb`).
- **Anti-echo-chamber slot diversity**: Candidate pool of 20 uses **11 exploit : 7 explore : 2 random** slots; displayed cards (default 8) preserve proportional diversity (**4 exploit : 3 explore : 1 random**).
- **Closed feedback & X engagement loop**:
  - Unselected cards are treated as **neutral skips** (zero penalty).
  - Explicit mute (`feedback.py "#104 mute <reason>"` / `#104 别推 原因`) penalizes the source/category and writes a structured mute rule into `taste.md` for future DeepSeek scoring.
  - Nightly X post sync (`x_sync.py`) feeds real X engagement back into ranking, while `daily_report.py --json` summarizes the daily funnel and distills preference rules from your high-performing organic X posts.
- **Security & anti-hallucination**: No API keys in the repo (`DEEPSEEK_API_KEY` is read strictly from environment variables); untrusted feed content is XML-escaped; LLMs are forbidden from outputting URLs—every link is strictly backfilled from SQLite by `article_id`.

### Pairing with Grok Bot & Deployment Options

- **Radar (this repo)**: Handles fetching, dedup, DeepSeek scoring, freshness-tiered decay (`news` 7d / `evergreen` 30d), feedback/X-outcome weighting, and structured JSON output (`run.py --json`, `feedback.py`, `x_sync.py`, `daily_report.py --json`).
- **Grok Bot**: Pushes daily inspiration cards + multi-select forms, performs deep-dive background research with 3 human-toned X opening angles when you pick items, handles mute commands, and syncs your X timeline nightly for review reports (see [`BOT.md`](./BOT.md) & [`AGENT.md`](./AGENT.md)).

**Two ways to deploy**:
1. **Grok Bot Cloud Machine (Recommended, zero ops)**: Point your Grok Bot to this repo—it automatically clones and deploys into `/workspace/x-news-radar` with its own `.venv` and scheduled routines.
2. **Your Own VPS / Local Machine**: Runs cleanly as a lightweight single-process Python tool on any Linux/macOS VPS (ideal if you also run a local RSSHub instance).

> **Get the companion Grok Bot**:
> - Reach out to **[@luoxiao42](https://x.com/luoxiao42)** on X to claim the pre-configured Grok Bot;
> - Or self-configure directly using [`BOT.md`](./BOT.md) in this repository.

### Quick Start

```bash
git clone https://github.com/luoxiaomac/x-news-radar.git
cd x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Key-free dry run (mock LLM)
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch --json

# Live run with DeepSeek
export DEEPSEEK_API_KEY="your-deepseek-api-key"
.venv/bin/python3 run.py --json

# Run full unit test suite (92 tests)
.venv/bin/python3 -m unittest discover -s tests -v
```

---

## License

[MIT](./LICENSE)
