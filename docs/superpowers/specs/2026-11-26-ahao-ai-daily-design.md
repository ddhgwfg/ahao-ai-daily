# 《阿浩的AI日报》系统设计文档

> 日期：2026-11-26  
> 改造目标目录：`c:\Users\win11\Desktop\ai-wool-daily-main`（原地改造，复用现有 GitHub 私有仓库与 Secrets）

---

## 1. 背景与目标（Intent & Why）

阿浩此前在 `ai-wool-daily-main` 仓库中搭建了一套基于 GitHub Actions + DeepSeek + PushPlus 的云端《AI 羊毛日报》，已经跑通自动定时和微信推送链路，但旧项目只关注“免费额度/薅羊毛”，且上游数据停更导致内容零碎、实用感不强。

作为一个**想在 AI 时代走在前沿、不写代码也能看懂的普通人**，阿浩希望将其升级改造为每日推送的 **《阿浩的AI日报》**：
1. 每天晚上 8 点在微信上花 **3～5 分钟** 就能轻松了解当天 AI 领域和普通人相关的重要动态，以及 GitHub 技术世界当下最火的开源项目；
2. 每条内容都用**中等长度的大白话**讲清来龙去脉，不发令人疲惫的超长文章；
3. 每条都附带**真实可点击的权威原始链接**（手机外网畅通），感兴趣时一键直达原文或仓库深挖。

---

## 2. 目标、非目标与反目标（Goals / Non-Goals / Anti-Goals）

### Goals（必须达成）
- **每日定时合并推送**：北京时间每天 **20:00**（UTC 12:00）通过 PushPlus 以精美 HTML 卡片样式推送至微信，支持手动触发与本地 `--dry-run` 预览。
- **篇幅严格可控**：两大板块合并，总数稳定控制在 **10 条左右**（默认：**AI 前沿动态 6 条 + GitHub 今日热榜 4 条**，正常可接受范围 8～12 条）。
- **大白话中等总结**：每条包含简洁易懂的中文标题 + **3～4 句（约 90～160 字）大白话总结**（讲清“是什么、为什么值得关注/爆火、和普通人有什么关系或能否上手”）+ 真实原始链接。
- **板块一：多源 AI 前沿精选**：聚合橘鸦 AI 早报官方 RSS 与一批国内外实测稳定可用的高质量科技/AI 源，由 DeepSeek 跨源去重、筛选和通俗化改写；优先保留最权威的一手原文链接。
- **板块二：GitHub 今日热榜解读**：抓取 GitHub Trending 每日榜单，并补充读取候选项目 README 摘要，由 DeepSeek 从全榜精选最具代表性的 4 条（AI 与出圈工具优先），对硬核技术项目采用打比方的大白话解读。
- **高可用与零幻觉链接**：单源失败自动隔离跳过；所有输出链接必须由程序根据候选 ID 回填原始抓取 URL，**禁止大模型自由拼接或编造 URL**。
- **原地平滑改造**：直接改造 `ai-wool-daily-main`，复用现有 `DEEPSEEK_API_KEY` 与 `PUSHPLUS_TOKEN`，停用旧版羊毛周报，并给出面向纯小白的 GitHub 更新上传指南。

### Non-Goals（明确不做）
- 不再保留“薅免费额度羊毛”的固定板块及周日羊毛周报（`weekly.yml` 移除）。
- 不搭建独立 Web 后台、数据库或付费服务器；全程保持 GitHub Actions 零服务器成本运行。
- 不接入需要复杂登录鉴权、反爬极重且极易失效的私有抓取渠道（如微信客户端模拟登录）。
- 不做多用户订阅管理或交互式微信聊天机器人。

### Anti-Goals（绝对避免的失败形态）
- **超长文章轰炸**：哪怕原始资讯很长或橘鸦当天有 20 条新闻，也绝不整篇照搬塞给微信，避免手机阅读疲劳。
- **AI 幻觉链接 / 编造数据**：绝不允许模型把 A 新闻的链接安到 B 新闻上，或瞎编今日涨星数。
- **单一上游停更导致全线变水**：绝不再依赖单一民间 JSON 源，确保任何 1～2 个信源失效时日报内容依旧新鲜充实。
- **黑话堆砌看不懂**：GitHub 热榜绝不能只翻译英文简介敷衍了事，必须说清楚普通人能听懂的价值与场景。

---

## 3. 约束与现有环境（Constraints）

