# 《阿浩的AI日报》Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将桌面现有仓库 `c:\Users\win11\Desktop\ai-wool-daily-main` 原地改造为纯 Python 零第三方依赖的《阿浩的AI日报》自动化系统，每天北京时间 20:00 并发抓取多源 AI 资讯与 GitHub 今日热榜（含 README 摘要），直连 DeepSeek API 生成 10 条左右大白话中等总结并精准回填真实原始链接，通过 PushPlus 以手机微信卡片 HTML 推送并自动归档去重。

**Architecture:** 系统拆分为五个职责单一的 Python 标准库模块：共享工具与状态层（`scripts/common.py` + `sources.json`）、多源 AI 资讯抓取器（`scripts/fetch_news.py`）、GitHub 热榜与 README 抓取器（`scripts/fetch_trending.py`）、DeepSeek 官方 API 编排与防幻觉回填器（`scripts/generate_daily.py` + `prompt.template.md`）、微信卡片渲染推送与状态更新器（`scripts/push_wechat.py` + `scripts/update_state.py`），由纯 Python 版 `.github/workflows/daily.yml` 每日 20:00（UTC 12:00）自动串联执行。

**Architecture Diagram:**

```mermaid
graph TD
    subgraph "配置与状态"
        CFG[sources.json]
        TPL[prompt.template.md]
        STATE[state/seen.json]
    end
    subgraph "抓取层"
        COM[scripts/common.py]
        FN[scripts/fetch_news.py]
        FT[scripts/fetch_trending.py]
    end
    subgraph "生成与推送层"
        GEN[scripts/generate_daily.py]
        PUSH[scripts/push_wechat.py]
        UPD[scripts/update_state.py]
    end
    subgraph "云端调度"
        WF[.github/workflows/daily.yml]
    end

    CFG --> FN
    CFG --> FT
    STATE --> FN
    STATE --> FT
    COM --> FN
    COM --> FT
    COM --> GEN
    COM --> PUSH
    COM --> UPD
    FN -->|candidates_news.json| GEN
    FT -->|candidates_trending.json| GEN
    TPL --> GEN
    GEN -->|briefings/YYYY-MM-DD.json & .md| PUSH
    GEN -->|briefings/YYYY-MM-DD.json| UPD
    UPD --> STATE
    WF --> FN
    WF --> FT
    WF --> GEN
    WF --> PUSH
    WF --> UPD
```

**Tech Stack:** Python 3.11+（仅标准库：`urllib.request`, `xml.etree.ElementTree`, `html.parser`, `concurrent.futures`, `json`, `unittest`）、DeepSeek Chat Completions API、PushPlus HTML 推送接口、GitHub Actions（`ubuntu-latest`）。

