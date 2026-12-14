# 个人信息雷达 · 代理人说明

这份文件是雷达项目和对应 Grok Bot 的对接说明。Bot 的定位是 **X 情报雷达 & 私人调研编辑部**。雷达程序负责确定性的抓取、去重、打分与排序；Bot 负责选题交互、用户点选后的背景深挖和事实补充、负反馈传导，以及每晚读取用户 X 发帖数据做复盘反哺。分享给别人时的初始化流程以 `BOT.md` 为准（与侧栏人设对齐）。勾选提交后，先给用户简述新闻和 3 个切口，再问是否深挖；深挖时的写稿素材包只交一手事实、争议点、历史对照、配图线索，不写帖子草稿。收到「#编号 写」时同样先标记反馈，再交付写稿素材包。角度和成稿由使用者自己决定。

## 部署在哪里

雷达跑在**助手电脑**（Grok Bot 共享主机）上，源目录是：

```text
/workspace/x-news-radar
```

这是唯一源目录。换一台助手电脑，或把这个 Bot 分享给别人用时，把整个项目拷到同一路径（或改下面这些路径并同步改 Bot 提示词）：

| 用途 | 路径 |
| --- | --- |
| 项目根目录 | `/workspace/x-news-radar` |
| 信源清单 | `sources.json` |
| 运行配置 | `config.yaml` |
| 品味与打分口径 | `taste.md` |
| 勾选表单说明提示词 | `radar/form_blurb.py`（`FORM_BLURB_SYSTEM`） |
| SQLite 新闻库（唯一存储） | `data/radar.db` |
| 简报文本 | `data/briefings/`、`data/last_briefing.txt` |
| Python 环境 | `.venv` |
| 本说明 | `AGENT.md` |
| 机器人提示词（分享初始化） | `BOT.md` |

安装：

```bash
cd /workspace/x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
export DEEPSEEK_API_KEY=...   # 只从环境变量读，禁止写入仓库或配置文件
```

真实打分需要 `DEEPSEEK_API_KEY`。不要把密钥写进 `config.yaml`、`AGENT.md` 或任何提交文件。当前没有「原生算力 / 零 API 成本」模式，不要在说明里写成已经开启。

用户若自行提供 Key，引导其把 `export DEEPSEEK_API_KEY=...` 写到助手电脑的 `~/.secrets/deepseek.env`（权限 600），在聊天里只说「密钥已放好」。禁止把密钥发在聊天框，也禁止读取或打印 `~/.secrets/`。跑分时 source 该文件注入环境即可。

## 分享初始化

对象是把这个 Bot 分享给网友之后，在**对方的助手电脑**上从零安装。主人这台已经跑着扫描雷达的电脑不要走这套流程。

1. Bot 每次动手前静默检查 `/workspace/x-news-radar/run.py`。文件已在：直接进入日常工作流，禁止重新 clone 或清空数据库。文件不在：按 `BOT.md` 自动部署，不必再问要不要装。
2. 仓库地址：`https://github.com/luoxiaomac/x-news-radar`。
3. 安装命令：

