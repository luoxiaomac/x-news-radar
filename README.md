# x-news-radar

> 为 X（Twitter）内容创作者打造的轻量级个人情报雷达，**专为配合 Grok Bot 使用而设计**：雷达负责低成本抓取、去重、DeepSeek 筛选与排序算法，Grok Bot 负责推卡交互、点选深挖与 X 发帖数据复盘，共同构成 **推卡 → 点选深挖 → 屏蔽进化 → X 互动反哺** 的完整创作闭环。

---

## 为什么做这个项目

X 上最不缺的是二手搬运和通稿，真正稀缺的是**注意力**和**信息差**：
- **0 Token 体力活**：RSS/Atom 并发抓取、纯文本快照、URL 参数清洗 + SHA256 硬去重、48 小时标题 Jaccard 软去重、SQLite 状态机，全部由确定性 Python 完成。
- **极低 Token 主观判断**：DeepSeek 只对 `pending` 条目做批量打分（跨源 round-robin，每批最多 80 条），只给过线并入选展示的 6～8 条补全文、写摘要、生成 X Hook / 切口和客观事实说明（`form_blurb`）。
- **防茧房的槽位机制**：候选池 20 条按 **11 精准（exploit）: 7 跨界（explore）: 2 盲盒（random）** 分配；展示截断（默认 8 条）按比例抽选（**4 精准 : 3 跨界 : 1 盲盒**），宁缺毋滥。
- **越用越懂你的双向闭环**：
  - 未勾选默认**中性跳过**，不惩罚；
  - 明确说 `#编号 别推 [原因]` 直接写入 `taste.md` 动态屏蔽区，下一轮打分从源头过滤；
  - 每晚同步 X 发帖与互动数据（`x_sync.py`），雷达来源的高互动爆款反哺排序权重，非雷达自发高互动帖自动提炼成正向偏好规则（`daily_report.py`）。
- **安全与防幻觉设计**：仓库与配置中绝不存任何 API Key（`DEEPSEEK_API_KEY` 仅从环境变量读取）；输入内容经 XML 转义防 Prompt Injection；模型禁止输出 URL，所有推送链接由 Python 按 `article_id` 从 SQLite 强回填。

---

## 配合 Grok Bot 使用

本项目不是传统 RSS 阅读器，而是 **Grok Bot 的本地 / VPS 情报底座**，两端分工明确：

| 角色 | 负责什么 | 关键文件 / 接口 |
| :--- | :--- | :--- |
| **雷达（本仓库）** | 并发抓 RSS、硬/软去重、DeepSeek 低成本打分、时效衰减与偏好排序、SQLite 状态存储、动态品味规则维护 | `run.py --json`、`feedback.py`、`x_sync.py`、`daily_report.py --json` |
| **Grok Bot** | 定时推灵感卡片 + 勾选表单、用户勾选后联网深挖背景并给出 3 种 X 开头切口、接收 `#编号 别推` 反馈、每晚读取用户 X 主页互动数据并生成运营复盘日报 | [`BOT.md`](./BOT.md)（人设提示词）、[`AGENT.md`](./AGENT.md)（技术对接说明） |

### 3 步接入 Grok Bot

1. **配置 Bot 人设**：将仓库中的 [`BOT.md`](./BOT.md) 设为 Grok Bot 的系统提示词（Bot 首次运行会自动检测并把本仓库部署到 `/workspace/x-news-radar`）。
2. **注入 DeepSeek Key**：在 Bot 主机或你的 VPS 上将 `export DEEPSEEK_API_KEY=...` 写入 `~/.secrets/deepseek.env`（权限 `600`，不要写进仓库或聊天框）。
3. **开启定时例程**：在 Grok Bot 中开启每日推卡（如 `08:00 / 15:00 / 20:00`）与每日复盘（如 `22:30`）例程即可全自动运行。

> 也可以不接 Bot、纯命令行本地独立运行（见下方「快速开始」）。

---

## 工作流一览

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
        ├── 勾选想挖 ──▶ feedback.py "#编号 好/写" + Bot 深挖素材包与 3 种切口
        ├── 未勾选   ──▶ 中性跳过，零惩罚
        ├── 明确屏蔽 ──▶ feedback.py "#编号 别推 原因" ──▶ 写入 taste.md 动态屏蔽规则
        └── 每晚复盘 ──▶ x_sync.py 同步 X 互动 + daily_report.py --json 进化品味
```

---

## 快速开始

### 1. 安装依赖

```bash
git clone https://github.com/luoxiaomac/x-news-radar.git
cd x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 2. 无 Key 本地试跑（Mock 模式）

不需要 API Key，直接体验完整流水线与 JSON 输出：

```bash
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch
# 或输出结构化 JSON（日志走 stderr，stdout 为纯 JSON）
.venv/bin/python3 run.py --mock-llm --seed-fixtures --skip-fetch --json
```

