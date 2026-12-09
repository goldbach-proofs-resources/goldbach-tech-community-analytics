# 日报模板说明（web/report.template.html）

本文件由前端（MiniMax）维护，描述日报模板的占位符契约、渲染规则、自检方法与可访问性/安全设计。
后端（Kimi）只需按「占位符契约」替换数据，不需要理解模板内部结构。

| 文件 | 所有者 | 说明 |
| --- | --- | --- |
| `web/report.template.html` | 前端 | 唯一模板，单文件，CSS/JS 全内联 |
| `web/TEMPLATE.md` | 前端 | 本说明 |
| `web/preview.html` | 前端 | 用 `examples/report.sample.json` 注入生成的视觉自检文件，**不是**生产产物 |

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

| 数据字段 | 渲染位置 | 备注 |
| --- | --- | --- |
| `schema_version` | 页脚、数据质量 → 报告元信息 | |
| `report.title` | `<h1>`、`document.title` | 长标题自动换行 |
| `report.repo` / `date` / `timezone` | 页头 eyebrow、统计窗口标签 | repo 只作文本展示，不拼 URL |
| `report.window_start_utc` / `window_end_utc` | 页头「统计窗口」 | 换算到报告时区，并保留 UTC 原文 |
| `report.collection_started_at` / `collection_finished_at` | 页头「采集区间」 | 自动计算用时 |
| `report.generated_at` | 页头「生成时间」、页脚 | |
| `report.report_version` / `supersedes` | 页头徽章 + 元信息 | `supersedes` 非空时显示「修订版 · 替代 vN」 |
| `report.status` | 状态条、徽章、水印、常驻口径条 | 见第 3 节 |
| `activity.*` | 01 活动事实（7 张卡片） | 另加 1 张「评论合计」派生卡片 |
| `trend[]` | 02 近 7 日趋势（两张原生 SVG + 数据表） | |
| `task_attribution.*` | 03 标题任务 ID 分桶（分布条 + 图例 + 合计交叉核对） | |
| `tasks[]` | 03 声明任务活动表 | 保留后端顺序 |
| `queues.no_non_author_response_24h[]` | 04 无响应队列表 | |
| `queues.open_issue_age` | 04 open Issue 年龄分布条 | |
| `queues.stale_open_issues[]` | 04 停滞候选表 | |
| `high_activity_threads[]` | 05 评论增量较高讨论表 | 保留后端顺序，不二次排序 |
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
| 趋势合计 | 每日 `comments_new + replies_new` | 趋势数据表、图注 |
| 任务 / 高增量评论合计 | `new_top_level_comments + new_replies` | 两张表的迷你条 |

任一组成字段缺失时，派生值显示 `—` 而不是 `0`。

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

## 3. 状态、徽章与水印

| `report.status` | 徽章 | 水印 | 状态条 |
| --- | --- | --- | --- |
| `demo` | 示例数据 | 示例数据 | 示例数据：本页数字来自虚构样例…… |
| `provisional` | 临时数据 | 临时数据 | 临时数据：当前采集未能证明完整覆盖全部嵌套回复…… |
| `incomplete` | 数据不完整 | 数据不完整 | 数据不完整：采集未能覆盖全部内容…… |
| `ok` / `final` / `complete` / `production` | 正式数据 | 无 | 正式数据：采集与分页均已完成。 |
| 其他 / 缺失 | 状态：<原值> / 状态未提供 | 非正式数据（未知状态时） | 说明模板未内置该状态 |

- `quality.pagination_complete === false` 时额外加「分页不完整」红色徽章，并在状态条末尾追加说明。
- 水印是 CSS 伪元素文本（`body::before` + `content: attr(data-watermark)`），不使用任何图片；固定定位、不拦截点击、打印时降低不透明度。
- 三条口径提示始终可见：页头「阅读口径」面板 + 滚动时常驻的顶部口径条（活动 ≠ 研究进展 / 声明任务关联未验证 / AI 仅辅助）。
- 状态只影响视觉强度，不改变任何数字。

---

## 4. 响应式与打印

| 宽度 | 行为 |
| --- | --- |
| ≥ 980px | 活动卡片 4 列；趋势图左右两栏；表格原样 |
| 720–980px | 活动卡片 2 列；趋势图单列；宽表在 `.table-wrap` 内横向滚动（页面本身不横向溢出） |
| ≤ 720px | 表格改为卡片式堆叠（每个单元格用 `data-label` 显示列名）；口径条切换为单行紧凑文案 |
| ≤ 480px | 活动卡片与元信息单列 |

打印（`@media print`）：

- 强制浅色变量、去掉阴影、隐藏章节导航与常驻口径条（口径面板仍在页头）。
- `break-inside: avoid` 作用于卡片、表格行、图表。
- `beforeprint` 事件会展开所有 `<details>`（趋势数据表），`afterprint` 恢复原状。
- 带 `print-url` 类的链接在打印时追加 `(URL)`，便于纸质追溯。

---

## 5. 重新生成 `web/preview.html`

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

marker = ("<!-- preview.html: generated from examples/report.sample.json for visual checks only. "
          "All numbers are fictional sample data (report.status = demo). -->\n")