```bash
git clone https://github.com/luoxiaomac/x-news-radar /workspace/x-news-radar
cd /workspace/x-news-radar
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

一律用 `.venv/bin/python3`，不要用系统 `python3` 直接跑，也不要往系统 Python 散装 `feedparser` 等包。

4. 用户说「更新雷达」或「拉取仓库」时：在已有 git 目录里 `git pull`，再检查依赖。不要重新 clone，不要覆盖 `data/radar.db`。
5. 分享版默认不安装 RSSHub。没有本机 RSSHub 时，先停用 `cls_telegraph`、`thepaper_fast`、`caixin_hot` 三条。主人这台已装好的环境不要改这三条。
6. 首航前先校准信源和 `taste.md`，再跑 `.venv/bin/python3 run.py --json`。按 `BOT.md`「交付方式：两张勾选卡片」发两张勾选卡片，不要先发带【#编号】的纯文字灵感卡列表；并询问是否建立每天 08:00、15:00、20:00 推卡、每晚 22:30 X 复盘（Asia/Shanghai）的例程。用户同意后再建。

更完整的口令、卡片格式和安全红线见 `BOT.md`。

## 本地 RSSHub

财联社电报、澎湃时事、财新最新文章没有稳定的官方 RSS，由本机 RSSHub 转成订阅。实例只监听 `127.0.0.1:1200`，不对外开放。以后若要分享给别人用，再迁到 LaX。

| 用途 | 路径 |
| --- | --- |
| 源码与构建产物 | `/home/box/rsshub-app/RSSHub`（放在 `/home/box`，避免主机更新清掉 `/workspace` 下的 `dist`） |
| 运行用的 Node 26 | `/home/box/.local/node-v26.14.0` |
| 启动脚本 | `/home/box/rsshub-app/start.sh` |
| 看门狗 | `/home/box/rsshub-app/watchdog.sh`（每 60 秒检查端口，挂了就拉起） |
| 环境变量 | `/home/box/rsshub-app/RSSHub/.env`：`PORT=1200`，`LISTEN_INADDR_ANY=0`，`CACHE_TYPE=memory` |

这台主机目前没有观察到整机休眠；心跳里的短间隔缺口是卡住，不是挂起。进程会在主机被替换或更新后消失，那时需要重新安装，并再跑 `start.sh` 和 `watchdog.sh`。

对应信源：`cls_telegraph`、`thepaper_fast`、`caixin_hot`，地址是 `http://127.0.0.1:1200/...`。

## Bot 去哪里找

1. 先读本文件和 `README.md`，再改代码或信源。
2. 增删 RSS / 网页源：只改 `sources.json`，然后让流水线 `sync_sources`（`python3 run.py` 开头会做）。不要另建第二份新闻库。
3. Reddit 等需要浏览器采集的源：写入同一 `data/radar.db`，通过 `python3 -m radar.reddit_ingest <json>` 入库，而不是单独的文件夹或另一套数据库。
4. 推送给用户的 URL 必须按 `article_id` 从 SQLite 回填，不要使用模型输出的链接。

## 每天怎么跑

建议每天 **08:00、15:00、20:00**（Asia/Shanghai，UTC+8）各跑一轮推卡，结果发到本 Bot 与用户的对话。每晚 **22:30** 另做 X 同步与复盘：读取使用者自己准备好的过去 56 小时发帖表现，写入 `data/x-posts-sync.json`，再跑 `.venv/bin/python3 x_sync.py data/x-posts-sync.json` 与 `.venv/bin/python3 daily_report.py --json`。推卡一轮顺序：

