# Goldbach Community Analytics

[![Daily community analytics](https://github.com/goldbach-proofs-resources/goldbach-tech-community-analytics/actions/workflows/daily.yml/badge.svg)](https://github.com/goldbach-proofs-resources/goldbach-tech-community-analytics/actions/workflows/daily.yml)
![Python](https://img.shields.io/badge/Python-3.11%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-stdlib%20only-brightgreen)

对主站 [`CGandGameEngineLearner/goldbach-proofs`](https://github.com/CGandGameEngineLearner/goldbach-proofs) 的 Issues / Discussions 做**按日统计、预算受限的 DeepSeek 辅助机审，并生成自包含 HTML 社区日报**。

核心立场：**活动量不是研究进展；标题任务 ID 不是已验证关联；open Issue 不是天然积压；AI 只做辅助阅读，不确认成果、缺陷、主任务或任务状态。**

> 主站始终只读。本项目不会在主站创建 Issue、Discussion、评论、提交或 PR。

## 最新日报

日报由 GitHub Actions 每天北京时间 04:17 自动生成，质量校验通过后提交到 [`reports/`](reports/README.md)：

| 报告日 | HTML | Markdown | JSON |
| --- | --- | --- | --- |
| 2026-12-09 | [daily-report](reports/2026-12-09.html) | [md](reports/2026-12-09.md) | [json](reports/2026-12-09.json) |
| 2026-12-08 | [daily-report](reports/2026-12-08.html) | [md](reports/2026-12-08.md) | [json](reports/2026-12-08.json) |

生成的 HTML 是自包含单文件（无外部 CSS / JS / 字体请求），双击即可离线阅读。完整长图示例见 [`reports/2026-12-08-full.png`](reports/2026-12-08-full.png)。

![日报桌面预览](examples/frontend-preview.png)

## 快速开始

只需要 **Python 3.11+**，无第三方依赖、无需服务器、无需网络：

```powershell
python goldbach_daily.py demo
```

然后直接打开 [`examples/daily-report.html`](examples/daily-report.html)。`demo` 用本地 SQLite 夹具走完真实统计、持久化和 AI 缓存恢复路径，页面呈现与生产运行一致（状态为 `complete / cached`，无示例水印），同时生成 `report.sample.json`、`daily-report.md` 和 `daily.csv`。

## 日报包含什么

1. **社区活动事实**：非 PR Issue、Discussion、顶层评论、replies、活跃线程和活跃账号；
2. **近 7 日趋势**：原生 SVG 图表和数据表；
3. **声明任务关联活动**：唯一 / 多 / 无 / 畸形标题 ID 分桶，以及 `declared_task_id × 天`；
4. **当前队列**：24h 无非作者响应、open Issue 年龄和停滞复核候选；
5. **评论增量较高讨论**：保留来源与标题，并展示对应 AI 概括；
6. **AI 辅助阅读**：辅助主题、短摘要、风险候选、覆盖率和来源 node ID；AI 概括与长线程摘要支持常用 Markdown 和 LaTeX 数学渲染，内嵌 KaTeX 输出 MathML，仍可离线阅读（[渲染近景](examples/math-preview.png)）；
7. **长线程摘要**：模板支持带引文的阻塞点 / 未决问题；生产 MVP 不用规则伪造，默认空数组；
8. **数据质量**：来源覆盖率、分页完整性、采集区间、报告版本和修订关系。

日报采用 [ProofMesh](https://proofmesh.goldbach.tech/) 的米白／墨绿／金色主题。9 个数据节均可独立折叠；页内导航自动展开目标节，打印时全部展开并在打印后恢复原状态。

详细口径见 [`docs/DATA_DEFINITIONS.md`](docs/DATA_DEFINITIONS.md)，验收清单见 [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md)。

## 生产采集

### 凭据

GraphQL 必须认证，实际运行需要只读 `GITHUB_TOKEN`。建议使用 GitHub App 或 fine-grained PAT，仅授予主站：

- Issues：Read
- Discussions：Read
- Metadata：Read

不要授予主站写权限，也不要把 token 写入仓库或命令历史。

```powershell
$env:GITHUB_TOKEN = '<read-only-token>'
```

### 全量对账

```powershell
python goldbach_daily.py backfill `
  --repo CGandGameEngineLearner/goldbach-proofs `
  --db var/analytics.sqlite3
```

### 采集并生成一天报告

```powershell
python goldbach_daily.py daily `
  --repo CGandGameEngineLearner/goldbach-proofs `
  --date 2026-12-08 `
  --timezone Asia/Shanghai `
  --db var/analytics.sqlite3 `
  --template web/report.template.html `
  --output data
```

当前有意采用**全量对账**，不依赖 `Discussion.updatedAt` 推断嵌套回复完整性。首次生产运行前应先评估评论 / replies 总量、GraphQL points、耗时和限流；分页不是仓库时间点快照。

### 离线重建已有数据

```powershell
python goldbach_daily.py report `
  --date 2026-12-08 `
  --timezone Asia/Shanghai `
  --db var/analytics.sqlite3 `
  --template web/report.template.html `
  --output data
```

`report` 不访问 GitHub，也不发起新的 AI 请求；只读取 SQLite 和精确内容哈希对应的 AI 缓存。

### 输出

| 文件 | 内容 |
| --- | --- |
| `data/daily.csv` | 报告日前 7 天数据 |
| `data/YYYY-MM-DD.json` | 完整结构化切片 |
| `data/YYYY-MM-DD.md` | 纯文本日报 |
| `data/YYYY-MM-DD.html` | 自包含可视化日报 |

`var/` 和 `data/` 默认不入版本控制。空日期也输出零值。

## 可选 DeepSeek 机审

AI 默认禁用。只有在管理员授权把公开内容发送给第三方模型后才启用：

```powershell
$env:DEEPSEEK_API_KEY = '<deepseek-key>'
$env:DEEPSEEK_MODEL = '<model-id>'

python goldbach_daily.py daily `
  --date 2026-12-08 `
  --ai-enabled `
  --ai-token-budget 2000000 `
  --ai-call-budget 5000
```

- 按线程 × 天聚合，内容哈希 + 模型 + prompt 版本缓存；
- prompt v2 起，日常与分块合并摘要均要求简洁 Markdown，数学用 `$...$` 或 `$$...$$` 包裹，JSON 反斜杠正确转义且不输出 HTML；
- 疑似 secret 前置拒送，单列 `withheld_sensitive`；
- 单次调用最多 600,000 字符；更长输入按完整 node、段落、字符兜底无损分块，逐块机审并分层合并；
- 预算耗尽进入 `pending`，调用或 JSON / source 校验异常进入 `failed`；分块与合并不增加线程日 eligibility；
- `eligible = reviewed + pending + failed`；
- AI 失败不影响 GitHub 活动事实；
- token 预算是字符估算和 provider usage 记账，不等同于费用硬上限。

## 测试

```powershell
python -m unittest discover -s tests -v
python -m py_compile goldbach_daily.py tests/test_goldbach_daily.py
```

测试不访问生产 GitHub 或 DeepSeek，覆盖 PR 排除、日界、真实任务 ID 形式、独立分页、队列、AI 覆盖与预算、HTML 注入和幂等修订。

前端自验包括 DOM 断言、恶意 URL、空数据、窄屏几何探针、打印、深色模式和 reduced-motion。模板说明见 [`web/TEMPLATE.md`](web/TEMPLATE.md)。

## GitHub Actions 工作流

[`Daily community analytics`](.github/workflows/daily.yml) 每天北京时间 04:17 运行 daily，统计北京时间昨天并启用 DeepSeek；定时运行需要仓库 Secret `DEEPSEEK_API_KEY`。内置 `GITHUB_TOKEN` 用于主站只读采集和本仓库报告提交。

也可在 Actions 页面手动运行：

- `smoke`（默认）：执行 30 项离线测试、生产路径 demo 和最小只读 GraphQL 检查，不调用 AI、不提交报告；
- `daily`：可指定报告日期，并通过 `ai` 显式决定是否启用 DeepSeek。

产物保留 14 天。只有完整且通过质量校验（`complete`、分页完整、Issues / Discussions 覆盖率均为 `1.0`）的 daily 报告才会提交到 `main`，生成文件位于 [`reports/`](reports/README.md)。

## 项目结构

```text
goldbach_daily.py             后端唯一生产入口
web/report.template.html      MiniMax 单文件日报模板
web/preview.html              前端样例预览
web/TEMPLATE.md               模板开发说明
examples/report.sample.json   前后端联调的数据契约样例
examples/daily-report.html    后端实际生成的样例日报
examples/frontend-preview.png 桌面目视预览
reports/                      工作流自动提交的每日日报
tests/                        离线后端测试
docs/                         口径和验收文档
```

## 实现分工

- 后端：Kimi（`kimi-coding/k3.1-pro`）
- 日报前端：MiniMax（`minimax-cn/MiniMax-M4`）
- 数据契约、联调、目视检查和验收：lead

实施计划与文件所有权约定见 [`PLAN.md`](PLAN.md)。

## 后续方向

1. 观察定时运行和报告提交，按实际 AI pending 情况调整机审预算；
2. 若内置 token 触发限流，配置主站最小只读权限的专用 token；
3. 接入任务目录、真实验证结果和命题缺陷影响面。