doctype = "<!DOCTYPE html>\n"
assert rendered.startswith(doctype)
PREVIEW.write_text(doctype + marker + rendered[len(doctype):], encoding="utf-8", newline="\n")
```

PowerShell：

```powershell
python "$env:TEMP\inject_preview.py"
```

预览文件与后端真实产物的唯一差别是 DOCTYPE 后的那行注释；样例 `status = "demo"`，
所以预览页自带「示例数据」水印、徽章与状态条，**不会**被误认为真实统计。

---

## 6. 可访问性设计

- `<html lang="zh-CN">`、跳到正文链接（`.skip-link`，聚焦时可见）、`header` / `nav` / `main` / `footer` 地标、每个区块 `aria-labelledby` 指向自己的 `h2`。
- 标题层级连续（`h1` → `h2` → `h3`/`h4`），章节序号 `01–09` 对读屏隐藏（`aria-hidden`）。
- 表格：`<caption>`、`scope="col"`；窄屏堆叠时列名通过 `::before` + `data-label` 显示，表头用视觉隐藏而非 `display:none`，保留读屏语义。
- 图表：`<svg role="img" aria-label>` + 内部 `<title>` / `<desc>`；每根柱子有 `<title>` 原生提示；同时提供完整数据表（`<details>`）。
- 数字与状态都不只靠颜色表达：0 / 缺失有文字差异，状态徽章始终带文字。
- 焦点：所有可聚焦元素有 `:focus-visible` 描边；链接下划线偏移，避免与文字重叠。
- 动效：页面没有入场动画；`prefers-reduced-motion: reduce` 时把过渡/动画时长压到 0.001ms 并关闭平滑滚动。
- 对比度（已用 headless 浏览器实测前景/背景亮度比）：正文 ≥ 5.1、表格表头 7.0、状态徽章 6.85、图表脚注 5.6，深色模式与打印模式全部 ≥ 6.7。
- 打印：强制浅色、展开折叠块、保留水印（降低不透明度）。

---

## 7. 安全设计

- **零外部资源**：无 `<link>`、`<img>`、`<iframe>`、`@import`、`url()`、CDN、字体文件；双击即可离线阅读。
- **GitHub 内容一律不可信**：
  - 渲染脚本中 **没有** `innerHTML` / `outerHTML` / `insertAdjacentHTML` / `document.write` / `eval` / `new Function`。
  - 所有动态文本走 `textContent` 或 `document.createTextNode`；SVG 用 `createElementNS` + `setAttribute`。
  - 动态样式只写 `element.style.width`（数值百分比），不拼接 CSS 文本。
- **外链安全**：`safeUrl()` 只接受绝对 `http:` / `https:`；其他（`javascript:`、`data:`、`ftp:`、相对路径、无法解析）一律降级为带删除线的纯文本并提示「链接不可用」。所有真实链接统一 `target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"`，并带 `<meta name="referrer" content="no-referrer">`。
- **不构造 URL**：仓库名、任务 ID 等只作文本展示，不拼接成链接。
- **脚本安全**：渲染 JS 内不含 `<!--` 与 `</script` 字面量；数据由后端转义后注入，模板侧再解析为纯数据。

---

## 8. 自检方法（前端自查用，不属于后端测试）

1. **静态检查**：占位符出现次数为 1；无 `innerHTML` 等危险 API；HTML 标签配平；`node --check` 校验内联脚本语法。
2. **渲染检查**（headless Edge）：

   ```powershell
   $edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
   & $edge --headless=new --disable-gpu --no-first-run --virtual-time-budget=4000 `
     --dump-dom "file:///C:/.../web/preview.html" > "$env:TEMP\preview.dom.html"
   ```

   在 dump 结果中确认：`is-unfilled` 已移除、提示卡片 `hidden`、9 个区块都有内容、样例数据的关键值（活动数字、趋势柱数、任务 ID、队列、年龄分布、AI 条目、长线程摘要、引用、质量说明）都出现。
3. **布局检查**：在多个宽度（1440 / 1100 / 820 / 390，iframe 内 320）注入探针，断言
   `documentElement.scrollWidth <= clientWidth`（无整页横向溢出）、无元素越界、无内容被裁切、
   窄屏表格切换为堆叠卡片、打印模拟下导航与口径条隐藏。
4. **边界数据**：全空数组、AI disabled、无趋势、长标题 / 长任务 ID / 长摘要、`0` 与 `null`、
   未知状态、缺失整个区块、恶意 URL（`javascript:` / `data:` / `ftp:`）——全部应正常渲染且无异常。

已知的自检限制：headless 浏览器窗口宽度有下限（约 490px），真正的 320px 需要用 iframe 承载页面后测量。

---

## 9. 维护提示

- 新增区块时：同步更新 `TEMPLATE.md` 的字段映射表，并在 `web/preview.html` 上重新跑一遍自检。
- 不要在模板里引入外部资源或图表库；趋势图保持原生 SVG。
- 表格顺序一律保留后端给出的顺序，前端不做排序或二次筛选，避免与后端口径不一致。
- 修改状态文案时，同时更新「状态、徽章与水印」表格。
