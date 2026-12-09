# 第三方许可（web/）

## KaTeX 0.19.1

- 版本：`0.19.1`（固定版本，来自 npm `katex@0.19.1`）
- 来源：<https://registry.npmjs.org/katex/-/katex-0.19.1.tgz>，取 `dist/katex.min.js`
- npm integrity：`sha512-jG8uKntjSEcm2EpQOh0XturpPuuC9r3Sq5HLHdsFdWZT27E672SF19QEi+of0/YeOy15lDgRhKvr5614uRrEfA==`
- sha256（内嵌文件）：`fa140498b8cfc8302cbe5e7cb1bdbc1f952bc38b3fa258ede09e73edbf9a74bc`
- 内嵌位置：`web/report.template.html` 中 `<!-- ===== VENDOR ZONE ===== -->` 与
  `<!-- ===== END VENDOR ZONE ===== -->` 之间的 `<script id="vendor-katex">`，原样内嵌、未修改。
- 用途：仅把 TeX 渲染为 MathML（`output: 'mathml'`、`trust: false`、`throwOnError: false`）；
  不加载字体、CSS、图片、source map，也不发起任何运行时网络请求。
- 该文件位于 vendor 区；应用区代码不使用 `innerHTML` 等危险 API（见 TEMPLATE.md 第 10 节）。

### LICENSE

```
The MIT License (MIT)

Copyright (c) 2013-2020 Khan Academy and other contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

```
