# 🗞️ 阿浩的AI日报（云端自动版）

每天北京时间 **20:00** 自动运行（电脑关机也不影响），从国内外优质 AI 资讯源与 GitHub 今日热榜精选 **10 条左右** 最值得普通人看的内容，由 **DeepSeek** 用大白话写成中等长度总结并精准附上原始链接，最后渲染成清爽的手机卡片排版，通过 **PushPlus** 推送到微信。

---

## 每天发什么？

一份日报由两大板块合并而成，手机上 **3～5 分钟** 就能轻松刷完：

1. **一、AI 前沿动态（默认 6 条）**
   - 聚合 11 个已实测稳定的国内外公开信源（含**橘鸦 AI 早报**单期逐条拆解、OpenAI、Google AI、Hugging Face、The Verge AI、MIT Technology Review、Simon Willison、Hacker News AI、量子位、机器之心、少数派 AI）。
   - 跨源去重，优先保留最权威的一手原文链接；单个网站偶尔抽风会自动跳过，不影响其它源。
2. **二、GitHub 今日热榜（默认 4 条）**
   - 自动抓取 `GitHub Trending` 当日热榜，并并发读取候选项目的 `README` 摘要再交给 DeepSeek 解读（不再只看一句英文简介瞎猜）。
   - 不管项目硬不硬核，都用生活化打比方的大白话讲清：**它是干嘛的、为什么突然爆火、普通人能不能用上**。
   - **7 天防刷屏冷却**：同一个项目推过一次，7 天内不再重复推送。

### 为什么更稳、更省钱？
- **纯 Python 标准库零依赖**：彻底去掉了旧项目慢且不稳定的 Node.js / `dsh` 测试版命令行，在 GitHub 云端 **1 分钟左右** 即可跑完，每天 DeepSeek API 费用只需几分钱。
- **代码侧防幻觉链接**：DeepSeek 只负责选编号和写大白话总结，最终的**原文链接、来源名、仓库名与今日涨星数**全部由 Python 程序按编号精准回填，杜绝 AI 瞎编假链接。

---

## 小白更新指南（覆盖回你原来的 GitHub 仓库）

由于本项目是在你原来的 `ai-wool-daily-main` 上原地改造的，**你之前配好的两个密钥（`DEEPSEEK_API_KEY` 和 `PUSHPLUS_TOKEN`）完全不用动！**

### 第 1 步：把改造后的文件更新到原 GitHub 仓库
你可以用 GitHub Desktop、Git 命令行，或者直接在 GitHub 网页版操作：

1. **需要上传 / 覆盖的文件和文件夹**：
   - `.github/workflows/daily.yml`
   - `.gitignore`
   - `README.md`
   - `sources.json`
   - `prompt.template.md`
   - `scripts/` 目录下的 6 个新文件：`common.py`、`fetch_news.py`、`fetch_trending.py`、`generate_daily.py`、`push_wechat.py`、`update_state.py`
   - `tests/` 目录（可选，自动化单元测试用）
2. **需要从原 GitHub 仓库删除的旧羊毛文件**（尤其是 `weekly.yml`，不删的话周日还会推旧羊毛周报！）：
   - `.github/workflows/weekly.yml`
   - `official_sources.json`
   - `prompt.weekly.md`
   - `scripts/fetch_candidates.py`、`scripts/render_prompt.py`、`scripts/render_weekly.py`、`scripts/sources.py`、`scripts/clean_brief.py`、`scripts/push-wechat.py`
   - `state/upstream_cache.json`
3. **千万不要覆盖的两个文件夹**（保留仓库里的最新记录即可）：
   - `briefings/`（历史存档）
   - `state/`（去重记录，新代码会自动把旧版 `state/seen.json` 平滑升级为新版，无需手动清空）
4. **不要上传本地隐藏目录**：如果你看到 `.git/` 或 `.superpowers/` 文件夹，网页上传时忽略即可。

### 第 2 步：先用“试跑模式”验证效果（推荐）
1. 打开你的 GitHub 仓库网页 → 点击顶部 **Actions** → 左侧选择 **Ahao AI Daily**。
2. 点击右侧 **Run workflow**，勾选 **`dry_run`（试跑模式）**，再点绿色 **Run workflow** 按钮。
3. 等待约 1 分钟跑绿后，点进这次运行记录，拉到页面最底部的 **Artifacts**，下载压缩包并双击打开里面的 `preview-YYYY-MM-DD.html`，就能直接在浏览器里预览手机微信卡片排版！
4. 满意后，再点一次 **Run workflow**（不勾选 `dry_run`），几秒后微信就会收到第一期《阿浩的AI日报》！

---

## 日常自定义（改配置不用懂代码）

| 你想改什么 | 改哪个文件 | 怎么改 |
|---|---|---|
| 增删或暂停某个资讯网站 | `sources.json` | 把不想看的源改成 `"enabled": false`，或照着格式新增一个 `rss`/`atom` 地址 |
| 修改每天推送时间 | `.github/workflows/daily.yml` | 改 `cron: "0 12 * * *"`（注意这里是 UTC 时间，北京时间减 8 小时，如晚上 8 点 = `12`） |
| 调整写作风格、字数或配比 | `prompt.template.md` | 直接修改里面的中文主编要求（如把默认 6+4 改成 5+5） |
| 更换 DeepSeek 模型 | `.github/workflows/daily.yml` | 在 Generate 步骤的 `env:` 里加 `DEEPSEEK_MODEL: deepseek-reasoner` 等 |

---

## 项目文件结构

| 文件 | 作用 |
|---|---|
| `sources.json` | 11 个 AI 资讯源与 GitHub 热榜抓取参数配置 |
| `prompt.template.md` | DeepSeek 主编选品与大白话写作提示词 |
| `scripts/common.py` | 公共网络请求（带重试与安全校验）、日期、去重状态原子读写 |
| `scripts/fetch_news.py` | 并发抓取多源 RSS/Atom 与橘鸦单期拆解，输出 `N1..Nk` 候选 |
| `scripts/fetch_trending.py` | 抓取 GitHub 今日热榜 + 并发拉取 README 摘要 + 7 天冷却去重，输出 `G1..Gm` 候选 |
| `scripts/generate_daily.py` | 直连 DeepSeek 官方 API、编号防幻觉回填真实链接、自动纠错重试并归档 `.json`/`.md` |
| `scripts/push_wechat.py` | 渲染手机微信卡片 HTML、生成本地预览并通过 PushPlus 推送 |
| `scripts/update_state.py` | 记录当日已推新闻（保留 60 天）与 GitHub 项目（保留 30 天，7 天内冷却） |
| `.github/workflows/daily.yml` | GitHub Actions 每天北京时间 20:00 定时调度与归档工作流 |
| `tests/` | 完整标准库单元测试套件（本地运行 `python -m unittest discover -s tests -v`） |

---

## 常见问题

- **为什么晚上 8 点过了几分钟才收到？**  
  GitHub Actions 免费定时任务在整点高峰期通常有 5～20 分钟正常延迟，属于平台特性。
- **如何本地跑测试？**  
  在项目根目录运行：
  ```bash
  python -m unittest discover -s tests -v
  ```
- **想看某天为什么没推或某个源是不是挂了？**  
  打开 GitHub Actions 对应那次运行，下载底部的 Artifact 压缩包，里面的 `source_meta.json` 和 `trending_meta.json` 记录了每个信源的成功/失败明细。