**Spec:** [2026-11-26-ahao-ai-daily-design.md](file:///c:/Users/win11/Desktop/ai-wool-daily-main/docs/superpowers/specs/2026-11-26-ahao-ai-daily-design.md)

## Global Constraints

- 原地改造目标目录为 `c:\Users\win11\Desktop\ai-wool-daily-main`（当前无 `.git` 目录，不强制执行 git commit，保留原有 `briefings/` 历史旧文件）。
- 仅使用 Python 3 标准库，不引入第三方 `pip` 依赖，不安装 Node.js 或 `@deepseek-ai/dsh`。
- 仅复用两个现有 GitHub Secrets：`DEEPSEEK_API_KEY` 和 `PUSHPLUS_TOKEN`。
- 定时触发时间为北京时间每日 `20:00`（`cron: "0 12 * * *"`），同时支持手动 `workflow_dispatch` 与 `dry_run` 开关。
- 日报名称为 `阿浩的AI日报`，PushPlus 标题格式 `阿浩的AI日报 · M月D日`，总条数默认 `10` 条（默认 AI 前沿动态 `6` 条 + GitHub 今日热榜 `4` 条，正常范围 `8-12` 条，极端降级时单板块最低 `2` 条、整体最低 `4` 条）。
- 所有最终输出的 URL 与 GitHub 元数据（仓库名、语言、总星数、今日涨星）必须由 Python 按候选 ID 回填，严禁采用模型自由生成的 URL。
- 全部单元测试使用标准库 `python -m unittest discover -s tests -v` 执行通过。

## Review Focus

1. **旧版 `state/seen.json` 平滑升级**：目录中已存在旧羊毛版 `state/seen.json`（含 `items` 键而非 `schema_version: 2`），读取和更新时不得崩溃，应安全迁移并兼容空文件或损坏 JSON（覆盖于 Task 1 & Task 5）。
2. **橘鸦 `juya_issue` 页面结构变化或外链缺失**：若橘鸦某期详情页无法拆出 `<li id="overview-item-...">` 条目，必须自动降级为 RSS 摘要条目而不令整个抓取流程失败（覆盖于 Task 2）。
3. **DeepSeek 返回非法 ID、重复 ID 或缺失字段**：模型可能编造不在候选池的 `N99`、重复选 `G1` 或省略 `summary`；校验器必须剔除无效项，并在条数不足时带错误原因触发最多 2 次重试（覆盖于 Task 4）。
4. **单板块彻底空缺时的降级推送**：若某天 GitHub Trending 与 Search API 均临时不可用，只要 AI 动态达到最低阈值，日报仍应成功生成并附上温和状态提示，不能误判整日失败（覆盖于 Task 4 & Task 5）。
5. **HTML 特殊字符与超长文本防破坏**：新闻标题、仓库描述或总结中可能包含 `<script>`、`&`、引号或换行符；HTML 渲染必须正确转义，且 `update_state.py` 仅在推送成功后才写入冷却状态（覆盖于 Task 5）。

---

## File Structure

- Create: `sources.json` — AI 资讯源与 GitHub Trending 配置清单
- Create: `scripts/common.py` — HTTP 请求、HTML 清洗、日期解析、URL 标准化、标题指纹与 `seen.json` 读写
- Create: `scripts/fetch_news.py` — 多源 RSS/Atom/橘鸦详情页并发抓取与候选筛选
- Create: `scripts/fetch_trending.py` — GitHub Trending 抓取、7 天去重冷却、README 摘要拉取与 Search API 兜底
- Create: `scripts/generate_daily.py` — DeepSeek API 调用、ID 防幻觉回填、校验重试与 `.json`/`.md` 归档生成
- Create: `scripts/push_wechat.py` — 微信卡片式 HTML 渲染、本地预览生成与 PushPlus 推送
- Modify: `prompt.template.md` — 重写为《阿浩的AI日报》主编选品与大白话 JSON 输出提示词
- Modify: `scripts/update_state.py` — 重写为基于 `briefings/YYYY-MM-DD.json` 的 v2 状态更新器
- Modify: `.github/workflows/daily.yml` — 改造为纯 Python、UTC 12:00 定时、含 `dry_run` 手动开关的工作流
- Modify: `README.md` — 重写为面向纯小白的使用、自定义与 GitHub 覆盖上传指南
- Delete: `.github/workflows/weekly.yml`, `official_sources.json`, `prompt.weekly.md`, `scripts/fetch_candidates.py`, `scripts/render_prompt.py`, `scripts/render_weekly.py`, `scripts/sources.py`, `scripts/clean_brief.py`, `scripts/push-wechat.py`, `state/upstream_cache.json`
- Create: `tests/test_common.py`, `tests/test_fetch_news.py`, `tests/test_fetch_trending.py`, `tests/test_generate_daily.py`, `tests/test_push_and_state.py`

---

### Task 1: 信源配置与共享工具层（`sources.json` & `scripts/common.py`）

**Files:**
- Create: `sources.json`
- Create: `scripts/common.py`
- Test: `tests/test_common.py`

**Interfaces:**
- Produces in `scripts/common.py`:
  - `fetch_text(url: str, timeout: int = 15, retries: int = 2, headers: dict | None = None) -> str`
  - `normalize_url(url: str) -> str`
  - `title_fingerprint(title: str) -> str`
  - `is_similar_title(title: str, existing_titles: list[str], threshold: float = 0.72) -> bool`
  - `strip_html(raw: str, max_len: int = 320) -> str`
  - `parse_pub_date(raw: str) -> datetime | None`（返回 UTC aware `datetime`）
  - `load_seen_state(path: str) -> dict`（永远返回标准 v2 结构：`{"schema_version": 2, "news_items": {}, "trending_repos": {}}`）
  - `save_seen_state(path: str, state: dict) -> None`
  - `load_sources_config(path: str) -> dict`
  - `cn_date_with_weekday(date_str: str) -> str`（如 `"2026年11月26日 · 周四"`）

- [ ] **Step 1: 编写失败测试 `tests/test_common.py`**

覆盖：
- `test_load_seen_migrates_legacy_v1_and_handles_corrupt_json`：验证读取含旧版 `{"items": {...}}` 的 JSON 和损坏文件时均返回合法 v2 结构且不抛异常；
- `test_normalize_url_strips_utm_and_trailing_slash`：验证去除 `utm_*` 查询参数与尾部斜杠；
- `test_strip_html_cleans_tags_entities_and_truncates`：验证剥离 HTML 标签、解码实体并按 `max_len` 截断；
- `test_parse_pub_date_supports_rfc2822_and_iso8601`：验证解析 RSS `Thu, 26 Nov 2026 01:08:42 GMT` 和 Atom `2026-11-26T08:00:00Z`；
- `test_cn_date_with_weekday`：验证 `"2026-11-26"` 返回 `"2026年11月26日 · 周四"`；
- `test_sources_json_valid_and_has_required_sections`：验证 `sources.json` 包含 `news_sources`（≥8 个启用源，含 `juya`）和 `github_trending` 配置块。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests/test_common.py -v`  
Expected: FAIL (`ModuleNotFoundError: No module named 'common'` 或文件不存在)

- [ ] **Step 3: 创建 `sources.json` 与 `scripts/common.py`**

在 `sources.json` 中写入已实测连通的 10 个 AI/科技源配置：
- `juya`（`type: "juya_issue"`, `url: "https://daily.juya.uk/rss.xml"`, `quota: 10`, `priority: 1`）
- `openai_blog`（`https://openai.com/news/rss.xml`）
- `google_ai`（`https://blog.google/technology/ai/rss/`）
- `hf_blog`（`https://huggingface.co/blog/feed.xml`）
- `theverge_ai`（`https://www.theverge.com/rss/ai-artificial-intelligence/index.xml`）
- `mit_tr`（`https://www.technologyreview.com/feed/`）
- `simonwillison`（`https://simonwillison.net/atom/everything/`）
- `hn_front`（`https://hnrss.org/frontpage`, 带 `ai_keywords_only: true`）
- `qbitai`（`https://www.qbitai.com/feed`）
- `jiqizhixin`（`https://decemberpei.cyou/rssbox/wechat-jiqizhixin.xml`）
- `sspai`（`https://sspai.com/feed`, 带 `ai_keywords_only: true`）
并包含 `github_trending` 配置节（`url`, `max_readme_fetch: 12`, `readme_max_chars: 1000`, `cooldown_days: 7`, `fallback_search: true`）。

在 `scripts/common.py` 中实现上述全部导出函数（`fetch_text` 带指数退避重试与 `User-Agent`，`save_seen_state` 使用临时文件原子替换）。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests/test_common.py -v`  
Expected: OK（全部用例 PASS）

---

### Task 2: 多源 AI 资讯抓取器（`scripts/fetch_news.py`）

**Files:**
- Create: `scripts/fetch_news.py`
- Test: `tests/test_fetch_news.py`

**Interfaces:**
- Consumes: `scripts/common.py`（`fetch_text`, `normalize_url`, `is_similar_title`, `strip_html`, `parse_pub_date`, `load_seen_state`, `load_sources_config`）
- Produces in `scripts/fetch_news.py`:
  - `parse_feed_xml(xml_text: str, source_cfg: dict) -> list[dict]`
  - `parse_juya_issue_html(html_text: str, issue_url: str, pub_dt: datetime | None) -> list[dict]`
  - `select_candidates(raw_items: list[dict], today: date, seen_state: dict, max_total: int = 40) -> tuple[list[dict], dict]`
  - CLI：`python scripts/fetch_news.py --date YYYY-MM-DD --sources sources.json --state state/seen.json --out candidates_news.json --meta-out source_meta.json`
  - 输出 `candidates_news.json` 每项结构：`{"id": "N1", "title": str, "url": str, "source": str, "lang": str, "published_at": str, "summary": str}`

- [ ] **Step 1: 编写失败测试 `tests/test_fetch_news.py`**

覆盖：
- `test_parse_rss2_and_atom_feeds`：同时测试 RSS 2.0（`<item>`）与 Atom（带默认 XML 命名空间 `<entry>`、`<link rel="alternate" href="..."/>`）；
- `test_parse_juya_issue_html_extracts_items_and_primary_links`：用真实橘鸦 HTML 片段（`<li id="overview-item-1">...<a href="https://x.com/...">↗</a>...</li>` + 对应正文锚点 `<h3 id="s9">` 段落）验证拆出多条独立新闻与一手外链；
- `test_juya_issue_fallback_when_html_changed`：当橘鸦页面为空或结构改变无法拆条时，自动回退为 RSS description 条目且不抛异常；
- `test_select_candidates_dedupes_seen_and_balances_sources`：验证 60 天内已发 URL/相似标题被过滤，48 小时窗口不足 15 条时自动放宽至 72 小时，单源不垄断，按 `N1..Nk` 顺序编号；
- `test_ai_keyword_filter_on_general_feeds`：验证 `ai_keywords_only: true` 的源会过滤无关新闻（如非 AI 的手机评测或体育新闻）并保留 AI/LLM/Agent 相关新闻。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests/test_fetch_news.py -v`  
Expected: FAIL (`ModuleNotFoundError: No module named 'fetch_news'`)

- [ ] **Step 3: 实现 `scripts/fetch_news.py`**

使用 `concurrent.futures.ThreadPoolExecutor` 并发拉取所有启用的信源，单源捕获全部异常并记入 `source_meta.json`（含 `ok_sources`, `failed_sources`, `window_hours`, `candidate_count`）；`juya_issue` 源解析最近 1 期（若日期早于 48 小时则忽略）详情页中的 `<li id="overview-item-...">` 并关联对应的正文 `#sN` 段落提取更丰富摘要。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests/test_fetch_news.py -v`  
Expected: OK

---

### Task 3: GitHub 今日热榜与 README 抓取器（`scripts/fetch_trending.py`）

**Files:**
- Create: `scripts/fetch_trending.py`
- Test: `tests/test_fetch_trending.py`

**Interfaces:**
- Consumes: `scripts/common.py`（`fetch_text`, `strip_html`, `load_seen_state`, `load_sources_config`）
- Produces in `scripts/fetch_trending.py`:
  - `parse_trending_html(html_text: str) -> list[dict]`
  - `clean_readme_excerpt(markdown_text: str, max_chars: int = 1000) -> str`
  - `filter_trending_candidates(repos: list[dict], today: date, seen_state: dict, cooldown_days: int = 7) -> list[dict]`
  - `fetch_fallback_github_search(today: date) -> list[dict]`
  - CLI：`python scripts/fetch_trending.py --date YYYY-MM-DD --sources sources.json --state state/seen.json --out candidates_trending.json --meta-out trending_meta.json`
  - 输出 `candidates_trending.json` 每项结构：`{"id": "G1", "repo": str, "url": str, "description": str, "language": str, "total_stars": int, "stars_today": int, "readme_excerpt": str, "recently_featured": bool}`

- [ ] **Step 1: 编写失败测试 `tests/test_fetch_trending.py`**

覆盖：
- `test_parse_trending_html_extracts_repo_metadata`：构造贴近真实 GitHub `<article class="Box-row">` HTML 片段，验证准确提取 `owner/name`、`https://github.com/owner/name`、description、language、`total_stars`（含逗号如 `12,345` -> `12345`）和 `stars_today`（如 `1,204 stars today` -> `1204`）；
- `test_filter_trending_7day_cooldown_and_relaxation`：验证 7 天内已推仓库被过滤，第 8 天允许重新入选；若过滤后少于 6 条，则按距今最久顺序补回并标记 `recently_featured: True`；
- `test_clean_readme_excerpt_removes_badges_images_and_code_blocks`：验证清理 `[![badge](...)]`、`<img>`、围栏代码块并截断至 `max_chars`；
- `test_fallback_search_api_parsing`：Mock GitHub Search API JSON 返回，验证降级模式能输出合法的 `G1..Gm` 结构。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests/test_fetch_trending.py -v`  
Expected: FAIL

- [ ] **Step 3: 实现 `scripts/fetch_trending.py`**

使用标准库解析 `<article class="Box-row">`；通过 `ThreadPoolExecutor` 并发拉取前 `max_readme_fetch` 个候选仓库的 `https://raw.githubusercontent.com/{repo}/HEAD/README.md`（失败自动尝试 `readme.md`，仍失败置空不中断）；当 Trending 主页抓取异常或解析 0 条时自动回退至 `https://api.github.com/search/repositories`（按近 7 天创建/推送 + stars 降序）并在 `trending_meta.json` 标记 `mode: "fallback_search"`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests/test_fetch_trending.py -v`  
Expected: OK

---

### Task 4: DeepSeek API 智能编排与防幻觉校验器（`prompt.template.md` & `scripts/generate_daily.py`）

**Files:**
- Modify: `prompt.template.md`
- Create: `scripts/generate_daily.py`
- Test: `tests/test_generate_daily.py`

**Interfaces:**
- Consumes: `candidates_news.json`, `candidates_trending.json`, `source_meta.json`, `trending_meta.json`, `prompt.template.md`, `scripts/common.py`
- Produces in `scripts/generate_daily.py`:
  - `build_messages(date_str: str, news_candidates: list[dict], trending_candidates: list[dict], seen_state: dict, template_path: str) -> list[dict]`
  - `call_deepseek_api(messages: list[dict], api_key: str, model: str = "deepseek-chat", base_url: str = "https://api.deepseek.com/chat/completions", timeout: int = 120) -> str`
  - `hydrate_and_validate(raw_json_text: str, news_candidates: list[dict], trending_candidates: list[dict], date_str: str, meta: dict) -> tuple[dict | None, list[str]]`
  - `render_markdown(daily_doc: dict) -> str`
  - CLI：`python scripts/generate_daily.py --date YYYY-MM-DD --news candidates_news.json --trending candidates_trending.json --news-meta source_meta.json --trending-meta trending_meta.json --state state/seen.json --out-json briefings/YYYY-MM-DD.json --out-md briefings/YYYY-MM-DD.md`

- [ ] **Step 1: 编写失败测试 `tests/test_generate_daily.py`**

覆盖：
- `test_hydrate_backfills_real_urls_and_ignores_model_urls`：即便模型输出里夹带伪造 `url` 字段或编造了不存在的 `N99` / 重复的 `G1`，`hydrate_and_validate` 必须剔除非法/重复 ID，并强制使用候选池里的真实 `url`、`source`、`repo`、`stars_today`；
- `test_hydrate_validates_summary_length_and_counts`：正常两板块齐备时要求总数 8～12 条且每条 summary 在 45～280 字；
- `test_hydrate_allows_single_section_degraded_mode`：当 `trending_candidates` 为空（单板块彻底失败）时，只要 `ai_news` 达到 ≥4 条，仍校验通过并在 `warnings` 中记录温和降级提示；
- `test_retry_loop_passes_validation_errors_back_to_model`：Mock `call_deepseek_api` 第一次返回无效 JSON、第二次返回合法 JSON，验证自动重试成功并写出 `.json` 和 `.md`；
- `test_render_markdown_format`：验证生成的 Markdown 包含 `# 🗞️ 阿浩的AI日报 ｜ 2026年11月26日`、两大板块标题、编号、总结与真实链接。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests/test_generate_daily.py -v`  
Expected: FAIL

- [ ] **Step 3: 重写 `prompt.template.md` 并实现 `scripts/generate_daily.py`**

`prompt.template.md` 明确规定：
- 主编身份：面向想走在 AI 前沿的普通人（不写代码也能懂）；
- 配额：默认挑 **6 条 AI 前沿动态 + 4 条 GitHub 今日热榜 = 10 条**（允许按素材质量在 5+5 / 7+3 间微调，总量控在 8～10 条）；
- 同事件跨源去重（优先选官方/一手源 ID）；
- 每条写 **3～4 句（90～160 字）中等长度大白话总结**（是什么 + 为啥值得看/爆火 + 和普通人有什么关系/怎么体验），GitHub 硬核项目必须用生活类比讲明白；
- 严格返回 JSON 对象（`intro`, `ai_news`, `github_trending`），只输出候选 `id`，不要自己编造 URL。

`scripts/generate_daily.py` 实现 API 调用、最多 2 次纠错重试、ID 回填、校验及 `.json` / `.md` 落盘。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests/test_generate_daily.py -v`  
Expected: OK

---

### Task 5: 微信精致卡片渲染推送与状态更新（`scripts/push_wechat.py` & `scripts/update_state.py`）

**Files:**
- Create: `scripts/push_wechat.py`
- Modify: `scripts/update_state.py`
- Test: `tests/test_push_and_state.py`

**Interfaces:**
- Consumes: `briefings/YYYY-MM-DD.json`, `scripts/common.py`
- Produces:
  - `scripts/push_wechat.py`：`render_wechat_html(daily_doc: dict) -> str`、`send_pushplus(token: str, title: str, html_content: str) -> dict`、CLI（`--json`, `--title`, `--token`, `--dry-run`, `--preview-out`）
  - `scripts/update_state.py`：`update_seen_from_daily(daily_doc: dict, state: dict) -> dict`、CLI（`--json`, `--state`）

- [ ] **Step 1: 编写失败测试 `tests/test_push_and_state.py`**

覆盖：
- `test_render_wechat_html_escapes_special_chars_and_includes_cards`：构造含 `<script>alert(1)</script>`、`&` 的标题/总结，验证输出 HTML 完成转义无 XSS、包含头部渐变卡片、两大板块标题、所有真实 `href` 链接以及单次温和降级提示（无重复警告）；
- `test_push_wechat_dry_run_writes_preview_without_network`：验证 `--dry-run --preview-out` 不需要 `PUSHPLUS_TOKEN` 也不发网络请求，直接写出完整可浏览 HTML；
- `test_update_state_records_news_and_trending_and_prunes_old`：验证 `news_items` 写入 URL SHA1 键并清理 >60 天记录，`trending_repos` 写入 `owner/repo` 及 `last_date` 并清理 >30 天记录，且兼容从旧版 `state/seen.json` 升级。

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m unittest tests/test_push_and_state.py -v`  
Expected: FAIL

- [ ] **Step 3: 实现 `scripts/push_wechat.py` 并重写 `scripts/update_state.py`**

`render_wechat_html` 使用手机微信内置浏览器高兼容性内联 CSS（375px 宽度友好、浅灰底 `#f5f7fa`、圆角白卡片、深靛蓝头部横幅、标签胶囊、舒展行高 `1.75`、清晰 `查看原文 →` / `访问仓库 →` 链接）。`push_wechat.py` 支持 PushPlus 标题自动拼装 `阿浩的AI日报 · M月D日`。`update_state.py` 读取 `briefings/YYYY-MM-DD.json` 更新 `state/seen.json`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m unittest tests/test_push_and_state.py -v`  
Expected: OK

---

### Task 6: 工作流改造、旧羊毛文件清理、小白指南与端到端实测

**Files:**
- Modify: `.github/workflows/daily.yml`
- Modify: `README.md`
- Delete: `.github/workflows/weekly.yml`, `official_sources.json`, `prompt.weekly.md`, `scripts/fetch_candidates.py`, `scripts/render_prompt.py`, `scripts/render_weekly.py`, `scripts/sources.py`, `scripts/clean_brief.py`, `scripts/push-wechat.py`, `state/upstream_cache.json`

**Interfaces:**
- `.github/workflows/daily.yml` 串联：`fetch_news.py` -> `fetch_trending.py` -> `generate_daily.py` -> `push_wechat.py`（`dry_run == true` 时传 `--dry-run` 且跳过 `update_state.py`）-> `update_state.py` -> 自动 commit & push `briefings/` 与 `state/` -> 上传含 HTML 预览的 Artifact。

- [ ] **Step 1: 改造 `.github/workflows/daily.yml`、清理旧羊毛专属文件并重写 `README.md`**

- 定时改为 `cron: "0 12 * * *"`（UTC 12:00 = 北京时间 20:00）；
- `workflow_dispatch` 增加 `dry_run` 布尔输入（默认 `false`）；
- 移除 Node 24 与 `dsh` 安装，使用 `actions/setup-python@v5`（`python-version: "3.11"`）；
- `README.md` 用纯小白大白话写清：系统架构、每天自动做了什么、如何把本地改好的文件覆盖回 GitHub 仓库、如何手动点一次 `dry_run` 试跑检查效果、以及如何自己增删 `sources.json` 信源。

- [ ] **Step 2: 运行全量单元测试**

Run: `python -m unittest discover -s tests -v`  
Expected: 所有测试套件 100% PASS，无跳过无报错。

- [ ] **Step 3: 执行真实网络端到端抓取与预览验收（不真实推送打扰微信）**

Run:
1. `python scripts/fetch_news.py --date 2026-11-26 --out tmp_news.json --meta-out tmp_news_meta.json`
2. `python scripts/fetch_trending.py --date 2026-11-26 --out tmp_trending.json --meta-out tmp_trending_meta.json`
3. 验证 `tmp_news.json` 真实拉到多源最新候选（含橘鸦单条拆解与海外一手源）且 `tmp_trending.json` 真实拉到当日 GitHub 热榜及 README 摘要；
4. 用真实候选构造完整样本调用 `push_wechat.py --dry-run --preview-out tmp_preview.html` 验证渲染输出合法无错（随后清理临时 `tmp_*` 文件，保持项目目录整洁）。

- [ ] **Step 4: 检查目录整洁与 YAML 语法校验**

确认旧羊毛无用文件已清理、原有 `briefings/` 历史文件完好无损、`.github/workflows/daily.yml` 缩进与结构合法、无遗留临时文件。