1. **Reddit（云端浏览器）**  
   打开并采集热门帖（标题、原帖 permalink、正文/自述摘要、社区名）：
   - [r/nottheonion](https://www.reddit.com/r/nottheonion/)：比洋葱新闻还离谱的真实奇闻
   - [r/crazyideas](https://www.reddit.com/r/crazyideas/) 与 [r/Showerthoughts](https://www.reddit.com/r/Showerthoughts/)：高密度脑洞与反常识观点
   - [r/boringdystopia](https://www.reddit.com/r/boringdystopia/)：赛博朋克式的荒诞社会切片
   - [r/LocalLLaMA](https://www.reddit.com/r/LocalLLaMA/)：开源大模型权重、量化实测与本地部署一线现场
   - [r/OpenAI](https://www.reddit.com/r/OpenAI/)：OpenAI 新品实测、技巧与真实用户反馈
   按 `radar/reddit_ingest.py` 的 JSON 格式落盘后执行 `python3 -m radar.reddit_ingest <文件>`，写入同一个 `radar.db`。这些源的 `source_type` 是 `reddit`，RSS 抓取会跳过它们，避免把列表页当成订阅、连续失败后被停用。
2. **统一流水线**  
   在项目目录用虚拟环境执行 `.venv/bin/python3 run.py --json`：抓取 `sources.json` 里的 RSS/Atom、去重、DeepSeek 打分、选槽；对展示条目补全文、写摘要并压成 hook/切口卡片。`stdout` 为含 `form_blurb` 的 JSON，日志走 `stderr`。
3. **推送**  
   按 JSON 的 `items` 发两张勾选卡片，覆盖本轮全部条目（格式见下节与 `BOT.md`）。`count` 为 0 时只用一两句话说本轮没有可推的，不要编造新闻。

## 现有功能

- **抓取**：按 `sources.json` 并发拉 RSS/Atom（默认 `max_workers=8`）；单源超时 10 秒；连续失败 5 次自动 `enabled=0`（`sync_sources` 会保留熔断状态，仅在 `feed_url` 变更时重置）。
- **去重**：URL 去掉跟踪参数后做 SHA256 硬去重；标题 Jaccard > 0.65 软去重按轨道分窗——`breaking` 过去 12 小时、`evergreen` 过去 48 小时（`config.yaml` → `dedup.window_hours` / `dedup.breaking_window_hours`），标 `dropped`。
- **打分**：DeepSeek 只对 pending 条目做主观判断（每批最多 80 条，跨源 round-robin；一轮最多 `max_batches` 批）。打分阶段只出角度，不为全部条目写摘要。
- **选条**：每轮最多选 20 条进入候选池。槽位 11 精准（exploit）: 7 跨界（explore）: 2 随机盲盒。软配额，宁缺毋滥，不互相填补。
- **展示**：推送按槽位比例展示最炸裂的 **6～8** 条（如 8 条对应 4 精准 : 3 跨界 : 1 盲盒，`config.yaml` → `notifier.display_max`，默认 8）；其余高分条目留在同一 `radar.db` 的 scored 未推送池当备胎，**不**标 `pushed`。
- **卡片与结构化输出**：对展示条目补全文摘要后，自动压成 hook（≤65 字）+ 切口一句，并生成 `form_blurb`；简报同时写入 `data/last_briefing.txt` 与 `data/last_briefing.json`。支持 `run.py --json`（以及 `--next-batch --json`）直接向 stdout 输出结构化 JSON 供 Bot 消费。Bot 按 `items` 发两张勾选卡片；勾选提交后再给简述和 3 个切口。
- **反馈与动态品味**：`.venv/bin/python3 feedback.py "#编号 用了|好|垃圾|展开|写|滚|别推 [原因]"`。`写` 等同 `用了`，`滚` 等同 `垃圾`，`别推`（别名 `屏蔽`/`不感兴趣`/`mute`）记为 `muted` 并把原因写入 `taste.md` 的 `<!-- RADAR_RULES_START -->` 动态屏蔽区，下一轮 DeepSeek 打分直接生效。
- **X 发帖回流与每日复盘**：复盘时读取使用者自己准备好的过去 56 小时帖子表现，写入 `data/x-posts-sync.json`。没有这份数据时，说明这一轮没有帖子表现可复盘，不要编造互动数字，也不要去扫用户主页充数。有数据时执行 `.venv/bin/python3 x_sync.py data/x-posts-sync.json` 入库 `x_posts` 表（反哺 `ranker.py` 偏好权重），再执行 `.venv/bin/python3 daily_report.py --json` 汇总漏斗与战报，并从非雷达高互动自发帖自动提炼 `[偏好]` 规则写入 `taste.md`。
- **换一批**：`.venv/bin/python3 run.py --next-batch --json`（调试可加 `--mock-llm`）从备胎池再吐最多 6 条同格式卡片，只把本批展示的标为 pushed。Bot 仍发两张勾选卡片覆盖本批全部条目。
- **安全**：模型禁止发明 URL；打分无效 JSON 则该批保持 pending（fail closed）。推送 URL 必须按 `article_id` 从 SQLite 回填，库里没有就丢弃该条。

## 推送格式：两张勾选卡片（第一次播报）

按 `run.py --json` 返回的 `items` 推送（条数由雷达按槽位比例决定，默认 8）。面向用户的第一次播报发两张勾选卡片，不要发带【#编号】的纯文字灵感卡列表。内部 JSON 仍含 hook / cut / form_blurb，供勾选后简述与切口参考；详情见 `BOT.md`「交付方式：两张勾选卡片」。

槽位标签：`🎯精准` = exploit，`🎲跨界` = explore，`🎁盲盒` = random。突发轨道置顶时可能带 `⚡快讯`（`notifier.breaking_pin_max` 默认顶部最多 2 条）。`fact_certainty=low` 标 ❓未证实；Reddit 或正文过薄标 ⚠️单源；不要臆造警示。

### 用户口令（Bot 侧怎么执行）

| 用户说 | 命令 |
| --- | --- |
| `换一批` | `.venv/bin/python3 run.py --next-batch --json`（需要 mock 时加 `--mock-llm`），然后两张勾选卡片 |
| 勾选卡片勾选并提交 | 对勾中编号逐条 `.venv/bin/python3 feedback.py "#编号 好"` → 给用户简述新闻和 3 个切口（序号用 1、2、3）→ 询问是否深挖；深挖时再交付写稿素材包（事实、争议点、历史对照、配图线索；不写帖子草稿） |
| `#108 写` | `.venv/bin/python3 feedback.py "#108 写"`（→ used），然后交付写稿素材包：一手事实与硬数据、反方与争议、历史对照、配图线索，不写帖子草稿 |
| `#108 别推 [原因]` | `.venv/bin/python3 feedback.py "#108 别推 原因"`（→ muted，写入 `taste.md` 动态屏蔽规则） |
| `#108 滚` | `.venv/bin/python3 feedback.py "#108 滚"`（→ garbage） |
| `今日复盘` | 同步 X 数据后执行 `.venv/bin/python3 x_sync.py data/x-posts-sync.json` 与 `.venv/bin/python3 daily_report.py --json` |
| `扫 X 热点` | 按 `BOT.md` 扫过去 2 小时公共突发 → 写入 `data/x_inbox.json` → `run.py --json` → 两张勾选卡片 |

旧命令 `#108 用了|好|垃圾|展开` 仍然有效。

## 打分与排序：哪些在用，哪些只入库

现行公式（以 `config.yaml` 的 `ranker` 为准，不是过期遗留）：

```text
FinalScore = ai_base_score * (0.8 + 0.02 * health_score) * preference_multiplier / ((EffectiveAgeHours + hours_offset) / hours_offset)^recency_exp
```

时效年龄优先取 `published_at` 与 `first_seen_at` 中更早者，并按轨道设最大存活天数 TTL。当前是双轨：`breaking`（突发快讯）与 `evergreen`（常青深度）；`news` 是旧别名，解析时等同 `breaking`。`config.yaml` → `ranker.freshness`：`breaking` 为 `hours_offset=4`、`recency_exp=2.2`、`max_age_days=2`（约 4 小时后大幅衰减）；`evergreen` 为 `hours_offset=168`、`recency_exp=0.35`、`max_age_days=30`；保留的 `news` 档参数（24 / 1.6 / 7 天）仅作兼容。信源优先读 `track`，否则读 `freshness`；都没标时走 `default`（evergreen）。分母做了归一化，刚入库（0 小时）时各档都除以 1，起点相同。展示时 `notifier.breaking_pin_max` 默认顶部最多 2 条 `⚡快讯`。`preference_multiplier` 基于近 90 天 `articles.feedback` 做贝叶斯平滑（范围 `[0.80, 1.25]`，与 `config.yaml` → `ranker.preference` 一致；无反馈时为 `1.0`）。

- `ai_base_score`：DeepSeek 综合分。主通道（exploit / explore）低于 **6.5** 不推；盲盒底线 **6.0**。
- `health_score`：信源健康度（抓取成功加分、失败减分），会进入 FinalScore。
- `HoursSinceSeen`：首次入库后的小时数，越新越高。
- 槽位：`source_tier` 为 S 或 A 的信源视为核心（`is_core`），走 exploit；B 走 explore。这是信源分层，不是模型另做的分类。

DeepSeek 还会产出以下字段，**不是过期算法，但大多数不进入 FinalScore**：

| 字段 | 现在怎么用 |
| --- | --- |
| `dim_counterintuitive` / `dim_mechanism` / `dim_isomorphism` / `dim_obscurity` / `dim_story` | 写入数据库，供以后分析和反馈；**排序不用** |
| `fact_certainty`（high / medium / low） | 入库；**选条时不设门槛** |
| `angle` | 入库；卡片「切口」可回退用它，简报不再单独印「角度：」行 |
| `semantic_duplicate` | **会用**：为 true 时直接 `dropped`，不进入选条 |

代码里没有另一套被替换但仍在跑的旧公式。若要让五个维度或 `fact_certainty` 影响排序，需要改 `radar/ranker.py` 和 `config.yaml`，并同步更新本文件。

品味口径在 `taste.md`：追求反直觉、可核验机制、跨领域同构、小众奇闻；默认拒绝纯情绪、震惊体、无法核验的秘闻。纯行情播报（涨停跌停、指数点位、收益率微变等，只有价格没有事件）打 1 分淘汰；产业异动、异常公告、黑天鹅除外。信源清单里若有快讯/政经源，仍走同一套打分，过线才推。打分时正文快照截到约 800 字，避免 80 条一批撑爆上下文。


## 勾选表单第二行说明（form_blurb）

用途：每次推送（定时、抓新闻、首航、换一批）都改成发两张勾选卡片，把本轮全部条目分进这两张。不要先发带编号的纯文字灵感卡。表单 **选项标题**用 JSON 的 `form_label`（完整事实标题）；**第二行**用 `form_blurb`，把事情讲清楚，供决定要不要点开。内部 `value` 取 `form_value`，可以带 `#编号`，但**不要把 `#864` 这类序号显示给用户**。提示语：`勾几条你感兴趣、想让我挖的`；`multiSelect`。勾选后逐条记 `#编号 好`，先给简述新闻和 3 个切口（序号用 1、2、3），再问是否深挖；深挖时再交付写稿素材包（只补事实，不写帖子草稿）。未勾选的条目中性跳过。

这不是写作切口：不要拿 `angle` / hook / cut 当第二行。源码与提示词在 `radar/form_blurb.py`：

- `FORM_BLURB_SYSTEM` / `FORM_BLURB_USER_PREFIX`：只根据 `title` + `summary`（可参考 `content_snapshot`）写一句中文；一句一事，先谁后动作；不写评论、角度、比喻、号召；禁止「文章以…为例」等元叙事；保留区别性事实（关键数字、反差结果、具体机制）；≤70 字；不要标题/编号前缀。
- `generate_form_blurbs(conn, items, ...)`：给条目填 `form_blurb`；失败则回退到摘要首句或标题；不写入 SQLite。
- 模型仍是 `config.yaml` 的 `deepseek-chat`，配置段 `form_blurb`。

勾选卡片的第二行用 form_blurb，讲清楚发生了什么，不写切口。

## 与其他 Bot 的分工

- 雷达程序：抓取、去重、打分与排序。
- 本 Bot（X 情报雷达 & 私人调研编辑部）：选题交互、勾选后先给 3 个切口再视需要深挖（深挖素材包只补事实，不写帖子草稿）、别推等负反馈、每晚 22:30 的 X 复盘。
- 角度和成稿由使用者自己决定。本 Bot 不代写、不代发成品帖。
- 旧的「新闻雷达」（读 LaX 聚合器、一天多次热点简报）是另一套系统，不应和本项目的 `radar.db` 混用。

## 分享这个 Bot 时

1. 本仓库在 GitHub：`https://github.com/luoxiaomac/x-news-radar`（至少含 `AGENT.md`、`BOT.md`、`README.md`、代码、`sources.json`、`taste.md`、`config.yaml`，不要包含 `.venv` 和带数据的 `data/radar.db`）。分享或更新代码时以这个地址为准，并保持 Bot 侧栏人设里的仓库地址一致。
2. 网友打开这个 Bot 后，由 Bot 自己检查并在对方的助手电脑上 `git clone` 到 `/workspace/x-news-radar`、建虚拟环境、引导配置 DeepSeek Key，然后校准信源并首航。不要让对方手工对着文档装一遍，除非自动安装失败。
3. 例程建在**本 Bot**上（不要建在别的助手上），时区 Asia/Shanghai。推卡：每天 08:00、15:00、20:00（cron `0 8,15,20 * * *`），用 `run.py --json` 出两张勾选卡片。X 同步与复盘：每晚 22:30（cron `30 22 * * *`），写入 `data/x-posts-sync.json` 后跑 `x_sync.py`，再跑 `daily_report.py --json`。初始化结束时先询问，用户同意后再建。
4. 若项目不在 `/workspace/x-news-radar`，先改路径再启用例程。
5. 分享版默认不装 RSSHub；对方若需要财联社/澎湃/财新，再按「本地 RSSHub」在对方的助手电脑上另装一份只监听本机的实例。
