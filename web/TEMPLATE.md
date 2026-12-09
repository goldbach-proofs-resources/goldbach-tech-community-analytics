# 日报模板说明（web/report.template.html）

本文件由前端（MiniMax）维护，描述日报模板的占位符契约、渲染规则、自检方法与可访问性/安全设计。
后端（Kimi）只需按「占位符契约」替换数据，不需要理解模板内部结构。

| 文件 | 所有者 | 说明 |
| --- | --- | --- |
| `web/report.template.html` | 前端 | 唯一模板，单文件，CSS/JS 全内联 |
| `web/TEMPLATE.md` | 前端 | 本说明 |
| `web/preview.html` | 前端 | 用 `examples/report.sample.json` 注入生成的视觉自检文件，**不是**生产产物 |

主题遵循 ProofMesh（https://proofmesh.goldbach.tech/）的真实色板与系统字体栈，
色值来源与映射见第 4 节；区块折叠契约见第 5 节；Markdown 与数学渲染见第 6 节。

---

## 1. 占位符契约

模板中数据占位符 **只出现一次**，位置固定：

```html
<script id="report-data" type="application/json">__REPORT_DATA_JSON__</script>
```

后端生成 HTML 的要求：

1. 以 UTF-8 读取 `web/report.template.html`。
2. 用 `str.replace("__REPORT_DATA_JSON__", payload)` 替换，**不要**用 `str.format` / `Template.substitute`
   （模板里的 CSS 与 JS 含有大量 `{` `}`，格式化会抛异常）。
3. 替换前建议断言 `template.count(placeholder) == 1`，避免模板被改动后静默生成坏页面。
4. `payload` 必须是 `json.dumps(..., ensure_ascii=False)` 的结果，并做安全转义，防止 `</script>` 注入：

   | 原字符 | 替换为 |
   | --- | --- |
   | `<` | `\u003c` |
   | `>` | `\u003e` |
   | `&` | `\u0026` |
   | U+2028 | `\u2028` |
   | U+2029 | `\u2029` |

   转义后 JSON 仍然是合法 JSON，`JSON.parse` 结果不变。
5. 输出文件写成 UTF-8（模板已声明 `<meta charset="utf-8">`）。

> 模板的渲染脚本用 `'__REPORT_DATA' + '_JSON__'` 拼接来检测「未填充」状态，
> 因此占位符在文件中不会因为检测逻辑而出现第二次，后端的 `replace` 不会误伤。

### 未填充时的行为

直接双击 `report.template.html` 时，`<html>` 保留 `class="is-unfilled"`，
页面主体隐藏，只显示一张提示卡片：「这是日报模板，尚未注入数据」，并给出生成命令。
JS 不可用时同样显示这张卡片（另有 `<noscript>` 提示）。

数据异常时的降级：

| 情况 | 表现 |
| --- | --- |
| 占位符未替换 / 内容为空 | 模板提示卡片 |
| JSON 解析失败 | 「无法解析报告数据」+ 解析器错误信息 |
| 顶层不是对象 | 「报告数据格式不正确」 |
| 渲染抛异常 | 「渲染报告时出错」+ 异常信息（不会留下半成品页面） |

---

## 2. 数据契约与渲染位置

数据契约以 `examples/report.sample.json` 为准；模板对**额外字段宽容**（忽略或按需展示），
但不会改变既有字段含义。所有数组允许为空，缺失字段与 `0` 严格区分。

生产路径当前额外输出的字段会被安全忽略（不报错、不影响布局）：
`trend[].issue_comments_new` / `discussion_top_level_comments_new` / `discussion_replies_new` / `active_threads` / `active_accounts`、
`tasks[].mentioned_task_ids`、`queues.as_of`、`queues.*[].mentioned_task_ids`、`ai.coverage`、`quality.source_content_hash`。