### 3. 真实运行（DeepSeek 打分）

```bash
export DEEPSEEK_API_KEY="your-deepseek-api-key"   # 切勿写入代码或配置文件
.venv/bin/python3 run.py                          # 文本简报 + 写入 data/last_briefing.json
.venv/bin/python3 run.py --json                   # 结构化 JSON 输出，适合 Bot 直接消费
.venv/bin/python3 run.py --next-batch --json      # 换一批（从未推送备胎池再取最多 6 条）
```

> 数据库默认生成在 `./data/radar.db`（WAL 模式）。若本机未部署 RSSHub，`sources.json` 中指向 `http://127.0.0.1:1200/...` 的财联社、澎湃、财新会在连续失败 5 次后自动熔断停用（不会中断主流程）。

---

## 核心命令速查

| 场景 | 命令 |
| :--- | :--- |
| 抓取 + 打分 + 推送（Bot 推荐） | `.venv/bin/python3 run.py --json` |
| 换一批（备胎池再取最多 6 条） | `.venv/bin/python3 run.py --next-batch --json` |
| 记录正向反馈 / 写稿标记 | `.venv/bin/python3 feedback.py "#104 好"` / `"#104 写"` |
| 屏蔽同类（写入 `taste.md` 规则） | `.venv/bin/python3 feedback.py "#104 别推 社会猎奇"` |
| 标记噪音 / 展开原文快照 | `.venv/bin/python3 feedback.py "#104 滚"` / `"#104 展开"` |
| 导入浏览器采集的 Reddit 帖子 | `.venv/bin/python3 -m radar.reddit_ingest posts.json` |
| 同步 X 发帖与互动数据 | `.venv/bin/python3 x_sync.py data/x-posts-sync.json` |
| 生成每日复盘与自发帖品味进化 | `.venv/bin/python3 daily_report.py --json` |

---

## 排序与时效公式

```text
FinalScore = ai_base_score * (0.8 + 0.02 * health_score) * preference_multiplier
             / ((EffectiveAgeHours + hours_offset) / hours_offset)^recency_exp
```

- **真实发布时间 + 最大存活天数 TTL**：优先取 `published_at` 与 `first_seen_at` 中更早者，避免旧文重新入库拿到满分新鲜度；超龄库存自动过滤（`news` 7 天、`evergreen` 30 天）。
- **归一化分档衰减**：0 小时起点相同；`news` 档（`offset=24h, exp=1.6`）两三天快速衰减，`evergreen` 档（`offset=168h, exp=0.35`）一周内缓慢衰减。
- **有界偏好乘数（`[0.80, 1.25]`）**：综合近 90 天 `used / good / garbage / muted` 反馈与雷达来源 X 高互动表现（`x_posts`）做贝叶斯平滑，冷启动为 `1.0`，温和贴合习惯且不破坏探索多样性。

---

## 项目结构

```text
x-news-radar/
├── run.py                    # 主流水线入口（支持 --json / --next-batch / --mock-llm）
├── feedback.py               # 反馈记录与 taste.md 滚动样本 / 动态屏蔽规则维护
├── x_sync.py                 # X 发帖与互动数据同步（写入 SQLite x_posts 表）
├── daily_report.py           # 每日漏斗复盘、X 战报与自发高互动帖品味自动提炼
├── config.yaml               # 抓取并发、衰减参数、槽位与偏好乘数配置（不含密钥）
├── sources.json              # 跨语言信源清单（含 source_tier 与 freshness 标签）
├── taste.md                  # DeepSeek 打分品味档案 + 动态偏好/屏蔽规则区
├── AGENT.md / BOT.md         # 机器人对接说明与人设工作流文档
├── radar/                    # 核心模块（db / fetcher / dedup / analyzer / ranker / cards / form_blurb / notifier / summarizer / reddit_ingest）
└── tests/                    # 单元测试套件（92 项测试）
```

---

## 安全与隐私说明

- **零密钥入库**：`DEEPSEEK_API_KEY` 仅在运行时从环境变量读取，绝不写入 `config.yaml` 或日志。建议在本机/VPS 上存放在权限 `600` 的独立文件（如 `~/.secrets/deepseek.env`）中按需 `source`。
- **本地数据隔离**：`.gitignore` 默认忽略 `.env`、`data/*.db*`、`data/briefings/`、`data/last_briefing.*` 与 `data/x-posts-sync.json`。
- **与 Bot 联动**：完整部署、定时例程（08:00 / 15:00 / 20:00 推卡 + 22:30 复盘）及安全红线见 [`AGENT.md`](./AGENT.md) 与 [`BOT.md`](./BOT.md)。

---

## 测试

```bash
.venv/bin/python3 -m unittest discover -s tests -v
```

---

## License

[MIT](./LICENSE)