1. **运行平台**：GitHub Actions（`ubuntu-latest`），免费额度运行；定时 `cron: "0 12 * * *"`（UTC 12:00 = 北京时间 20:00，容忍 GitHub Actions 固有的 5～20 分钟调度抖动）。
2. **复用密钥**：仅使用现有仓库已配置的两个 Secrets：
   - `DEEPSEEK_API_KEY`（直连 DeepSeek 官方 OpenAI 兼容接口 `https://api.deepseek.com/chat/completions`）
   - `PUSHPLUS_TOKEN`（推送至 `https://www.pushplus.plus/send`）
3. **技术栈约束**：**纯 Python 3（优先标准库 `urllib` / `xml.etree.ElementTree` / `html.parser` / `concurrent.futures` / `json`）**，彻底移除旧项目中的 Node 24 与测试版 `@deepseek-ai/dsh@0.2.2-rc.3`，确保零复杂依赖、执行时间控制在 1～2 分钟内。
4. **本地目录现状**：桌面目录 `c:\Users\win11\Desktop\ai-wool-daily-main` 为无 `.git` 的解压目录。改造时保留 `briefings/` 下的历史旧日报文件不被误删，并保持 `state/seen.json` 兼容升级。
5. **网络前提**：用户手机随时可访问外网，且 GitHub Actions 位于海外机房，海外一手官方 RSS 与 GitHub 页面均可高速直连。

---

## 4. 方案对比与最终选型（Approaches）

我们评估了三种落地方案，并已由用户拍板选择 **方案 A**：

| 方案 | 核心思路 | 优点 | 取舍 / 风险 | 结果 |
|---|---|---|---|---|
| **方案 A（已选定）** | **纯 Python 轻量直连 DeepSeek API + 多源 RSS & GitHub 热榜（含 README 摘要）**，吸收 `YeeKal/ai-daily` 与 `juya-daily` 精华 | 最稳定（不依赖测试版 CLI）、1 分钟内跑完、成本极低（每天几分钱）、链接 100% 真实防幻觉、小白易维护 | 不做漫无目的的实时全网搜索，依靠精选高质信源池 | **✅ 用户选定** |
| 方案 B | 沿用旧项目 Node 24 + `@deepseek-ai/dsh` 联网代理模式 | AI 可顺手打开原网页补读正文 | 依赖 rc 测试版 CLI，耗时 5～15 分钟，Token 消耗高，反爬或格式抖动易失败 | ❌ 放弃 |
| 方案 C | 整套搬运第三方高星开源项目（如 `YeeKal/ai-daily`）并魔改 | 现成生态完整 | 代码体量大、偏向开发者视角、原地套入旧仓库改造成本高、后续调优难 | ❌ 放弃 |

---

## 5. 整体架构与数据流（Architecture & Data Flow）

```mermaid
flowchart TD
    A["sources.json<br/>信源清单与抓取配置"] --> B["fetch_news.py<br/>并发抓取多源 RSS / Atom / 橘鸦当期页"]
    A --> C["fetch_trending.py<br/>抓取 GitHub Trending + 候选 README 摘要"]
    S["state/seen.json<br/>历史去重与冷却状态"] --> B
    S --> C
    B --> D["candidates_news.json<br/>标准化 AI 候选池（含 N1..Nk ID）"]
    C --> E["candidates_trending.json<br/>标准化热榜候选池（含 G1..Gm ID）"]
    D --> F["generate_daily.py<br/>调用 DeepSeek API 结构化精选与改写"]
    E --> F
    P["prompt.template.md<br/>主编选品与大白话写作规范"] --> F
    F --> G["ID 回填真实 URL 与元数据<br/>校验条数/字段/去重"]
    G --> H["briefings/YYYY-MM-DD.md<br/>+ briefings/YYYY-MM-DD.json"]
    H --> I["push_wechat.py<br/>渲染微信精致卡片 HTML 并通过 PushPlus 推送"]
    H --> J["update_state.py<br/>写回 state/seen.json"]
    J --> K["GitHub Actions 自动归档 commit & push"]
```

---

## 6. 核心模块与接口契约（Module Specifications）

### 6.1 信源配置：`sources.json`
集中管理所有数据源，小白可直接编辑 JSON 增删或开关某个信源（无需改代码）。初始内置已实测 200 OK 的高质量源：

1. **综合精选参考源（高权重）**
   - `juya`：橘鸦 AI 早报 RSS（`https://daily.juya.uk/rss.xml`），类型为 `juya_issue`：先读最新 1～2 期 RSS 条目，再抓取其 `https://daily.juya.uk/issues/YYYY-MM-DD/` 详情页，拆解出单期内的多条独立新闻及其真实原始外链（若页面解析失败，自动降级为解析 RSS description）。
