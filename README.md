# x-news-radar

轻量级单进程个人长尾信息雷达：为 X 内容创作发掘反直觉事件、冷门研究、跨领域同构与小众奇闻。

确定性 Python 做抓取、归一化、去重与状态机；DeepSeek 只做批量主观判断。候选池每轮最多 20 条（推送展示 6～8 条灵感卡），主通道低于 6.5 不推，槽位 **11 精准 : 7 跨界 : 2 随机盲盒**。

机器人部署、查找路径、每日流程和打分说明见 `AGENT.md`。

## 原则

- **0 Token 体力活**：RSS 抓取、纯文本快照、URL 硬去重、标题 Jaccard 软去重、SQLite 状态。
- **极低 Token 判断**：pending 每批最多 80 条（跨源 round-robin，避免字母序信源占满），连同 `taste.md` 送给 DeepSeek；一轮最多 `max_batches` 批。
- **宁缺毋滥**：主通道 `ai_base_score < 6.5` 不进 exploit/explore；盲盒底线 `>= 6.0`。
- **绝对安全**：仓库与配置里没有 API Key。`DEEPSEEK_API_KEY` 只从环境变量读。模型禁止发明 URL，推送时由 Python 按 `article_id` 从 SQLite 回填 `original_url`。

## 目录

```text
x-news-radar/
├── README.md
├── AGENT.md
├── config.yaml
├── taste.md
├── sources.json
├── run.py
├── feedback.py
├── radar/
│   ├── __init__.py
│   ├── db.py
│   ├── fetcher.py
│   ├── dedup.py
│   ├── analyzer.py
│   ├── ranker.py
│   ├── notifier.py
│   ├── cards.py
│   ├── summarizer.py
│   ├── form_blurb.py
│   └── reddit_ingest.py
└── tests/
```

## 安装

```bash
python3 -m pip install -r requirements.txt
export DEEPSEEK_API_KEY=...   # 真实打分才需要；切勿写入文件
```

## 运行

```bash
# 真实抓取 + DeepSeek
python3 run.py

# 结构化 JSON 输出（含卡片 + 勾选表单 form_blurb，日志走 stderr，适合 Bot 直接解析）
python3 run.py --json

# 不调 API：本地 mock 打分（可加 fixtures，跳过 RSS）
python3 run.py --mock-llm --seed-fixtures --skip-fetch
```

数据库默认 `./data/radar.db`（WAL）。信源连续失败 5 次会 `enabled=0`。单源超时 10 秒。

## 勾选表单第二行说明（form_blurb）

每次推送先发灵感卡片，再跟一张可勾选表单（提示语「勾几条你感兴趣、想让我挖的」）。选项标题用完整事实标题（不向用户显示 `#编号`）；第二行用 DeepSeek 事实说明（`radar/form_blurb.py`），把事情讲清楚，供决定要不要点开。这不是写作切口 / hook / cut。调用：`generate_form_blurbs(conn, items, ...)`，字段名 `form_blurb`。

## 推送格式（极简灵感卡片流）

选条仍最多 20 条进候选池；**实际推送只展示最炸裂的 6～8 条**，其余留在 `radar.db` 未推送池。对展示条目补全文后压成 hook + 切口。

```text
---
【#104 🎯精准】蜂群用电场投票，群体决策看得见。
💡 切口：把电场当基础设施
🔗 https://original-url-from-sqlite
---
```

`original_url` 永远按 `article_id` 从库回填；库中无 URL 的条目直接丢弃。

## 反馈与口令

```bash
# 换一批（备胎池再吐最多 6 条）
python3 run.py --next-batch

python3 feedback.py "#104 用了"
python3 feedback.py "#104 写"    # 同 用了 / used
python3 feedback.py "#104 好"
python3 feedback.py "#104 别推 社会猎奇"  # 标记 muted，并写入 taste.md 动态屏蔽规则
python3 feedback.py "#104 垃圾"
python3 feedback.py "#104 滚"    # 同 垃圾 / garbage
python3 feedback.py "#104 展开"

# 每晚同步 X 发帖互动数据 & 生成复盘日报（含自发高互动帖经验提炼）
python3 x_sync.py data/x-posts-sync.json
python3 daily_report.py --json
```

`用了` / `好` / `垃圾` / `别推` 写入 `articles.feedback`，并滚动写入 `taste.md` 正反例（最多 15 条）；`别推`（别名 `屏蔽` / `不感兴趣` / `mute`）额外把原因写入 `taste.md` 的「动态偏好与屏蔽规则」区块，直接影响下一轮 DeepSeek 打分。`展开` 只记反馈、不加分、不写入样本。`#编号 写` 只把该条标为 used。写稿素材包（含 3 个 X 开头切口）由对话侧 Bot 按 `BOT.md` 交付，本仓库不生成成稿。

## 排序公式

```text
FinalScore = ai_base_score * (0.8 + 0.02 * health_score) * preference_multiplier / ((EffectiveAgeHours + hours_offset) / hours_offset)^recency_exp
```

- 时效年龄优先取 `published_at` 与 `first_seen_at` 中更早者（避免 RSS 吐陈年旧文拿到满分新鲜度），并按档设最大存活天数 TTL（`news` 7 天、`evergreen` 30 天，超龄自动过滤）。
- 时效衰减按信源的 `freshness` 分两档（`sources.json` 里标，`config.yaml` 的 `ranker.freshness` 配参数）：分母做了归一化，刚入库（0 小时）时两档都除以 1，起点相同。news 档 `hours_offset=24`、`recency_exp=1.6`，两三天后明显掉分；evergreen 档 `hours_offset=168`、`recency_exp=0.35`，一周尺度上只缓慢下降。信源没标 freshness 时走 `default`（evergreen）。
- 偏好乘数 `preference_multiplier`：根据近 90 天 SQLite 中的 `feedback`（`used` / `good` / `garbage` / `muted`）以及 `x_posts` 中雷达来源推文的高互动表现按信源与分类做贝叶斯平滑，范围限定在 `[0.80, 1.25]`（冷启动为 `1.0`），轻度贴合用户习惯与 X 实测效果但不破坏探索多样性。

槽位：候选池 exploit 11（`is_core` 且 >= 6.5）/ explore 7（非核心且 >= 6.5）/ random 2（剩余池 >= 6.0），软配额不互相填补；展示截断（默认 8 条 / 换一批 6 条）按槽位比例抽选（例如 8 条对应 4 精准 : 3 跨界 : 1 盲盒），再按总分降序输出。

## 去重

1. URL 硬去重：剥掉 `utm_*` / `ref` / `source` / `fbclid` / `gclid` 后 SHA256，命中 `url_hash` 跳过。
2. 标题软去重：过去 48h Jaccard > 0.65 标 `dropped`。

## 测试

```bash
python3 -m unittest discover -s tests -v
```

覆盖 URL 清洗、Jaccard、JSON 容错、URL 回填、摘要字段迁移、灵感卡片格式、展示上限与备胎池、11:7:2 槽位。

## 信源

`sources.json` 为跨语言信源清单，含 `category` / `source_type` / `source_tier`（S/A/B）/ `freshness`（news / evergreen）。loader 把 `url` 映射为 `feed_url`。`source_tier` 为 S 或 A 的进入 exploit，B 进入 explore。抓取失败不会让进程退出；五次连续失败后自动停用该源。 财联社、澎湃、财新三条走本机 RSSHub（`http://127.0.0.1:1200/...`），部署说明见 `AGENT.md`。