`ai.status` 支持 `demo` / `disabled` / `off` / `none` / `enabled` / `ok` / `active` / `cached` / `partial` / `error` / `failed`；
未收录的值按原样显示为中性徽章。只有明确声明 `disabled` / `off` / `none` 时才提示「AI 辅助阅读未启用」，
未知状态不会被误报为未启用。`references[].kind` 支持 `issue` / `discussion` / `pr` / `publication` / `other`（显示为「其他」），其余按原样显示。
线程与引用链接的可见文字取 URL 路径的**最后两段**（如 `discussions/900101`），完整地址保留在 `title` 与 `href` 中。

| 数据字段 | 渲染位置 | 备注 |
| --- | --- | --- |
| `schema_version` | 页脚、数据质量 → 报告元信息 | |
| `report.title` | `<h1>`、`document.title` | 长标题自动换行 |
| `report.repo` / `date` / `timezone` | 页头 eyebrow、统计窗口标签 | repo 只作文本展示，不拼 URL |
| `report.window_start_utc` / `window_end_utc` | 页头「统计窗口」 | 换算到报告时区，并保留 UTC 原文 |
| `report.collection_started_at` / `collection_finished_at` | 页头「采集区间」 | 自动计算用时 |
| `report.generated_at` | 页头「生成时间」、页脚 | |
| `report.report_version` / `supersedes` | 页头徽章 + 元信息 | `supersedes` 非空时显示「修订版 · 替代 vN」 |
| `report.status` | 状态徽章、（必要时）短状态条 | 见第 3 节 |
| `activity.*` | 01 活动事实（7 张卡片） | 另加 1 张「评论合计」派生卡片 |
| `trend[]` | 02 近 7 日趋势（两张原生 SVG + 数据表） | |
| `task_attribution.*` | 03 标题任务 ID 分桶（分布条 + 图例 + 合计交叉核对） | |
| `tasks[]` | 03 声明任务活动表 | 保留后端顺序 |
| `queues.no_non_author_response_24h[]` | 04 无响应队列表 | |
| `queues.open_issue_age` | 04 open Issue 年龄分布条 | |
| `queues.stale_open_issues[]` | 04 停滞候选表 | |
| `high_activity_threads[]` | 05 评论增量较高讨论表（讨论 / 声明任务 ID / AI概括） | 保留后端顺序；AI概括取自 `ai.items`，见下 |
| `ai.*` | 06 AI 审阅状态与覆盖 + 条目卡片 | |
| `long_thread_digest.items[]` | 07 长线程摘要（可能阻塞 / 未决问题 + 引用 + 来源节点） | |
| `references[]` | 08 引用与参考 | |
| `quality.source_coverage` | 09 覆盖率条 | 与 AI 覆盖率分开展示 |
| `quality.pagination_complete` | 09 徽章 + 页头徽章 + 状态条补充句 | |
| `quality.notes[]` | 09 后端备注 | |

### 派生值（页面上带「派生」标记）

| 派生值 | 计算方式 | 位置 |
| --- | --- | --- |
| 评论合计 | `issue_comments_new + discussion_top_level_comments_new + discussion_replies_new` | 活动事实卡片 |
| 较前一日 | `trend` 中报告日与前一日的 `comments_new + replies_new` 之差 | 评论合计卡片；仅当 `trend` 含报告日且存在前一日 |
| 任务评论合计 | `new_top_level_comments + new_replies` | 声明任务活动表的迷你条 |
| 趋势合计 | 每日 `comments_new + replies_new` | 趋势数据表、图注 |

任一组成字段缺失时，派生值显示 `—` 而不是 `0`。

### 05 表的「AI概括」列

`high_activity_threads[]` 表只保留三列：**讨论**（类型徽章 + `#编号` + 标题链接）、**声明任务 ID**、**AI概括**。
原生分类、顶层评论、回复、账号数、评论合计五列已移除。

AI概括的取值规则（只读本报告数据，不调用 AI、不生成任何摘要）：

1. 以 `source + ':' + number` 为键在 `ai.items` 中查找 `summary_zh`；
2. 未命中时用 URL 兜底：比较 `host + path`（去掉结尾斜杠、忽略大小写）；
3. 仍无命中或 `summary_zh` 为空时显示「未提供AI概括」，不伪造内容。

