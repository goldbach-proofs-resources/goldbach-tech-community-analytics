# 数据口径与解释边界

本项目的日报是**社区活动与阅读辅助产品**，不是研究进展判分系统。

## 1. 日界与修订

- 原始时间戳统一保存为 UTC。
- 报表使用配置时区的自然日，时间窗口为 `[window_start_utc, window_end_utc)`。
- 新内容按自身 `created_at` / `createdAt` 归日；编辑旧内容不会增加一次活动。
- 每份报告保存采集起止时间、分页状态、来源覆盖率、版本号及被替代版本。
- 迟到数据可以产生新版报告，但不能静默覆盖旧版。
- 当前标题用于历史回填时，必须标记 `attribution_basis=current_title`，不能声称这是历史当天的标题状态。

## 2. 基础活动

| 字段 | 含义 |
| --- | --- |
| `issues_new` | 当日创建、且不带 `pull_request` 标记的 Issue |
| `issue_comments_new` | 上述非 PR Issue 下当日创建的评论 |
| `discussions_new` | 当日创建的 Discussion |
| `discussion_top_level_comments_new` | 当日创建的 Discussion 顶层评论 |
| `discussion_replies_new` | 当日创建的 threaded replies，独立于顶层评论 |
| `active_threads` | 当日出现新帖或新评论的线程，按来源和 node ID 去重 |
| `active_accounts` | 产生上述新内容的账号去重数；不等于独立人数 |

这些指标统一称为 `community_activity`。评论多可以来自长篇工作日志，不代表更多成果；多账号也不代表多人、共识或高质量讨论。

## 3. 声明任务关联

- 标题中唯一、语法匹配的 ID 叫 `declared_task_id`。
- 正文出现的 ID 只叫 `mentioned_task_ids`。
- 唯一、多个、无、畸形标题 ID 分别统计；多 ID 线程不由 AI 选择主任务，也不重复加到各任务后冒充可分总数。
- 没有与任务目录核验前，视图名称必须是“声明任务关联活动”，不能叫任务全景。
- 某任务未出现在视图中，只表示没有捕获到相关讨论，不能推断无人研究。

## 4. 当前队列

### 24h 无非作者响应

创建已满 24 小时、截至采集时仍没有其他账号评论的帖子。它是当前事实队列，不是 SLA、待分诊或无人研究的证明。其他账号的响应也不自动等于有效帮助。

### open Issue 年龄与停滞候选

- open 总数只表示当前开放库存，不能直接称为管理员积压。
- 停滞时间按最后一条可见新内容的创建时间计算，不用可能只反映标题编辑的 `updatedAt`。
- `stale_open_issues` 是人工复核候选，不自动建议关闭。
- 没有维护者标签体系时，不计算 `maintainer_untriaged`；AI 也不能确认命题或平台缺陷。

### 评论增量较高讨论

按当日顶层评论和 replies 增量筛选阅读候选，同时显示 `commenting_accounts`。该清单不代表“重点成果”或“研究质量排行”。

## 5. AI 辅助机审

每日轻量机审只提供：

- `auxiliary_topic`：当日阅读筛选标签；
- 短摘要；
- 风险候选；
- 可追溯的 `source_node_ids`。

AI 不输出数值置信度，不确认研究进展、任务状态、命题缺陷或真实主任务。`auxiliary_topic` 不用于长期趋势和质量评价。

覆盖口径：

```text
eligible = reviewed + pending + failed
```

- `pending`：因每日 token / 调用预算尚未完整处理；
- `failed`：已尝试但分块、合并、调用或输出校验失败；
- `withheld_sensitive`：疑似敏感内容，前置拒送模型，单列统计；
- `source_coverage`：GitHub 采集覆盖，和 AI 覆盖率分开。

单次模型调用的输入上限为 600,000 字符。超过上限时优先按完整 node 分组，超长 node 按保留分隔符的段落切分，必要时按字符硬切；所有分块分别机审，再仅依据分块摘要分批、分层合并。每个 chunk / merge 调用都计入预算，最终仍是一个线程 × 天 item 和一个完整内容哈希缓存。

只有实际送审范围完整、所有必要分块与合并输出通过校验的单元才能记为 `reviewed`。不能只取开头结尾后声称完成。首次 GitHub 历史回填不自动把全站历史内容送入 AI。

长线程的 `possible_blockers` / `open_questions` 必须附来源 node ID 和短引文，仅作每周或人工触发的阅读辅助。

## 6. 快照与历史限制

GitHub API 不是通用历史快照服务。已删除对象、完整编辑历史、历史分类、upvote / answer 变更和 Discussion 历史状态均不能保证完整回补。

- `*_new` 是当前可见对象范围内的事件统计。
- `*_snapshot` 是采集时状态。
- 每日完整状态从项目开始采集后积累。
- 周活跃账号必须在整周重新去重，不能相加每日值。
- 周 open Issue 库存取周末快照，不能对每日库存求和。

## 7. 第二阶段的外部权威数据

真正回答研究管理问题需要另行联合：

1. 任务目录与验证结果：实际完成和验证产出；
2. 人工确认的命题 Issue + 已接受证明 / 受信模块：缺陷影响面；
3. 验证管道：待核验年龄、接受、拒绝、superseded 和失败原因。

讨论到 PR / accepted 的转化率只有在明确关联子集内才能描述，不能在全站强行匹配。
