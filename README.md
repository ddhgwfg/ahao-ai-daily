# AI 羊毛日报（云端版）

每天北京时间 08:30 从公开活动库 + 国内外官方源里找 AI 免费额度/试用，交给 DSH 核验并写成“手把手领法”，再通过 PushPlus 推送到微信。每周日 09:30 额外跑一次“主动发现”。电脑关机也能跑。

日报是**国内外混排**：每天精选最值的 3–5 条；常驻免费政策只推一次，之后只抓新活动、新福利；所有国外活动都必须在“门槛”里写清楚 **🌐 外网** 要求。

上游就算删库或停更，日报也不会报错：会自动回退本地缓存；没有缓存时，直接核验内置的官方源清单。

## 数据从哪来

日常货源来自 [jiuyuan233/wool-gathering](https://github.com/jiuyuan233/wool-gathering)（MIT）：

```
https://raw.githubusercontent.com/jiuyuan233/wool-gathering/main/data/ai/activities.json
```

每次成功拉取后，会把它压缩成日报需要的字段，存到 `state/upstream_cache.json` 并 commit 回仓库。这个缓存就是上游挂掉时的“备胎”。

另外，`official_sources.json` 维护了国内外重点厂商的官方入口和每日搜索关键词：

- 国内：阿里云百炼、腾讯混元、智谱、DeepSeek
- 国外：Google AI Studio、OpenRouter、Groq、GitHub Models、Cloudflare Workers AI、Perplexity、Windsurf、Cursor、v0
- 搜索：新模型免费额度、限时免费、免费 tier 新增权益等 12 条关键词

**不写爬虫**，只是把入口和关键词渲染进提示词，由 DSH 用自带的 `web_fetch` / `web_search` 实时核验。

## 两条死规矩

1. **国内外混排，每天 3–5 条，只抓新的**
   - 常驻免费政策（Gemini/Groq/GitHub Models/Cloudflare/OpenRouter 的长期 free tier、永久免费模型、固定新用户额度）**推过一次就去重**；
   - 只有额度/政策/截止发生实质变化，才允许以“更新”形式再发；
   - 旧活动换个标题、换个链接，不算新活动；
   - `clean_brief.py` 会拿 `state/seen.json` 做二次去重：标题相同/高度相似，或同 URL，直接丢弃；标题带“更新/限时/新模型/新活动/首发/上线/发布/推出/新增”的放行，用来承载新活动。

2. **门槛必须写透**
   - 每条都必须有 `门槛：` 行，并包含 `🌐 外网：需要/不需要/视地区`；
   - 国外活动还要写清账号（国区/外区）、手机号（国内/外区）、绑卡（是否需要外币卡）、实名；
   - 缺 `🌐 外网` 的条目会被 `clean_brief.py` 直接判失败，不会推出去。

## 上游挂了会怎样

`fetch_candidates.py` 有三种模式，**都不会让 workflow 失败**：

| 模式 | 触发条件 | 行为 |
|---|---|---|
| `upstream` | 上游正常 | 正常筛候选，顺带刷新缓存 |
| `cache` | 上游 404/超时/空数据，本地有缓存 | 用缓存筛候选；文末提示“基于本地缓存” |
| `empty` | 上游挂了且没有缓存 | 候选为空；prompt 让 DSH 直接核验官方源，找不到就 `NO_DEALS` |

补充规则：

- 上游超过 3 天没有新条目：`source_meta.json` 标 `stale`，文末提示“数据源已 N 天未更新”；
- 降级模式或候选为 0 时，`clean_brief.py` 把最低条数从 2 降到 1，不硬凑；
- 降级模式下模型一条都没写出来，按 `NO_DEALS` 跳过，不算失败。

## 每天是怎么跑的

1. `fetch_candidates.py` 拉上游 JSON；失败则回退缓存，再失败则留空；
2. 过滤：`status=active`、未过期、未发过、含“免费/试用/额度/送/领”等关键词；
3. 写 `source_meta.json`：模式（upstream/cache/empty）、是否降级、上游最新更新日期、停更天数、候选数；
4. `render_prompt.py` 把候选、国内外官方源、每日搜索关键词、已发记录、数据源状态塞进 `prompt.template.md`；
5. `dsh --profile headless` 先筛后验，只核验可能入选的 8–10 条；国外源按需打开 1–2 个关键页面；挑 3–5 条国内外混排（降级/去重后 1–2 条也发），写 6 行：名称 / 领法 / 门槛 / 截止 / 注意 / 官方链接；
6. `clean_brief.py` 做二次去重、校验条数和 `🌐 外网` 门槛；全部已发过或没有合格羊毛则输出 `NO_DEALS`，跳过推送；降级/停更会在文末加提示；
7. `push-wechat.py` 用 HTML 模板推送（避免 Markdown 把换行折叠）；
8. `update_state.py` 把这次发的 id/URL 记进 `state/seen.json`；
9. 早报、状态、上游缓存 commit 回仓库。

## 官方源怎么用

编辑 `official_sources.json` 即可增删，不需要改代码：

```json
{
  "name": "OpenRouter",
  "region": "外区",
  "network": "需外网",
  "focus": "free 模型、免费额度、限时免费活动",
  "urls": [
    {"label": "免费模型列表", "url": "https://openrouter.ai/models?max_price=0"}
  ]
}
```

- `region` 写“国内”或“外区”；
- `network` 写“国内可直连”或“需外网”，会渲染到提示词里，提醒模型写门槛；
- `focus` 是给模型的提示，不是硬编码权益，避免页面改版后文案过期；
- 只放官方域名；论坛、博客、聚合页不要放进来；
- `search_queries` 是每日 `web_search` 的关键词，按需增删；
- 这些页面由 DSH 在生成时实时打开，不是本地爬虫，所以不需要 Playwright、代理或定时任务。

## 每周是怎么跑的

`.github/workflows/weekly.yml`，周日 09:30：

- `render_weekly.py` 渲染 `prompt.weekly.md`，注入同一份官方源清单和搜索关键词；
- DSH 主动搜索最近 7 天新出现的 AI 免费额度、学生包、创业 credits、国外限时活动；
- 同样 6 行格式，标题「AI 羊毛周报」；
- 同样执行“常驻政策去重”和 `🌐 外网` 门槛校验；
- 发过的 URL 也会写进 `state/seen.json`，日常任务会跳过。

## 部署 / 更新

仓库是私有的，两个 Secrets：

| 名称 | 值 |
|---|---|
| `DEEPSEEK_API_KEY` | platform.deepseek.com 的 API Key |
| `PUSHPLUS_TOKEN` | pushplus.plus 的 token（与早报项目可共用） |

更新代码时，**不要覆盖** `state/` 和 `briefings/`，否则会丢掉去重记录、上游缓存和历史。

## 文件说明

| 文件 | 作用 |
|---|---|
| `prompt.template.md` | 日报的国内外选品、核验、搜索、去重、🌐 门槛、6 行格式 |
| `prompt.weekly.md` | 周报的主动发现规则 |
| `official_sources.json` | 国内外官方入口 + 每日搜索关键词 |
| `scripts/fetch_candidates.py` | 拉上游、回退缓存、过滤、输出候选与数据源状态 |
| `scripts/sources.py` | 读取并渲染官方源清单/搜索关键词（不抓页面） |
| `scripts/render_prompt.py` | 渲染日报指令 |
| `scripts/render_weekly.py` | 渲染周报指令 |
| `scripts/clean_brief.py` | 二次去重、门槛校验、条数校验；`NO_DEALS` 跳过；降级/停更提示 |
| `scripts/push-wechat.py` | PushPlus 推送，默认 HTML 模板 |
| `scripts/update_state.py` | 更新去重状态（日报按 id，官方源补位按 URL） |
| `state/seen.json` | 已发过的活动/URL |
| `state/upstream_cache.json` | 上游 JSON 的本地快照；上游挂了用它兜底 |
| `briefings/` | 历史日报/周报 |

## 定时

- 日报：`cron: "30 0 * * *"`（UTC）= 北京时间 08:30；
- 周报：`cron: "30 1 * * 0"`（UTC）= 北京时间周日 09:30。

GitHub 可能延迟 5–20 分钟。

## 合规与风险

- 只发**官方、可验证、现在还能领**的活动；官方页面打不开就舍弃；
- 不写推荐码/返利链接，不教伪造学生/企业身份，不碰共享账号、代实名、虚拟卡；
- 不收录“中转站/公益站/共享 API Key”，跑路和封号风险太高；
- 上游数据可能有误分类、空字段、过期链接，以官方页面为准；
- 需要外网、外区账号、外币卡、实名、绑卡的，会在“门槛/注意”里写明。

## 常见问题

- **上游删库/停更了怎么办**：先看 `source_meta.json` 的 `mode`。`cache` 表示在用本地快照；`empty` 表示只能靠官方源。两种都不会让任务失败。想彻底独立，再逐步往 `official_sources.json` 加官方入口即可。
- **没有收到**：可能今天没有合格羊毛（`NO_DEALS` 不推送），或模型/推送失败，去 Actions 看日志；
- **文末有“基于本地缓存/官方源”**：上游降级了，本期可能有遗漏；
- **文末有“数据源已 N 天未更新”**：上游还在，但没有新条目，可以跑一次周报补；
- **`ERROR: 条数不足`**：模型没按 6 行格式写，或去重后不足；下载 Artifact 看原始输出；
- **`ERROR: 门槛缺少 🌐 外网`**：模型没按新格式写，重跑一次；连续失败就收紧 prompt；
- **重复推送**：`state/seen.json` 没更新成功，检查 `Update state` 步骤；
- **想改时间/数量**：改 `cron`、prompt 里的 3–5 条和 `--min-items`。
