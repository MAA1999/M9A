---
order: 10
icon: mdi:translate-variant
---

# 运行时文本国际化

M9A 的文本分两层：**界面文案**（任务名、选项、说明等，走 Project Interface V2 的 `$key` 机制，见[界面本地化](./i18n.md)）与**运行时文本**（任务执行过程中和游戏交互时出现的文本）。本文档是后者的总参考。

运行时文本按出现位置分为五类。

| 位置                    | 内容                               | 机制                         | 状态                                        |
| ----------------------- | ---------------------------------- | ---------------------------- | ------------------------------------------- |
| pipeline `focus`        | 节点通知/toast：任务进度与失败提示 | PI `$key` → `locales/*.json` | 已落地                                      |
| pipeline OCR `expected` | 识别游戏内文字                     | 简中书写 + 映射表展开        | 已接入一致性校验                            |
| agent 自定义 OCR        | 游戏内文字                         | 引用 pipeline 节点           | 按功能适配                                  |
| 物品名数据              | `data/combat/items.json`           | 五语 `names` 随数据提交      | 部分落地                                    |
| agent 提示与日志        | 任务动态信息                       | 按客户端语言显示             | [提示和诊断日志](#agent-用户提示和诊断日志) |

共同点：MaaFW 运行时只加载一份 pipeline，识别与显示是否正确取决于文本能否匹配/表达当前语言的内容，所以翻译不靠复制多份资源，而是各层就地解决。

## Focus 消息

pipeline 节点的 `focus` 字段是用户在客户端通知面板看到的第一手反馈（任务进度、失败原因与自救指引）。MaaFW PI v2 对 focus 模板支持 `$key` 解析——简写字符串与对象形态的 `content` 都支持：

```json
"Start1999Error": {
    "focus": {
        "Node.Action.Starting": "$Focus.Start1999Error"
    }
},
"CUB_LackOfMaterial": {
    "focus": {
        "Node.Recognition.True": {
            "content": "$Focus.CUB_LackOfMaterial",
            "display": ["log", "toast"]
        }
    }
}
```

规范：

- focus 文案一律写 `$Focus.<节点名>`；同一节点有多个事件时追加事件后缀区分；
- `<span>` 等展示标记放进 locale 值，不留在 pipeline；
- `tools/validate-i18n.mjs` 扫描全部 `resource/*/pipeline` 的 focus：出现非 `$key` 的中文直接报错，键缺失/孤儿键走与界面文案同一套校验。

## 翻译数据随仓库维护

OCR `expected` 的多语言方案：pipeline 保持单一版本，用工具把简中 `expected` 原地展开为五语数组（CN/TC/EN/JP/KR），不复制多份 pipeline，也不在 overlay 里逐语言重写识别字段。

展开依赖的翻译数据**全部随本仓库维护**，不依赖任何外部数据源：

- 展开所需的「简中 → 其他四语」映射表与展开后的五语 `expected` 都**提交在本仓库**；
- 映射表手工可编辑：修正译文、补充新文案都是普通 PR；
- 游戏版本更新带来新文本、出现同词异译或版本改名时，由维护者负责核对并补充映射表（见[版本更新维护清单](#版本更新维护清单)）。

也就是说，日常维护对普通贡献者是自洽的：改映射表或跑工具即可，`pnpm check` 保证 pipeline 与映射表的一致性。

## 数据契约：OCR 文本映射表

`tools/i18n/ocr_text.json` 是识别文本的唯一翻译数据源，手工可编辑。它只服务开发期的维护工具与校验，agent 运行时不读取，因此放在 `tools/` 下、不随发布包分发——与 `data/`（随包分发的运行时数据，如物品名）划清边界：

```json
{
    "texts": {
        "进入": {"tw": "進入", "en": "Enter", "jp": [
                "始める",
                "確認"
            ], "kr": "진입"},
        "显影罐": {"tw": "顯影罐", "en": "Penumbra Can", "jp": "現像液缶", "kr": "현상 탱크"}
    },
    "node_overrides": {
        "8bitLevelEntry": {"zh": "进入", "tw": "進入", "en": "Enter", "jp": "確認", "kr": "진입"}
    },
    "untranslatable": [
        "^挂载$",
        "售",
        "市场(.*| 雏)形"
    ],
    "excluded_keys": [
        "language_90001002",
        "language_90016102"
    ]
}
```

- `texts` 以简中原文（换行与空白归一化后）为键，值为 tw/en/jp/kr 四语；简中即键本身，不重复存储；
- 每种语言的值可以是字符串或候选数组。任一候选都能触发匹配，需核对同词异译的使用场景。
- 用 `node_overrides` 按节点名覆盖整行，可填一行或多行，优先于 `texts`。例如日服机台入口 `p_8bit_overseas__txt_enter` 的「进入」对应「確認」，所以 `8bitLevelEntry` 只用该日文译法。
- 英文存**纯文本**；`(?i)` 忽略大小写、词间空格放宽为 `\s*` 的正则化由工具在展开时统一生成；所有映射值写入 expected 前都会做正则转义（MaaFW 按 regex 校验/匹配 expected 项）；
- `untranslatable` 登记没有全局译文的文本，包括正则、截断片段和动态提示。工具先查 `node_overrides` 和 `texts`，均未命中时才按原文保留。
- `m9a-sync` 根据国际服 `json_party_ai.json` 的实际引用过滤派对机器人昵称。`language_9*` 中也有界面文本。人工 `excluded_keys` 另外排除不适用于当前节点的译法，例如「提升」对应的「+」和「确认」对应的「Exit」。若最后一条译文被移除，工具仍按 `@i18n-src` 还原原文并校验。
- 修正某语言的译文直接改表走普通 PR，无需任何特殊流程。

### 截断、换行和同名文本

先在解包仓库运行 `uv run r1999 m9a-sync ../M9A --dry-run`。报告的 `fragments` 列出未覆盖的节点、命中数和最多五条候选，`ui_references` 列出可用的控件名。即使只命中一条，也要核对实际界面。主界面「角色」对应 `p_mainview_actor` 的 Crew，其他界面的 Character、People 不应混入。

1. 在节点的 `@i18n-src` 中写完整简中原文。例如角色入口写 `["角色"]`。用 `ocr_aliases` 绑定已核对的 ID，每个节点可填单行或多行。

    ```json
    {
        "EnterCharacter": {
            "key": "language_90001248",
            "zh": [
                "角",
                "色"
            ]
        }
    }
    ```

2. 运行 `m9a-sync`。解包侧更新 `ocr_sources` 的五语全文，保留人工维护的 `ocr_aliases`。绑定的 ID 被排除、缺失或原文改变时，先核对来源再同步。日常修改已有别名只需在 M9A 运行 `node tools/i18n/sync-ocr.mjs`。
3. 为每种语言选择有辨识度的短语。检查同一 `next` 中的竞争节点，避免短词抢先命中。需要保留数值捕获或否定条件的正则单独维护。

MaaFW 在 OCR 结果中搜索子串。同一组 `expected` 里已有 `数量限定` 时，工具会省去 `数量限定:`，因为前者也能命中带冒号的文本。映射表和 `@i18n-src` 保留全文，计算 ROI 时仍计入完整译文。移除短别名后重新展开即可恢复长文本。

工具仅比较同一个 OCR 条件内的字面量。手写正则和带词边界的英文模式不参与比较。设置了 `condition` 或 `order_by: "Expected"` 时保留长短候选，以免影响捕获值或匹配顺序。

## 同步工具

工具在 `tools/i18n/sync-ocr.mjs`，消费上面的映射表：

```bash
node tools/i18n/sync-ocr.mjs            # 按映射原地展开/重写 base pipeline 的 OCR expected
node tools/i18n/sync-ocr.mjs --check    # dry-run 校验，已接入 pnpm check（check:ocr）
```

- **expand**：JSONC 感知的原位替换——注释与排版保留；重复运行幂等；
- **check**：expected 与映射展开结果不一致、或出现映射之外且未登记的简中文本时直接失败。

### 判定与写回规则

- OCR 节点判定：`recognition == "OCR"` 或 `recognition.type == "OCR"`；Or/And 复合识别的 `any_of`/`all_of` 子识别（含嵌套）同样纳入；
- `expected` 取值位置依次为 `recognition.param.expected` → `recognition.expected` → 节点级 `expected`；字符串与字符串数组都接受，写回统一展开为数组；
- 按映射展开五语；跨语种相同文本去重，缺失语种跳过；
- 写回时在数组上方保留一行 `// @i18n-src: ["原文", ...]` 注释，固化作者的原始意图：重跑时从注释重建，映射变更后旧的展开产物不会残留；
- 作者手写的非映射项（正则、数字等）原样保留在数组中；
- `check:ocr` 检查 `tasks/**` 的 `pipeline_override` 中字符串和数组形式的 `expected`。任务文件是严格 JSON，需直接写入去重后的候选数组。对于绑定了语言 ID 的节点，校验器也能根据覆盖简中全文的短别名查找译文。例如 `WaitReplay` 写入「复现」后仍需包含其他语言的候选。纯数字、计数正则等可保留为字符串。

### ROI 扩宽

对于固定矩形 `roi`，工具按最长译文与原文的显示宽度比例计算增量，并将右边界限制在 1280 以内。形如 `[0, 0, w, 0]` 的非负宽度增量由工具维护。译文缩短时也会重算，`--check` 会报告过宽和过窄的结果。带位移、高度变化或负宽度的手调偏移保持原值。

字符串 `roi` 取前置识别的结果框，尺寸只能在运行时确定。工具只展开文本，保留该节点实测的 `roi_offset`。例如 `SoldOutTinyGlobe(1)` 在商品名识别框上方查找售罄标记。

### `@i18n-skip` 逃生口

确需保留正则/片段形态、不参与翻译的节点，在 `expected` 数组内部写注释跳过：

```json
"expected": [
    // @i18n-skip 截断匹配，整句反查无意义
    "^售"
],
```

注释须写在数组括号以内；命中后整个节点不再被工具触碰，check 也不再要求其可展开。

## 物品名五语

`data/combat/items.json` 以五语 `names` 直接提交（数十种材料的短名，随发布包分发）。新增物品、版本改名核对由维护者负责，以普通 PR 合入；新增物品时保持既有品质分组与排序。

## 编写规范

新增或修改 pipeline 时：

- OCR `expected` 默认写**完整的简中文本**，由工具按映射展开，不要手写五语数组；
- 截断文本优先使用 `ocr_aliases`。确需跳过展开时才加 `@i18n-skip`，并注明原因；
- focus 文案一律 `$Focus.<节点名>`，并在 `locales/*.json` 补齐所有已声明语言；
- 不要在外服 overlay 里写单语 `expected` 或单语 focus——它会覆盖回单语，破坏 base 的多语数组；
- 映射表里没有的新文本，先补映射再跑展开，check 会拦截遗漏；
- 生成型 pipeline（`tools/pipeline-generate/`）在生成器内维护五语 `names` 映射，直接烘焙多语 `expected`，并对缺翻译直接报错。

## 与外服 overlay 的分工

base 展开后，`resource/global_*/pipeline` 与 `resource/tw/pipeline` 只保留**与语言无关的区域差异**：启动包名、入口 action、渠道资源选择等。识别字段与 focus 一律不进 overlay。

## 版本更新维护清单

游戏版本更新、出现新界面文本时：

1. **维护者**：核对并补充映射表（新文案的五语译文、同词异译裁决、版本改名核对），提交映射 diff；
2. **所有贡献者**：跑 expand 写回 pipeline，review diff；
3. 新物品名合回 `items.json`；
4. `pnpm check` 与 `pnpm check:py` 通过后随版本适配 PR 提交。

## Agent 自定义 OCR

需要匹配游戏文案时，在 pipeline 定义 OCR 节点，Python 通过 `context.run_recognition` 调用。以完全归纳法为例，两页研究员卡片共用 `CIResearcherBlocked`、`CIResearcherRecruit` 和 `CIResearcherPrice`。Python 只覆盖卡片的 `roi`，不覆盖 `expected`。前两个节点通过 `node_overrides` 限定评级和招募的五语候选，价格节点用数字正则。

直接构造的 `JOCR` 不经过 `sync-ocr`。完全归纳法对任务描述的策略匹配仍依赖简中，其他语言可能回退到通用策略。

## Agent 用户提示和诊断日志

客户端显示语言与游戏语言可以不同。给用户的进度和失败提示应按 `PI_CLIENT_LANGUAGE` 选择译文。排障日志保留原文，OCR 继续按游戏画面匹配候选。

## 边界与已知限制

下列节点已配置候选。外服的文字裁切、换行和实机命中仍需分语言验证。

| 场景                                                               | 识别依据                                           |
| ------------------------------------------------------------------ | -------------------------------------------------- |
| `CUB_LackOfMaterial`                                               | 「材料不足」及带物品名的不足提示                   |
| `all_in`、`psychube`、`eat_candy` 和 `WaitReplay` 任务覆盖         | 区分「行为复现」与「行为复现中」，保留简中截断匹配 |
| `NoTinyGlobe(1)`、`NoEnlightenmentI/II`、`ODR_ShopSingleCompleted` | 「商品已售罄」提示，英文为 Sold Out                |
| `LimboStageRightest`、`LucidscapeFlagInAwards`                     | 去掉动态关卡编号的标题前缀                         |
| `AP_UnlockInsufficientCanister`、`AP_NavInsufficientCanister`      | 按各语言的物品不足提示填入显影罐名称               |

- 模板图与 ROI 初值仍需模拟器实拍（1280x720 基准），工具只在已有 ROI 上扩宽；
- 映射表只收录出现过的文本；新文本在补充映射之前会被 check 拦截，属于预期行为；
- 掉落概率等服务端权威数据不在范围内，映射与物品名只覆盖名称与声明性数据；
- 映射表的语境消歧（同词异译）由维护者在更新映射表时裁决，贡献者发现译文与实际界面不符时，优先用 `node_overrides` 修正；
- **外服版本滞后**：国服先上的新文案（如新活动小游戏）在外服客户端尚未上线时，解包语言表里没有其五语译文，会先登记为 `untranslatable`（CN 单语）；等外服发布包含该文案的版本后，解密其语言表并执行 `m9a-sync --lang-dir <新语言表>`，即可自动转为五语映射，无需手工补译。

## 落地状态

- **focus 消息**：已落地（`$Focus.*` 共 43 条，校验已接入 `pnpm check`；该层已在 main 由 #1034 独立完成）；
- **OCR 映射表与同步工具**已接入 `pnpm check`。运行 `pnpm check:ocr` 查看当前校验的 OCR 单元数。该检查覆盖生成内容的一致性，识别效果需在对应语言客户端实测。