摘要文本使用 `textContent` 写入，CSS `overflow-wrap: anywhere` + `word-break: break-word`；窄屏下该单元格改为整行块级显示，长摘要不会溢出。

Issue / Discussion 编号按标识符渲染（不加千分位），其余计数仍使用千分位格式。

### 数字与空值

- `0` 有专门样式（弱化颜色 + 保留 `0`），不会被隐藏。
- 字段缺失 / 非数字显示 `—`，并在卡片副标题写明 `字段缺失：<key>`。
- `trend` 中个别日期缺字段时：图上按 `0` 绘制，并在图注说明「缺失值按 0 绘制，数据表中显示为 —」。
- `source_coverage` 接受 `0–1` 比例；给出 `> 1` 的值时按百分数处理（上限 100%）。

### AI 口径

- `eligible = reviewed + pending + failed`：页面做自检，一致时显示「一致」，不一致时用警示色提示并给出两个数字。
- `withheld_sensitive` 单独成项，不计入 `eligible`。
- 「AI 覆盖率 = reviewed / eligible」与 `quality.source_coverage` 是两个指标，分别在 06 与 09 展示，并写明不可混用。

---

## 3. 状态与徽章

界面只保留「一个小状态徽章 +（必要时）一条短状态条」，不再有水印、常驻警告条或重复的口径横幅。

| `report.status` | 徽章 | 状态条 |
| --- | --- | --- |
| `demo` | 示例数据 | 示例数据：数字来自样例，不代表真实统计。 |
| `provisional` | 临时数据 | 临时数据：数字可能在后续对账后修订。 |
| `incomplete` | 数据不完整 | 数据不完整：采集未覆盖全部内容。 |
| `ok` / `final` / `complete` / `production` | 正式数据 | **无**（正式页面不出现任何横幅） |
| 其他 / 缺失 | 状态：<原值> / 状态未提供 | 无 |

- 页头徽章行：状态徽章 +「分页不完整」（仅当 `pagination_complete === false`）+「修订版 · 替代 vN」（仅当 `supersedes` 非空）+ AI 状态徽章。
  `pagination_complete === true` 时页头不再显示「分页完整」徽章，避免正式页面出现冗余标记；该信息仍保留在 09 数据质量卡片内。
- **已移除**：CSS 文字水印（`body::before` + `data-watermark`）、常驻口径条（`.sticky-bar`）、状态条里的长段解释文字。
- 三条口径提示保留在页头「统计口径」折叠面板（默认折叠，内容为三句短句），不再在页面其他位置重复。
- 状态只影响视觉强度，不改变任何数字。
- 状态配色与 ProofMesh 语义色一一对应：demo → tasks（金色）、provisional → warning、incomplete → error、complete/ok → verified，详见第 4 节。

---

## 4. 主题与色板（ProofMesh 来源）

模板配色**逐值取自** `var/proofmesh-home.html` 第 54–133 行的 ProofMesh 色板
（浅色取 `[data-theme="light"]`，深色取其 `:root`），没有取近似色，也没有新增色值：
模板内全部 41 个色值字面量都属于该色板，且不含任何 `rgb()` / `rgba()` / `hsl()`。

| 角色 | 浅色 | 深色 |
| --- | --- | --- |
| page | `#f6f4ed` | `#121b16` |
| panel | `#fffdf8` | `#1e2a22` |
| tint | `#ecece1` | `#26342a` |
| command / command-ink | `#14241e` / `#f4efdf` | `#14221b` / `#f4efdf` |
| field | `#fffdf8` | `#16201a` |
| ink | `#17231e` | `#f4efdf` |
| muted | `#58625a` | `#b4bdae` |
| line | `#dad9cc` | `#3c4d41` |
| field-border | `#58625a` | `#566b5d` |
| accent / accent-dark / accent-ink | `#204136` / `#15332a` / `#fff` | `#e3c580` / `#f0d79a` / `#121b16` |
| selected | `#e9eae0` | `#2a3b30` |
| chart-one / chart-two / chart-three | `#2e614d` / `#8c6b2d` / `#a73e24` | `#a2d6b1` / `#e3c580` / `#f1a486` |
| verified / verified-ink | `#e8f1ea` / `#2e614d` | `#1e3729` / `#a2d6b1` |
| tasks / tasks-ink | `#f7efd9` / `#664b13` | `#382e18` / `#f2d58a` |
| warning / warning-ink | `#f1ead7` / `#685529` | `#2b271a` / `#e8cf91` |
| error / error-text | `#faeee4` / `#a73e24` | `#3c241d` / `#f1a486` |

