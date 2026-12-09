# 联调验收清单

## 契约与样例

- [ ] `report.sample.json` 可解析，且 `report.status=complete`、`ai.status=cached`。
- [ ] AI：`eligible = reviewed + pending + failed`，`withheld_sensitive` 独立。
- [ ] 任务关联：唯一 / 多 / 无 / 畸形标题 ID 桶之和等于活跃线程数。
- [ ] open Issue 年龄各桶之和等于当前开放库存。
- [ ] 示例链接采用主站 URL 形式和未占用的 900000+ 号码，不指向真实讨论。

## 后端离线测试

- [ ] Issue 列表中的 PR 及其评论被排除。
- [ ] UTC 与日界测试覆盖 `[start, end)`，边界外一条不纳入。
- [ ] Discussion 外层、comments 和 replies 均有独立分页测试。
- [ ] 同一 node ID 重复出现不重复计数。
- [ ] 编辑旧内容不增加新活动；当前标题回填带 attribution 标记。
- [ ] 24h 队列使用“截至目前仍无非作者响应”，不混入历史 cohort。
- [ ] 停滞候选使用最后内容创建时间，不用 `updatedAt`。
- [ ] AI pending / failed / withheld 不伪装成 reviewed。
- [ ] 390,935 字符在线程日单块送审；超过 600,000 字符时按 node / 段落 / 字符无损分块，合并输入可递归分批，最终仍为一个线程日 item。
- [ ] chunk / merge 均校验 JSON 和 source IDs 并累计 usage；中途预算耗尽为 pending，任一调用或校验失败为 failed，完整哈希 reviewed 缓存不重复调用。
- [ ] `</script>`、Unicode 行分隔符和 HTML 特殊字符不能突破 JSON 数据块。
- [ ] 同一数据重复生成，除明确的版本 / 时间字段外结果一致。

## 前端检查

- [ ] 无网络时直接打开 HTML，所有样式、图表和交互仍可用。
- [ ] 正式样例无示例水印、常驻警告或重复防御说明；折叠的统计口径仅有三句定义。
- [ ] 7 日趋势、任务表、两个队列、活跃讨论、AI、长线程和数据质量均显示。
- [ ] 空数组、0、AI disabled、长标题、长任务 ID 和超宽表格不破坏布局。
- [ ] 动态内容不使用不安全的 `innerHTML`，外链带 `noopener noreferrer`。
- [ ] 窄屏、键盘和打印样式可用；动画遵循 reduced-motion。

- [ ] AI 摘要的粗体、列表、代码和链接按 Markdown 渲染；四种数学定界符均输出 MathML，代码中的 `$` 不渲染。
- [ ] 原始 HTML 与危险链接不放行；KaTeX 失败时保留完整 TeX 源码；320px 长公式不撑破页面；运行时无外部资源请求。
- [ ] 高增量讨论只保留来源与标题，并展示匹配的 AI 概括；原生分类、评论数、回复数、账号数和评论合计列均已移除。

## ProofMesh 主题与折叠

- [ ] 浅色和深色计算色值与 ProofMesh 色板一致，不加载外部 CSS / 字体。
- [ ] 统计口径、声明任务活动、无响应 / 停滞队列初始关闭，其余 7 个数据节初始展开；趋势数据表可单独折叠。
- [ ] 无 JavaScript 时原生 details/summary 仍可折叠。
- [ ] 导航到外层 `#sec-*` 和嵌套 `#trend-table` 都会展开对应 details 链。
- [ ] beforeprint 展开全部，afterprint 精确恢复，阅读口径打印后仍关闭。
- [ ] 折叠后的窄屏、深色和打印布局无横向溢出。

## 交付边界

- [ ] 主站 checkout 无修改、无提交、无 PR。
- [ ] 测试和 demo 不访问生产 GitHub / DeepSeek。
- [ ] README 如实说明未进行全站生产回填及尚未验证的外部边界。
- [ ] 最终差异由 lead 审查，后台任务全部收集后再交付。
