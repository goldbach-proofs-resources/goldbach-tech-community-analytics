# Goldbach 社区按日统计与日报模板实施计划

## 目标与边界

在独立项目中实现主站 `CGandGameEngineLearner/goldbach-proofs` 的 Issues / Discussions 按天统计、预算受限的 AI 辅助机审，以及美观直观的单文件 HTML 日报。主站始终只读，不在主站创建或修改任何内容。

核心原则：活动量不是研究进展；标题任务 ID 不是已验证关联；open Issue 不是天然积压；AI 不确认成果、缺陷、主任务或任务状态。

## 角色与文件所有权

- 总协调 lead：本计划、样例数据、联调、测试复核和最终 README。
- 后端 Kimi：`goldbach_daily.py`、`tests/test_goldbach_daily.py`。不修改 `web/`。
- 前端 MiniMax：`web/report.template.html`、`web/TEMPLATE.md`，可生成自己的 `web/preview.html` 做视觉检查。不修改后端和测试。

若指定模型路由不可用，必须先向用户说明，不得用其他模型冒充。

## 后端要求

只使用 Python 3.11+ 标准库，生产入口只有一个 `goldbach_daily.py`：

```powershell
python goldbach_daily.py backfill --repo CGandGameEngineLearner/goldbach-proofs --db var/analytics.sqlite3
python goldbach_daily.py daily --repo CGandGameEngineLearner/goldbach-proofs --date 2026-12-08 --timezone Asia/Shanghai --db var/analytics.sqlite3 --template web/report.template.html --output data
python goldbach_daily.py report --date 2026-12-08 --timezone Asia/Shanghai --db var/analytics.sqlite3 --template web/report.template.html --output data
python goldbach_daily.py demo --sample examples/report.sample.json --template web/report.template.html --output examples
```

实现要求：

1. REST 拉取 `state=all` Issues，过滤带 `pull_request` 的对象；Issue 评论根据 `issue_url` 再排除 PR。
2. GraphQL 拉取 Discussions、顶层 comments 和每个父评论自己的 replies，所有 connection 独立分页，按 node ID 去重。
3. MVP 不采集 Issue Events，不输出 resolved / closed 趋势。
4. 使用 SQLite 做可恢复、幂等本地状态；`var/` 不入版本控制。网络错误、403/429、GraphQL errors、限流均有明确处理和错误信息。
5. 增量只作为优化；如果 `updatedAt` 无法证明覆盖嵌套回复，报告必须标记 provisional / pagination incomplete。支持全量对账。
6. 内部时间全部 UTC；按配置时区的半开自然日区间归集。编辑不增加活动，迟到修订显式增加 report version。
7. 输出 `daily.csv`、`YYYY-MM-DD.json`、`.md` 和自包含 `.html`；空日期也输出零值。
8. AI 使用 DeepSeek OpenAI 兼容接口；无 key 可禁用。按线程×天、内容哈希、模型和 prompt 版本缓存；每日 token / 调用预算可配置，超额 pending。
9. AI 输出只含 `auxiliary_topic`、短摘要、风险候选和 source node IDs。疑似 secret 先拒送；无工具、无自动 moderation。
10. HTML 生成读取 `web/report.template.html`，唯一替换 `__REPORT_DATA_JSON__`。JSON 必须安全转义 `<`、`>`、`&`、U+2028/U+2029，防止 `</script>` 注入。
11. 离线测试覆盖：PR 过滤、日界、任务 ID 分桶、24h 无非作者响应、停滞候选、AI 覆盖率、模板注入、重复运行幂等。不得要求测试访问网络。

## 前端要求

1. 单文件、响应式、打印友好、无外部 CSS / JS / 字体 / 图片请求；直接双击生成后的 HTML 即可阅读。
2. 从 `<script id="report-data" type="application/json">__REPORT_DATA_JSON__</script>` 读取数据。模板直接打开时显示“需要由后端生成数据”的友好提示。
3. 页面顺序：标题和状态 -> 活动事实卡片 -> 近 7 日趋势 -> 声明任务活动 -> 无响应 / 停滞队列 -> 评论增量较高讨论 -> AI 辅助阅读 -> 数据质量与口径说明。
4. 清楚展示“活动 ≠ 研究进展”“声明任务关联未验证”“AI 仅辅助”的提示；demo / provisional / incomplete 必须有显著水印或徽章。
5. 使用原生 HTML/CSS/JavaScript 和 SVG，不依赖图表库。兼顾窄屏、键盘、色彩对比和减少动画偏好。
6. GitHub 内容一律不可信：渲染文本使用 `textContent`，不得把数据拼进 `innerHTML`；外链增加 `rel="noopener noreferrer"`。
7. 所有数组为空、AI disabled、无趋势、长字段、错误状态都要可显示，不报错。

## 数据契约

`examples/report.sample.json` 是双方唯一联调样例。所有数组必须存在（可为空），计数使用非负整数，时间为 RFC 3339 字符串。前端可对额外字段保持宽容，后端不得改变既有字段含义。

AI 口径：`eligible = reviewed + pending + failed`；`withheld_sensitive` 单列；`source_coverage` 与 AI 覆盖率分开。历史回填不自动把全站历史内容送审。

## 联调与验收

1. 两个 agent 完成后，lead 检查文件所有权和最终差异。
2. 运行后端全部离线测试及 `demo`，生成 `examples/daily-report.html`。
3. 检查 HTML 数据、链接、空状态、窄屏和打印样式；必要时把精确修改意见发回对应 agent。
4. 不运行全站 AI 回填，不在未告知成本时做全量生产采集。
5. 最终 README 写清安装、命令、环境变量、数据口径、历史限制、安全和后续接入资源组织仓库的方法。
