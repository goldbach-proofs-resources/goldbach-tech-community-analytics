# 自动生成的社区日报

本目录由 **Daily community analytics** 工作流的 daily 模式写入。`daily.csv` 和 `YYYY-MM-DD.json`、`.md`、`.html` 是生成文件；本说明保留在仓库中。

## 调度与报告日

工作流唯一调度为 UTC `20:17`，即北京时间次日 `04:17`（cron `17 20 * * *`），避开整点高负载。未指定日期时，报告日取北京时间昨天，按 `Asia/Shanghai` 的半开自然日 `[00:00, 次日00:00)` 统计。

定时运行固定使用 daily 模式并启用 DeepSeek，预算为 2,000,000 tokens / 5,000 calls，因此必须配置仓库 Secret `DEEPSEEK_API_KEY`。只有采集成功、报告为 `complete`、分页完整且 Issues / Discussions 覆盖率均为 `1.0` 时，才会由 `github-actions[bot]` 提交并推送 `main`；provisional 或 incomplete 不会推送。

## 人工运行与重跑

在 **Actions → Daily community analytics → Run workflow** 选择：

- `smoke`（默认）：运行 30 项离线测试、生产路径 demo，以及主站 Issues / Discussions `totalCount` 的最小只读 GraphQL 检查；不做全量采集、不调用 DeepSeek、不提交报告。
- `daily`：生成一天报告。`date` 可填 `YYYY-MM-DD`，留空则取北京时间昨天；`ai` 默认关闭，只有显式设为 `true` 才启用 DeepSeek。

失败后可按同一报告日重新运行 daily。smoke 和 daily 的 artifact 保留 14 天，并在尽可能的情况下于失败时上传。`var/` 的 SQLite 状态只存在于本次 runner，不会提交；工作流只暂存 `reports/`。

工作流使用内置 `GITHUB_TOKEN` 读取公开主站并推送本仓库。主站不可读、Discussions 未启用、Secret 缺失、采集不完整或推送非快进时，运行会失败且不会强制覆盖远端。