2. **海外一手权威 AI / 科技源（优先一手链接）**
   - `openai_blog`：`https://openai.com/news/rss.xml`
   - `hf_blog`：`https://huggingface.co/blog/feed.xml`
   - `theverge_ai`：`https://www.theverge.com/rss/ai-artificial-intelligence/index.xml`
   - `hn_front`：`https://hnrss.org/frontpage`（仅保留 AI / 大模型 / 热门科技相关候选，由脚本关键词初筛 + 模型精选）
   - `simonwillison` / `google_ai` 等可扩展公开 Atom/RSS 源（实现阶段实测连通后按需纳入 1～2 个，保证总池 8～10 个活跃源）。
3. **国内优质中文科技 / AI 源**
   - `qbitai`（量子位）：`https://www.qbitai.com/feed`
   - `jiqizhixin`（机器之心）：`https://decemberpei.cyou/rssbox/wechat-jiqizhixin.xml`
   - `sspai`（少数派）：`https://sspai.com/feed`（偏普通人效率工具与 AI 玩法）
4. **GitHub 热榜配置**
   - `trending_url`：`https://github.com/trending?since=daily`
   - `max_readme_fetch`：12（只为前 12 个候选仓库抓 README 开头约 1200 字符，控制耗时与 Token）
   - `fallback_github_search`：开启（当 Trending 页面异常或解析为 0 条时，回退到 GitHub REST Search API 拉取近 7 天活跃高星仓库兜底）。

### 6.2 板块一抓取：`scripts/fetch_news.py`
- **输入**：`--date YYYY-MM-DD`、`--sources sources.json`、`--state state/seen.json`
- **逻辑**：
  1. 并发抓取所有 `enabled: true` 的源（单源超时 15 秒，异常捕获隔离并记入 `source_meta.json`）。
  2. 统一兼容 RSS 2.0、Atom（含命名空间）和 `juya_issue` 拆解；清理 HTML 标签与多余空白，提取纯文本摘要（每条截断至 320 字以内）。
  3. **时间窗口**：优先保留发布时间在近 **48 小时** 内的条目（考虑到时差和 RSS 延迟）；若整体候选少于 15 条，自动放宽至 **72 小时**。
  4. **跨天去重**：过滤掉 `state/seen.json` 中 `news_items` 里 60 天内已发过的标准化 URL 或高度相似标题。
  5. **均衡抽样**：避免单个高产源占满候选池，按来源配额均衡输出最多 **40 条** 候选，编号为 `N1` ～ `Nk`。
- **输出**：`candidates_news.json`（含 `id, title, url, source, lang, published_at, summary`）与 `source_meta.json`（记录成功源数、失败源列表、降级标记）。

### 6.3 板块二抓取：`scripts/fetch_trending.py`
- **输入**：`--date YYYY-MM-DD`、`--sources sources.json`、`--state state/seen.json`
- **逻辑**：
  1. 抓取 `https://github.com/trending?since=daily`，使用 Python 标准库 `html.parser` 解析每个 `<article class="Box-row">`，提取：`repo`（`owner/name`）、`url`、`description`、`language`、`total_stars`、`stars_today`。
  2. **7 天冷却去重**：读取 `state/seen.json` 中 `trending_repos`，过滤掉近 **7 天内** 已经推送过的同仓库（超过 7 天再次爆火可重新入选）；若过滤后不足 6 条，放宽保留冷却期最久的作为备选并标明 `recently_featured: true` 供模型最后考虑。
  3. **README 深读增强**：并发拉取前 12 个候选仓库的 `https://raw.githubusercontent.com/{repo}/HEAD/README.md`（若 404 则跳过，不影响主流程），剥离图片/徽章/代码块噪音后截取前 1000 字符作为 `readme_excerpt`。
  4. 编号为 `G1` ～ `Gm`，输出 `candidates_trending.json` 及状态统计。

### 6.4 智能编排与防幻觉回填：`scripts/generate_daily.py`
- **调用方式**：使用 Python 标准库 `urllib.request` 直接 POST 至 DeepSeek 官方 API：
  - URL：`DEEPSEEK_BASE_URL`（默认 `https://api.deepseek.com/chat/completions`）
  - Model：`DEEPSEEK_MODEL`（默认 `deepseek-chat`）
  - 请求体开启 `response_format: {"type": "json_object"}`，`temperature: 0.3`。