模板内部语义变量只引用上述 token，不引入新色值：

| 模板变量 | 取值 |
| --- | --- |
| `--bg` / `--bg-elev` / `--bg-subtle` / `--bg-inset` | page / panel / tint / selected |
| `--border` / `--border-strong` | line / field-border |
| `--text` / `--text-2` / `--text-3` | ink / muted / muted |
| `--link` / `--link-hover` | accent / accent-dark |
| `--accent-soft` / `--accent-border` | tint / line |
| `--series-comments` / `-replies` / `-issues` / `-discussions` | chart-one / chart-two / chart-three / muted |
| `--ok` / `--warn` / `--danger` / `--demo` | verified / warning / error / tasks |

状态色对应：

| 报告状态 | 色板角色 |
| --- | --- |
| `demo` | tasks（金色） |
| `provisional` | warning |
| `incomplete` | error |
| `ok` / `final` / `complete` / `production` | verified |
| 未知 / 中性徽章 | tint + muted |

图表与分布条统一使用 4 个色板角色：`chart-one`（主 / 已审阅 / 唯一 ID / 0–7 天）、
`chart-two`（次要 / 待处理 / 多个 ID / 8–30 天）、`chart-three`（需注意 / 失败 / 格式异常 / >90 天）、
`muted`（中性 / 未声明 / 31–90 天）。趋势图：评论 = chart-one、回复 = chart-two、新增 Issue = chart-three、新增 Discussion = muted。

字体沿用 ProofMesh 系统栈：`Segoe UI / Segoe UI Variable / Microsoft YaHei UI / PingFang SC / Noto Sans CJK SC / Noto Sans / system-ui`，
等宽为 `Cascadia Code / JetBrains Mono / JuliaMono / Fira Code / ui-monospace`；**不加载任何字体文件或外部 CSS**。

页脚使用 `command` 底色 + `command-ink` 文字（打印时回到浅色，避免整块深色耗墨）。
`--mesh` 按色板声明但日报布局未使用。

---

## 5. 折叠契约

所有折叠都是**原生 `<details>` / `<summary>`**，不依赖 JS；无 JS 时折叠与展开照常工作。

| 元素 | id | 默认 |
| --- | --- | --- |
| 统计口径（页头） | `caveat-details` | **关闭** |
| 01 活动事实 | `details-activity` | 打开 |
| 02 近 7 日趋势 | `details-trend` | 打开 |
| 03 声明任务活动 | `details-tasks` | **关闭** |
| 04 无响应 / 停滞队列 | `details-queues` | **关闭** |
| 05 评论增量较高讨论 | `details-high` | 打开 |
| 06 AI 辅助阅读 | `details-ai` | 打开 |
| 07 长线程摘要 | `details-digest` | 打开 |
| 08 引用与参考 | `details-refs` | 打开 |
| 09 数据质量与口径 | `details-quality` | 打开 |
| 趋势数据表（02 内嵌） | `trend-details` | 关闭 |

默认折叠的三处（统计口径、声明任务活动、无响应/停滞队列）与其余七节一样支持：
hash / 页内导航自动展开（`#sec-tasks`、`#sec-queues`、`#details-tasks` 等均可），
以及 `beforeprint` 全部展开、`afterprint` 逐项精确恢复。

