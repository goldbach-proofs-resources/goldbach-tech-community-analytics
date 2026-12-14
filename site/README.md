# 日报展示站点（GitHub Pages）

`site/build_site.py` 把 `reports/` 里的每日报告组装成一个纯静态站点，由
`.github/workflows/daily.yml` 在每日报告提交后自动构建并发布到 GitHub Pages。

- 首页 `index.html`：最新一期指标、声明任务活跃 Top 5、评论增量较高讨论 Top 5、
  AI 辅助阅读摘要、队列与数据质量、历史日报归档表；
- `reports/YYYY-MM-DD.html`：原样复制的自包含可视化日报；
- `latest.html`：跳转到最新一期日报的固定链接；
- `reports/YYYY-MM-DD.md`、`.json` 与 `daily.csv`：结构化数据（默认只保留最近
  90 期，见下文）；
- 全站无外部请求，只使用标准库，所有社区文本均转义，仅 `https://github.com/`
  链接会变成超链接。

## 本地预览

```powershell
python site/build_site.py --reports reports --output _site
python -m http.server 8000 --directory _site
# 打开 http://localhost:8000/
```

`--data-days N` 控制发布多少期的 `.json` / `.md` 旁路文件（默认 90，`0` 表示全部）。
所有日期的 `.html` 日报都会发布。

## 一次性启用（需要仓库管理员）

1. 在 GitHub 仓库 **Settings → Pages → Build and deployment → Source** 选择
   **GitHub Actions**；或者用 API：

   ```bash
   gh api -X POST repos/goldbach-proofs-resources/goldbach-tech-community-analytics/pages \
     -f build_type=workflow
   ```

2. 把 `site/`、`tests/test_build_site.py` 和 `.github/workflows/daily.yml` 的改动推到 `main`。
3. 手动运行 **Actions → Daily community analytics → Run workflow**：
   - `mode=deploy`：不采集、不调用 AI，只构建并发布现有 `reports/`（适合首次上线）；
   - `mode=daily`：生成/校验报告、提交 `reports/` 并触发 `deploy-pages`；
   - `mode=smoke`（默认）：只在离线构建 `smoke/site` 做校验，不发布。

发布后的地址：

- 首页：<https://goldbach-proofs-resources.github.io/goldbach-tech-community-analytics/>
- 最新一期：<https://goldbach-proofs-resources.github.io/goldbach-tech-community-analytics/latest.html>

## 每日自动更新流程

`analytics` job 在定时运行中生成并提交 `reports/YYYY-MM-DD.*`；同一工作流里的
`deploy-pages` job 随后检出 `main`、运行 `site/build_site.py` 并通过
`actions/deploy-pages` 发布。

> 注意：工作流用内置 `GITHUB_TOKEN` 推送的提交**不会**触发其他 `on: push` 工作流，
> 所以 Pages 部署必须放在 `daily.yml` 内部，而不是单独建一个 `on: push` 工作流。

## 体积与保留策略

- 每天新增约 1 MB HTML + 约 0.9 MB JSON/MD（仅最近 90 期发布到站点）；
- `reports/2026-12-08-full.png`（约 7 MB）不发布到站点；
- GitHub Pages 软限制：站点建议不超过 1 GB、每月带宽 100 GB。按当前体量 HTML
  一年约 365 MB；如长期运行需要更省空间，可调小 `--data-days`，或把旧 HTML 移出站点。

## 可选：自定义域名

如果控制 `goldbach.tech` 的 DNS，例如使用 `analytics.goldbach.tech`：

1. DNS 添加 `CNAME` 记录：`analytics.goldbach.tech` → `goldbach-proofs-resources.github.io`；
2. 仓库 **Settings → Pages → Custom domain** 填入该域名并保存，等待证书签发后勾选
   **Enforce HTTPS**。

## 口径提醒

首页与日报都明确标注：活动量不是研究进展；标题任务 ID 未经任务目录核验；AI 仅辅助阅读，
不确认成果、缺陷、主任务或任务状态。主站始终只读。
