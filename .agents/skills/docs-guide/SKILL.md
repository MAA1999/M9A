---
name: docs-guide
description: >-
    M9A 文档与 Markdown 编写指南：中英文文档要一起改、VuePress Theme Plume 语法、
    Prettier 格式化与检查、提交前自查。在新增、修改、翻译、审查任何 .md 文件时使用。
---

# M9A 文档编写指南

适用于 `docs/**`、根目录 `README*.md`，以及各目录下的 `README.md`。

## 中英双语同步

`docs/zh_cn/**` 与 `docs/en_us/**` 原则上按相同路径一一对应，都由人工维护，没有自动翻译。少数文档暂无英文版（如 `protocol/auto-promotion.md`），新增或修改时按需补齐。

- 新增、修改、删除文档时，在同一个改动里把中英文两份都改好；错字、链接、格式这类小改也一样。
- 根目录 `README.md` 与 `README.en.md` 同理。
- 新增开发者文档时，中英文 `develop/README.md` 的索引都要登记。
- 英文版与中文版逐一对应：标题、段落、列表、表格、代码块、提示块的数量与顺序一致，不多不少。
- 翻译正文、标题、表格和代码块里的注释；代码、节点名、字段、路径、命令，以及游戏内文字（OCR 的 `expected`、物品名、截图文件名等）保持原样。

## 目录约定

- 开发者文档放 `docs/<lang>/develop/`，用户手册放 `docs/<lang>/manual/`，协议文档放 `docs/<lang>/protocol/`。
- 新建页面必须带 front matter，否则不会进导航。参考同目录已有文件的 `order` / `icon`：

```markdown
---
order: 8
icon: mdi:format-align-left
---
```

## VuePress Theme Plume 语法

文档由 [VuePress Theme Plume](https://theme-plume.vuejs.press) 构建，完整写法见 [文档编写](../../../docs/zh_cn/develop/doc.md)（英文版 [Documentation Writing](../../../docs/en_us/develop/doc.md)）。

- 提示框用容器 `::: note|info|tip|warning|caution|details`，用 `:::` 闭合；容器尽量不互相嵌套。
- 选项卡用 `::: tabs` + `@tab 标题`；文件树用 `::: file-tree`。
- 代码块指定语言；支持 `{行号}` 高亮与 `:文件名`。
- 还支持 Mermaid、KaTeX、卡片组件等，详见官方文档。

## 图片

- 图片上传到公共仓库 [M9A-WEB](https://github.com/MAA1999/M9A-WEB/tree/main/docs/.vuepress/public/images) 的对应子目录，不要提交进 M9A 仓库。
- 引用路径为 `/images/<子目录>/<文件名>`，例如 `![步骤](/images/zh-cn/xxx.png)`。
- 用小写字母加连字符命名，PNG/WebP，尽量小于 500KB，并写有意义的 alt 文本。

## 写作约定

- 节点名、字段、路径、命令、标识符写成行内代码，这样 `_` 不会被当成强调，`<…>` 不会被当成 HTML 标签。
- 一个段落写在一行里，不按宽度手动折行：中文段落中间的换行在渲染后会变成空格。
- 粗体用 `**…**`，斜体用 `_…_`；链接用相对路径，如 `./custom.md`、`../manual/faq.md`。
- 内容以代码和实际运行结果为准，拿不准的地方标出来，不要编。
- 表格单元格里的 `|` 写成 `\|`；代码围栏都写上语言。

## 格式化与检查

- Markdown 由 **Prettier** 统一格式化：`pnpm format` 写入，`pnpm format:check` 只检查。
- `pnpm check` 的第一步就是 `format:check`（对 `.` 下所有 Prettier 能识别的文件，含 `.md`），所以任何 .md 改动都必须 Prettier 干净。
- `docs/.markdownlint.yaml` 是给 VSCode 的 `DavidAnson.vscode-markdownlint` 插件用的风格约定，**CI 不跑 markdownlint**；以 Prettier 结果为准。
- 提交前自查：
    1. 中英文都改了；
    2. 跑 `pnpm format`，用 `git diff` 看它改了什么；
    3. `pnpm format:check` 通过；
    4. 只改文档时不需要跑 `pnpm check:py`。

## 提交

文档改动的提交用 `docs:`；skill 与 AI 提示词用 `chore:`（`.github/cliff.toml` 目前没有单独的 `ai` 分组，写 `ai:` 会落进自动生成的 `Ai` 小节）。

## 编写 skill

- 放在 `.agents/skills/<name>/SKILL.md`，frontmatter 写 `name`（与目录名一致）和 `description`（写清做什么、什么时候用，AI 靠它决定是否加载）。
- skill 主要给 AI 读，结构清楚、指令明确优先；同样受上面的格式化约束。
- 给 AI 套用的输出模板放在外层 4 个反引号的 `markdown` 代码块里。