- `<summary>` 内直接放 `<h2>`（HTML 允许 summary 含 heading content），标题层级与 `section[aria-labelledby]` 语义保持不变。
- 每个 `<section id="sec-…">` 仍是 hash 锚点；折叠指示器是 CSS 三角形（`::before` + border），不依赖字体或图片。
- 统计口径面板内容只有三句短句（活动不等于研究进展；标题任务关联未经任务目录核验；AI 内容仅作辅助），summary 不再重复解释。
- 脚本只做两件事（模板中只有 3 处 `.open` 赋值）：
  1. `hashchange` 与首次渲染后展开目标所在折叠块，必要时再 `scrollIntoView()`。展开规则：
     - 目标自身是 `<details>`（如 `#details-ai`、`#caveat-details`），或位于 details 内部（如 `#trend-table`）：展开目标自身与**全部祖先** details；
     - 目标是外层 `<section id="sec-…">`（页内导航与 hash 的实际锚点）：展开它的**直接子** `details.section-details`（如 `#sec-ai → #details-ai`）。

     两条规则同时生效，因此 `#sec-ai`、`#details-ai`、`#trend-table` 三类锚点都能正确展开。
  2. `beforeprint` 展开**全部** details，`afterprint` 逐个恢复打印前的状态（统计口径因此回到默认关闭）。
- 不使用动画、定时器或 JS 按钮；窄屏下 summary 内的标题与说明自动换行。

---

## 6. Markdown 与数学渲染

以下三处共用同一个渲染器：`ai.items[].summary_zh`（AI 辅助阅读条目）、05 表的「AI概括」列、
`long_thread_digest.items[].possible_blockers[].text` / `open_questions[].text` 及其 `quote`。

### Markdown 子集

段落、ATX 标题（`#`–`######`）、粗体 `**`/`__`、斜体 `*`/`_`、删除线 `~~`、行内代码 `` ` ``、
fenced code（``` 或 ~~~）、无序列表（`-` `*` `+`）、有序列表（`1.` `1)`）、引用 `>`、
链接 `[文本](URL)`、水平线、简单表格（表头 + `| --- |` 分隔行）。

- **原始 HTML 一律当纯文本**（`<script>`、`<b>` 等原样显示），渲染器不解析任何 HTML。
- 链接经 `safeUrl()`：只允许绝对 `http(s)`，其余降级为带删除线的文本；真实链接统一
  `target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"`。
- 不支持：图片、HTML 块、列表嵌套（缩进子项并入上一项文本）、表格对齐语法、脚注。

### 数学

支持 `$...$`、`$$...$$`、`\(..\)`、`\[..\]`（行内与显示）。扫描顺序：
行内代码 → `\[..\]` → `\(..\)` → 反斜杠转义 → `$$..$$` → `$..$` → 链接。
因此代码里的 `$` 不会变成数学，`\$` 保持字面量，未闭合的 `$` 保持原样。

渲染使用 vendor 区 KaTeX：`output: 'mathml'`、`trust: false`、`throwOnError: false`、`strict: false`。

- `trust: false` 关闭 `\href`、`\includegraphics` 等可注入外部资源的宏。
- MathML 输出不需要字体或 CSS（不走 html 输出路线）。
- 渲染失败（出现 `.katex-error`）或 `window.katex` 不存在时，回退为 `<code class="math-fallback">`，
  保留完整 TeX 源码与定界符，不丢内容。
- 容器带 `role="math"` 与 `aria-label="数学公式：<TeX>"`；`.math` 设 `max-width: 100%` + `overflow-x: auto`，
  长公式在 320px 下横向滚动而不撑破页面。

### Vendor 区

`<!-- ===== VENDOR ZONE ===== -->` 与 `<!-- ===== END VENDOR ZONE ===== -->` 之间是**原样内嵌**的
`<script id="vendor-katex">`：KaTeX **0.19.1**（MIT），`dist/katex.min.js` 共 **273,081 字节**，
sha256 与 npm integrity 记录在 `web/VENDOR-LICENSES.md` 与模板内的 vendor 注释中。

- 该区不修改、不参与应用区安全检查；应用区代码仍然禁止 `innerHTML` 等危险 API。
- 内嵌前已核验：不含 `</script`、`<!--`、`sourceMappingURL`、`innerHTML`、`eval`、
  `XMLHttpRequest`、`WebSocket`、`importScripts`；仅含两个 XML 命名空间 URL 字符串。