- **主编指令 (`prompt.template.md`) 核心要求**：
  - 读者画像：想在 AI 时代走在前沿、不写代码也能秒懂的普通人；
  - 选品配额：**AI 前沿动态 6 条 + GitHub 今日热榜 4 条 = 10 条**（若某板块候选不足，可微调为 5+5 或 7+3，保持总数 8～10 条）；
  - 跨源合并：同一件新闻如果多个源都报道了，只挑信息最全/最权威一手来源的那个 `id`，绝不重复入选；
  - 文风规范：
    - 标题：简明有信息量的中文短标题（≤24 字）；
    - 总结：3～4 句中等长度大白话（90～160 字），必须说清“发生了什么/它是干嘛的”+“为什么值得看/为什么爆火”+“和普通人有什么关系/能不能直接体验”；
    - 遇到专业词顺手括号解释，GitHub 硬核项目善用生活化类比；
  - **严格输出 JSON 结构**：
    ```json
    {
      "intro": "一句话导语（≤40字，概括今日最值得看的两大看点）",
      "ai_news": [
        {"id": "N3", "title": "...", "facts": "...", "takeaway": "...", "tag": "新模型/产品/行业/开源/工具/研究"}
      ],
      "github_trending": [
        {"id": "G1", "title": "...", "facts": "...", "takeaway": "...", "usefulness": "普通人可直接用 / 偏开发者了解趋势"}
      ]
    }
    ```
- **代码侧防幻觉回填与硬校验**：
  1. 校验每个返回 `id` 必须真实存在于当日候选池中，丢弃无效或重复 `id`；
  2. **由 Python 代码直接回填真实的 `url`、`source`（或 `repo`、`language`、`total_stars`、`stars_today`）**，大模型完全无法篡改链接；
  3. 校验标题非空、`facts`（35～240 字）与 `takeaway`（12～90 字）非空且在合理长度、`tag`/`usefulness` 严格落入白名单、条数符合阈值（正常总数 8～12 条；单板块极端降级时最低 2 条，整体最低 4 条）；
  4. 若 API 超时或 JSON 校验不通过，自动重试最多 **2 次**（将失败原因附在纠错提示中发回模型），并记录本次调用消耗的 Token 用量；
  5. 渲染产出两份归档文件：
     - `briefings/YYYY-MM-DD.json`（结构化数据，同时保留 `facts`/`takeaway` 及兼容字段 `summary`，供 HTML 渲染与状态更新复用）
     - `briefings/YYYY-MM-DD.md`（清晰易读的归档 Markdown，方便阿浩在 GitHub 仓库翻阅往期）。

### 6.5 微信卡片渲染与推送：`scripts/push_wechat.py`
- **输入**：`--json briefings/YYYY-MM-DD.json`（同时兼容旧脚本习惯，提供清晰 CLI 参数与 `--dry-run --preview-out preview.html`），并支持 `--alert-title` / `--alert-message` 失败告警模式。
- **视觉排版（参考橘鸦/早茶干净克制的手机卡片风）**：
  - 顶部深蓝/靛青渐变头部卡片：`🗞️ 阿浩的AI日报` + 日期（如 `2026年11月26日 · 周四`）+ 一句话今日导语；
  - 分节标题徽章：`一、AI 前沿动态` 与 `二、GitHub 今日热榜`；
  - 每条独立轻量圆角白卡片（**受 PushPlus 20,000 字符硬上限约束，采用紧凑顶部 `<style>` 样式块，确保满载 12 条控制在 ~10k 字符以内**）：
    - 序号 + 加粗中文标题 + 小标签（如 `新模型` 或 `⭐ 今日 +420 · Python`）；
    - 舒展行高（`line-height: 1.75`，`font-size: 14.5px`）的客观简报正文 `facts` + 另起一行左竖条高亮的 `💡 takeaway` 普通人视角；
    - 底部轻量信息行：来源名 / 仓库名 + 可点击 `查看原文 →` / `访问仓库 →` 链接（同时展示简洁域名或完整地址，防微信部分环境样式异常）；
  - 页脚：当日抓取源健康摘要（仅在有重要信源降级时温和提示，避免重复打印警告的旧 Bug）。
- **推送接口**：沿用 `https://www.pushplus.plus/send`，`template: "html"`，标题格式：`阿浩的AI日报 · M月D日`。

### 6.6 去重与状态管理：`scripts/update_state.py`
- 基于 `briefings/YYYY-MM-DD.json` 直接更新 `state/seen.json`（不再依赖正则解析文本）。
- 状态文件采用平滑升级结构：
  ```json
  {
    "schema_version": 2,
    "news_items": { "<url_sha1>": {"date": "2026-11-26", "title": "...", "url": "..."} },
    "trending_repos": { "owner/repo": {"last_date": "2026-11-26", "title": "...", "count": 1} }
  }
  ```
