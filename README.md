# 🗞️ 阿浩的AI日报

每天北京时间 **20:00** 由 GitHub Actions 云端自动运行（电脑关机也不影响），从国内外优质 AI 资讯源与 GitHub 今日热榜精选 **10 条左右** 最值得普通人关注的内容，由 **DeepSeek** 用大白话写成中等长度总结并精准附上原始链接，渲染成手机卡片排版后通过 **PushPlus** 推送到微信。

---

## 每天发什么？

一份日报包含两大板块，合计控制在 **10 条左右**，手机上 **3～5 分钟** 即可轻松刷完：

1. **一、AI 前沿动态（默认 6 条）**
   - 聚合 11 个国内外公开信源（含**橘鸦 AI 早报**单期逐条拆解、OpenAI、Google AI、Hugging Face、The Verge AI、MIT Technology Review、Simon Willison、Hacker News AI 精选、量子位、机器之心、少数派 AI 精选）。
   - 自动跨源去重、60 天防重复，优先保留最权威的一手原文链接；单个网站超时或故障会自动跳过，不拖累其它信源。
2. **二、GitHub 今日热榜（默认 4 条）**
   - 自动抓取 `GitHub Trending` 当日热榜，并并发拉取候选项目的 `README` 摘要交由 DeepSeek 深读解读（如遇热榜异常自动回退 GitHub Search API 兜底）。
   - 不管项目偏工具还是偏底层，都会用通俗大白话讲清楚：**它是干嘛的、为什么爆火、普通人能不能用上**。
   - **7 天防刷屏冷却**：同一个热门项目推过一次，7 天内不再重复推送。

### 核心特性
- **纯 Python 标准库零依赖**：无需服务器、无需安装第三方包，云端通常 **1 分钟左右** 跑完，每天仅消耗极少 DeepSeek API 费用（约几分钱）。
- **代码侧防幻觉链接**：DeepSeek 只负责选编号与写大白话总结，最终的**原文链接、来源名、仓库名、编程语言与今日涨星数**全部由 Python 程序按编号精准回填，杜绝 AI 瞎编假链接。

---

## 密钥配置（Secrets）

在仓库的 **Settings → Secrets and variables → Actions → Repository secrets** 中配置以下 2 个密钥即可运行：

| 名称 | 说明 |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek 开放平台 API Key（以 `sk-` 开头，获取地址：https://platform.deepseek.com/api_keys ） |
| `PUSHPLUS_TOKEN` | PushPlus 微信推送 Token（获取地址：https://www.pushplus.plus/ ） |

---

## 手动运行与试跑预览

除了每天北京时间 **20:00** 自动推送外，你随时可以手动触发：

1. 打开仓库顶部 **Actions** → 左侧点击 **Ahao AI Daily** → 右侧点击 **Run workflow**。
2. **试跑模式（`dry_run` 勾选 `true`）**：只生成日报并输出手机卡片预览网页，**不推送到微信、不写入去重记录**。跑完后在页面底部的 **Artifacts** 下载压缩包，打开里面的 `preview-YYYY-MM-DD.html` 即可预览效果。
3. **正式推送（`dry_run` 保持 `false`）**：生成日报、推送到微信，并自动将当日记录归档至 `briefings/` 与 `state/seen.json`。

---

## 日常自定义（无需懂代码，网页直接改）

| 你想调整什么 | 修改哪个文件 | 怎么改 |
|---|---|---|
| 增删或开关某个资讯源 | `sources.json` | 把不想看的源改成 `"enabled": false`，或照着格式新增一个 RSS/Atom 地址 |
| 修改每天推送时间 | `.github/workflows/daily.yml` | 修改 `cron: "0 12 * * *"`（UTC 时间 = 北京时间减 8 小时，如晚上 8 点为 `12`） |
| 调整条数配比或文风 | `prompt.template.md` | 直接修改中文主编规范（如把默认 6+4 改为 5+5） |
| 切换 DeepSeek 模型 | `.github/workflows/daily.yml` | 在 Generate 步骤的 `env:` 里添加 `DEEPSEEK_MODEL: deepseek-reasoner` 等 |

---

## 项目文件结构

| 文件 / 目录 | 作用 |
|---|---|
| `sources.json` | 11 个 AI 资讯源与 GitHub 热榜抓取参数配置 |
| `prompt.template.md` | DeepSeek 主编选品与大白话写作提示词 |
| `scripts/common.py` | 网络请求（含总耗时护栏与安全校验）、日期、去重状态原子读写 |
| `scripts/fetch_news.py` | 并发抓取多源 RSS/Atom 与橘鸦当期拆解，输出 `N1..Nk` 候选 |
| `scripts/fetch_trending.py` | 抓取 GitHub 今日热榜 + README 摘要 + 7 天冷却去重，输出 `G1..Gm` 候选 |
| `scripts/generate_daily.py` | 直连 DeepSeek API、编号防幻觉回填真实链接、自动纠错重试并归档 `.json`/`.md` |
| `scripts/push_wechat.py` | 渲染手机微信卡片 HTML、导出预览并通过 PushPlus 推送 |
| `scripts/update_state.py` | 记录当日已推新闻（保留 60 天）与 GitHub 项目（保留 30 天，7 天内冷却） |
| `.github/workflows/daily.yml` | GitHub Actions 每日北京时间 20:00 定时调度与自动归档工作流 |
| `briefings/` | 每日自动归档的历史日报（`.md` 文本版 + `.json` 结构化数据） |
| `state/seen.json` | 自动维护的跨天去重记录（无需手动编辑） |
| `tests/` | 完整标准库单元测试（运行 `python -m unittest discover -s tests -v`） |

---

## 常见问题

- **为什么晚上 8 点过了几分钟才收到微信？**  
  GitHub Actions 免费定时任务在整点高峰通常有 5～20 分钟正常排队延迟，属于正常现象。
- **某天没收到推送怎么排查？**  
  打开仓库 **Actions** 页面点进当天运行记录即可看到报错步骤；也可下载页面底部的 Artifact 压缩包查看 `source_meta.json` 和 `trending_meta.json` 的抓源明细。