- 运行时零网络请求（`performance.getEntriesByType('resource')` 为空）、无 `img`/`link`/`iframe`/`script[src]`。

---

## 7. 响应式与打印

| 宽度 | 行为 |
| --- | --- |
| ≥ 980px | 活动卡片 4 列；趋势图左右两栏；表格原样 |
| 720–980px | 活动卡片 2 列；趋势图单列；宽表在 `.table-wrap` 内横向滚动（页面本身不横向溢出） |
| ≤ 720px | 表格改为卡片式堆叠（每个单元格用 `data-label` 显示列名） |
| ≤ 480px | 活动卡片与元信息单列 |

打印（`@media print`）：

- 强制使用 ProofMesh 浅色真实色板、去掉阴影、隐藏章节导航（统计口径折叠面板仍在页头）。
- `break-inside: avoid` 作用于卡片、表格行、图表；`break-after: avoid` 作用于 summary。
- `beforeprint` 事件会展开**所有** `<details>`（含默认关闭的统计口径与趋势数据表），`afterprint` 逐个恢复打印前的状态。
- 带 `print-url` 类的链接在打印时追加 `(URL)`，便于纸质追溯。

---

## 8. 重新生成 `web/preview.html`

只用 Python 3.11+ 标准库，脚本放在仓库外（例如 `%TEMP%\inject_preview.py`），避免越界创建文件：

```python
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent  # 改成仓库根目录
TEMPLATE = ROOT / "web" / "report.template.html"
SAMPLE = ROOT / "examples" / "report.sample.json"
PREVIEW = ROOT / "web" / "preview.html"
PLACEHOLDER = "__REPORT_DATA_JSON__"

template = TEMPLATE.read_text(encoding="utf-8")
data = json.loads(SAMPLE.read_text(encoding="utf-8"))

payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
payload = (payload.replace("<", "\\u003c").replace(">", "\\u003e")
           .replace("&", "\\u0026")
           .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))

assert template.count(PLACEHOLDER) == 1
rendered = template.replace(PLACEHOLDER, payload)

marker = ("<!-- preview.html: generated from examples/report.sample.json for visual checks only; "
          "report.status = %s. -->\n" % data.get("report", {}).get("status", "unknown"))
doctype = "<!DOCTYPE html>\n"
assert rendered.startswith(doctype)
PREVIEW.write_text(doctype + marker + rendered[len(doctype):], encoding="utf-8", newline="\n")
```

PowerShell：

```powershell
python "$env:TEMP\inject_preview.py"
```

预览文件与后端真实产物的唯一差别是 DOCTYPE 后的那行注释（内容取自样例的实际 `report.status`）。
当前样例由后端生产路径生成（`status = complete`、`ai.status = cached`），因此预览页就是一张正式页面：
没有状态条、没有水印、没有常驻警告条，只有「正式数据」徽章与 AI 状态徽章。

---

## 9. 可访问性设计

- `<html lang="zh-CN">`、跳到正文链接（`.skip-link`，聚焦时可见）、`header` / `nav` / `main` / `footer` 地标、每个区块 `aria-labelledby` 指向自己的 `h2`。
- 标题层级连续（`h1` → `h2` → `h3`/`h4`），章节序号 `01–09` 对读屏隐藏（`aria-hidden`）。
- 折叠使用原生 `<details>` / `<summary>`：键盘可聚焦、Enter/Space 切换、读屏可获得展开状态；`<h2>` 位于 `<summary>` 内，语义不变。
- 表格：`<caption>`、`scope="col"`；窄屏堆叠时列名通过 `::before` + `data-label` 显示，表头用视觉隐藏而非 `display:none`，保留读屏语义。
- 图表：`<svg role="img" aria-label>` + 内部 `<title>` / `<desc>`；每根柱子有 `<title>` 原生提示；同时提供完整数据表（`<details>`）。
- 数字与状态都不只靠颜色表达：0 / 缺失有文字差异，状态徽章始终带文字，分布条带图例与数值。
- 焦点：所有可聚焦元素有 `:focus-visible` 描边；链接下划线偏移，避免与文字重叠。
- 动效：页面没有入场动画，也没有 `@keyframes`；`prefers-reduced-motion: reduce` 时把过渡/动画时长压到 0.001ms 并关闭平滑滚动。
- 对比度（headless 浏览器实测前景/背景亮度比）：浅色最低 5.33（表格表头、chip），深色最低 6.74，打印（浅色）最低 5.33，全部高于 AA 4.5。
- 打印：使用浅色真实色板、展开折叠块。