- 自动清理过期记录：`news_items` 保留最近 60 天，`trending_repos` 保留最近 30 天（判定去重冷却期为 7 天）。若旧版 `state/seen.json` 存在旧的 `items` 字段，首次更新时安全迁移清理，不报错。

### 6.7 自动化工作流与仓库整理
- **`.github/workflows/daily.yml`**：
  - 名称改为 `Ahao AI Daily`；
  - 定时：`cron: "0 12 * * *"`（UTC 12:00 = 北京时间 20:00）；
  - 手动触发 `workflow_dispatch` 支持 `dry_run` 布尔开关（设为 `true` 时生成日报并上传 HTML 预览 Artifact，但不打扰微信，方便随时调优！）；
  - 使用 `actions/setup-python@v5`（Python 3.11），零 Node/npm 依赖；
  - 运行步骤：`fetch_news.py` → `fetch_trending.py` → `generate_daily.py` → `push_wechat.py` → `update_state.py` → `git commit & push` 归档 `briefings/` 和 `state/` → 上传调试 Artifact（含当日 HTML 预览）。
- **旧文件处理**：
  - 删除 `.github/workflows/weekly.yml`（停用周日羊毛周报）；
  - 删除旧羊毛专属文件（`official_sources.json`、`prompt.weekly.md`、`scripts/fetch_candidates.py`、`scripts/render_prompt.py`、`scripts/render_weekly.py`、`scripts/sources.py`、`scripts/clean_brief.py`、`scripts/push-wechat.py`、`state/upstream_cache.json`）；
  - 保留 `briefings/` 中旧的往期 `.md` 文件不动；
  - 重写 `README.md`，用小白大白话写清：每天怎么跑、如何增删信源、如何调条数/时间，以及**如何把本地改好的文件覆盖上传回现有 GitHub 仓库并手动点一次测试**。

---

## 7. 容错与降级策略（Error Handling & Fallbacks）

| 异常场景 | 处理方式 |
|---|---|
| 某个 RSS 源 403/超时/XML 损坏 | 捕获异常记入 `source_meta.json`，继续抓取其余源，不中断任务 |
| 橘鸦详情页改版无法拆条 | 自动降级回退读取橘鸦 RSS 摘要，并依靠其余 7+ 个源补足候选 |
| GitHub Trending 页面临时抓取失败或为空 | 自动重试 2 次；仍失败则回退调用 GitHub Search API（近 7 天活跃高星仓） |
| 单个 GitHub 仓库无 README 或抓超时 | 自动跳过 README，仅用项目 description 供模型解读 |
| DeepSeek 返回非法 JSON / 条数不足 / 无效 ID | 自动带错因重试最多 2 次；若仅一板块完全无内容，另一板块仍照常推送并在文末温和提示 |
| PushPlus 返回非 200 | 明确打印错误码与原因并令步骤失败，触发 GitHub Actions 邮件提醒，同时不提前写入 `seen.json`（方便重跑补发） |

---

## 8. 由我先拍板的默认细节（My Calls）

以下细节在讨论中未逐一展开，我按最贴合你需求的方向先定了合理默认值（你在审批时可随时调整）：
1. **默认条数配比**：**AI 前沿动态 6 条 + GitHub 今日热榜 4 条 = 10 条**（若某天热榜特别炸裂或新闻较少，允许自动浮动到 5+5，总数控制在 8～10 条）。
2. **GitHub 热榜去重冷却期**：同一个热门项目连续霸榜很常见，默认 **7 天内推过一次就不再重复推**，避免连着几天看同一个仓库；超过 7 天若再次爆火可重新上榜。
3. **停用旧羊毛周报**：删除 `.github/workflows/weekly.yml`，防止周日上午继续推送旧版羊毛周报打扰你。
4. **纯 Python 标准库实现**：无需安装第三方 pip 包和 Node.js，最大程度避免云端依赖过期或安装失败。
5. **手动试跑保护**：GitHub Actions 手动运行按钮增加 `dry_run` 选项，以后改提示词或加信源可以先空跑看预览，不用反复轰炸微信。

---

## 9. 留给实施阶段决定的细节（Left to the Builder）
- 具体新增的 1～2 个海外一手 RSS 源最终清单（以实施时现场实测 200 OK 且内容新鲜为准）；
- HTML 卡片的具体色值、圆角与间距微调（以在手机宽度 375px 下清爽易读为准）；
- 单元测试文件组织（如 `tests/` 目录）与具体 Mock 样本构造。