---

## 10. 安全设计

- **零外部资源**：无 `<link>`、`<img>`、`<iframe>`、`@import`、`url()`、CDN、字体文件；双击即可离线阅读。
- **vendor 区例外**：内嵌的 KaTeX 属于第三方代码（见第 6 节），不纳入应用区的 `innerHTML` 禁令；
  应用区脚本自身仍然不使用 `innerHTML` / `outerHTML` / `insertAdjacentHTML` / `document.write` / `eval`。
- **GitHub 内容一律不可信**：
  - 渲染脚本中 **没有** `innerHTML` / `outerHTML` / `insertAdjacentHTML` / `document.write` / `eval` / `new Function`。
  - 所有动态文本走 `textContent` 或 `document.createTextNode`；SVG 用 `createElementNS` + `setAttribute`。
  - 动态样式只写 `element.style.width`（数值百分比），不拼接 CSS 文本。
- **外链安全**：`safeUrl()` 只接受绝对 `http:` / `https:`；其他（`javascript:`、`data:`、`ftp:`、相对路径、无法解析）一律降级为带删除线的纯文本并提示「链接不可用」。所有真实链接统一 `target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"`，并带 `<meta name="referrer" content="no-referrer">`。
- **不构造 URL**：仓库名、任务 ID 等只作文本展示，不拼接成链接。
- **脚本安全**：渲染 JS 内不含 `<!--` 与 `</script` 字面量；数据由后端转义后注入，模板侧再解析为纯数据。

---

## 11. 自检方法（前端自查用，不属于后端测试）

1. **静态检查**：占位符出现次数为 1；无 `innerHTML` 等危险 API；HTML 标签配平；`node --check` 校验内联脚本语法；
   11 个 `<details>`、9 个带 `open`；统计口径无 `open`；JS 中只有 3 处 `.open` 赋值且都在 hash/打印处理里；
   无 `@keyframes` / `animation` / `transition` 声明；模板内不含 `sticky-bar` / `data-watermark` / `固定口径说明` / `footer-note`。
2. **渲染检查**（headless Edge）：

   ```powershell
   $edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
   & $edge --headless=new --disable-gpu --no-first-run --virtual-time-budget=4000 `
     --dump-dom "file:///C:/.../web/preview.html" > "$env:TEMP\preview.dom.html"
   ```

   在 dump 结果中确认：`is-unfilled` 已移除、提示卡片 `hidden`、9 个区块都有内容、样例数据的关键值（活动数字、趋势柱数、任务 ID、队列、年龄分布、AI 条目、长线程摘要、引用、质量说明）都出现；
   05 表头恰为「讨论 / 声明任务 ID / AI概括」，已移除的原生分类、顶层评论、回复、账号数、评论合计五列不再出现；
   样例中 `discussion 900101` 命中 `ai.items` 并显示其 `summary_zh`，`900102` 显示「未提供AI概括」。
3. **色板检查**：在浅色与深色两种模式下读取 45 个元素的**计算色值**（页面底色、卡片、表头、状态条、徽章、四根柱、图例、分布条、页脚、链接……），
   逐个与第 4 节的 ProofMesh 色值比对，要求完全相等；同时确认模板内没有 `rgb()` / `rgba()` / `hsl()` 与色板外色值。
4. **折叠契约检查**：
   - 初始状态：统计口径关闭、`details-tasks` 与 `details-queues` 关闭、其余 7 节打开、趋势数据表关闭；
   - 关闭任一区块不影响其他 details；
   - **外层 section 锚点回归**：先把 `#details-quality` / `#details-ai` 真正关闭（并断言已关闭），再设 `location.hash = '#sec-quality'` / `'#sec-ai'` 并派发 `hashchange`，断言对应 details 被展开；
   - details 自身锚点 `#details-refs` 与嵌套 `#trend-table`（先关闭整条链再导航）同样断言展开；
   - summary 可聚焦（`tabIndex >= 0` 且 `focus()` 生效）；
   - `beforeprint` 后全部展开，`afterprint` 后状态与打印前逐项一致，统计口径回到关闭；
   - **无 JS 变体**（剥离渲染脚本）下 11 个 details 仍存在、7 个 open、点击 summary 仍能原生切换。
   - 额外回归：默认折叠的 `#sec-tasks` / `#sec-queues` 也能被 hash 展开。

   > 回归测试必须先关闭目标再导航，否则断言会被「默认本来就是 open」掩盖；已用「还原修复」的方式验证该测试确实能捕获该缺陷。
5. **界面精简检查**：
   - `complete` / `ok` 状态：页面**没有**状态条（`#status-ribbon` 保持 `hidden`）、没有水印、没有常驻警告条、没有「固定口径说明」卡、没有页脚技术说明、页头没有「分页完整」徽章；
   - 去掉脚本源码与 `quality-notes` 卡（后端数据）后，UI 文案中不含「不是结论 / 不等于积压 / 仅作提示 / 不代表 / 请勿 / 未验证其内容 / 不确认成果」等防御话术；
   - `demo` / `provisional` / `incomplete` 仍显示徽章与一条短状态条。
6. **布局检查**：在多个宽度（1440 / 1100 / 820 / 390，iframe 内 320）注入探针，断言
   `documentElement.scrollWidth <= clientWidth`（无整页横向溢出）、无元素越界、无内容被裁切、
   窄屏表格切换为堆叠卡片、打印模拟下导航隐藏、SVG 文本标签无重叠。
7. **Markdown 与数学检查**（构造数据，headless Edge）：
   - 粗体/斜体/删除线、行内代码、fenced code、无序/有序列表、引用、链接、标题、表格；
   - `$...$`、`$$...$$`、`\(..\)`、`\[..\]` 四种定界符都产出 MathML，行内与显示容器区分；
   - 行内代码与 fenced code 中的 `$` 不渲染为数学；`\$` 与未闭合 `$` 保持字面量；
   - `javascript:` 链接降级为文本、KaTeX `\href` 被 `trust:false` 拦截、原始 HTML 显示为纯文本；
   - 空 `summary_zh` 显示占位；三处 AI 表面共用同一渲染器；
   - 剥离 vendor 脚本后数学回退为 `<code class="math-fallback">` 且保留 TeX 源码，Markdown 仍可用；
   - 超长显示公式在 320px 下无横向溢出、无裁切；
   - `performance.getEntriesByType('resource')` 为空，且无 `img`/`link`/`iframe`/`script[src]`。
8. **边界数据**：全空数组、AI disabled、无趋势、长标题 / 长任务 ID / 长摘要、`0` 与 `null`、
   未知状态、缺失整个区块、恶意 URL（`javascript:` / `data:` / `ftp:`）——全部应正常渲染且无异常。

已知的自检限制：headless 浏览器窗口宽度有下限（约 490px），真正的 320px 需要用 iframe 承载页面后测量；
打印样式通过「把 `@media print` 改写成 `@media screen`」的临时副本验证，真实打印时由 `beforeprint` 展开折叠块。

---

## 12. 维护提示

- 新增区块时：同步更新 `TEMPLATE.md` 的字段映射表与折叠契约表，并在 `web/preview.html` 上重新跑一遍自检。
- 不要在模板里引入外部资源或图表库；趋势图保持原生 SVG。
- 表格顺序一律保留后端给出的顺序，前端不做排序或二次筛选，避免与后端口径不一致。
- 修改状态文案时，同时更新「状态与徽章」表格。
- 新增颜色时只能引用第 4 节的 ProofMesh 色板 token；如需新色，先更新色板来源再同步本文件。
