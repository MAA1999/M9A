// OCR expected 五语展开与校验（契约见 docs/*/develop/runtime-text-i18n.md）。
//
//   node tools/i18n/sync-ocr.mjs            原地写回 resource/base/pipeline
//   node tools/i18n/sync-ocr.mjs --check    dry-run：有未展开/未收录文本则失败（pnpm check 用）
//
// 映射表 tools/i18n/ocr_text.json：texts 以归一化简中原文为键，值为 tw/en/jp/kr
//（每种语言可为字符串或候选数组，展开时全部进入 expected）；node_overrides 按节点
// 覆盖整行；untranslatable 是刻意保留单语的正则/截断片段。英文在展开时统一转为
// (?i) + 词间 \s* + 词边界 \b 的宽松正则；官方值里的富文本标记（<alpha=#..> 等）
// 渲染后不存在于 OCR 文本，展开前剥离。Or/And 复合识别的 any_of/all_of 子识别（含嵌套）同样展开。
// JSONC 感知：经 jsonc-parser 语法树偏移原位替换，注释与排版保留，重复运行幂等。
import {readFileSync, writeFileSync, readdirSync} from "node:fs";
import {join} from "node:path";
import {createRequire} from "node:module";

const require = createRequire(import.meta.url);
const {parseTree} = require("jsonc-parser");

const CHECK = process.argv.includes("--check");
const PIPELINE_DIR = "resource/base/pipeline";
const MAPPING_FILE = "tools/i18n/ocr_text.json";
const SCREEN_WIDTH = 1280;
const SKIP_MARKER = "@i18n-skip";
const CJK = /[Ⅰ-ⅿ⺀-⻿　-〿㐀-䶿一-鿿豈-﫿＀-￯]/;

// ---------------------------------------------------------------- 映射表

const mapping = JSON.parse(readFileSync(MAPPING_FILE, "utf8"));
const {texts, node_overrides: nodeOverrides, untranslatable} = mapping;
const untranslatableSet = new Set(untranslatable);

// 英文候选混入中日韩字符时，提示核对来源，避免把同名词条的译文写入资源。
function mappingSanityProblems() {
    const out = [];
    for (const [
        zh,
        row,
    ] of Object.entries(texts)) {
        for (const v of asList(row.en)) {
            if (CJK.test(v)) out.push(`mapping ${zh} -> en「${v}」含中日韩字符，请核对翻译来源`);
        }
    }
    return out;
}

// task 是严格 JSON，无法写 @i18n-src。按 pipeline_override 节点检查字符串和数组。
function taskExpectedProblems() {
    const out = [];
    const walk = (node, file, nodeName = "") => {
        if (!node || typeof node !== "object") return;
        for (const [
            key,
            value,
        ] of Object.entries(node)) {
            if (key === "pipeline_override" && value && typeof value === "object") {
                for (const [
                    name,
                    override,
                ] of Object.entries(value))
                    walk(override, file, name);
            } else if (key === "expected") {
                const items = asList(value);
                const translated = new Set();
                for (const item of items) {
                    if (typeof item !== "string" || translated.has(item)) continue;
                    const zh = normalizeText(item);
                    const row = lookupRow(nodeName, zh);
                    if (!row) {
                        if (CJK.test(zh) && !untranslatableSet.has(zh))
                            out.push(`${file}: ${nodeName} 的 expected「${item}」未收录`);
                        continue;
                    }
                    for (const {out: expanded} of expandRow(zh, row)) {
                        translated.add(expanded);
                        if (!items.includes(expanded))
                            out.push(`${file}: ${nodeName} 的 expected「${item}」缺少展开项 ${expanded}`);
                    }
                }
            } else walk(value, file, nodeName);
        }
    };
    for (const file of walkJsonFiles("tasks")) walk(JSON.parse(readFileSync(file, "utf8")), file);
    return out;
}

function normalizeText(text) {
    return text.replace(/\r\n?/g, "\n").trim().replace(/\s+/g, " ");
}

function escapeRegexLiteral(text) {
    return text.replace(/[\\.^$*+?{}[\]|()]/g, "\\$&");
}

// 官方值里的富文本标记（<alpha=#00>、<nobr> 等）渲染后不存在于 OCR 文本
function stripTags(text) {
    return text.replace(/<[^>]*>/g, "");
}

// 英文转 (?i) 忽略大小写、词间空格放宽为 \s* 的宽松正则。regex_search 是**子串匹配**：
// 首尾都要加 \b 词边界——只加尾部时「Start\b」会命中「Restart」、「Select\b」会命中
// 「Deselect」、「Go\b」会命中「Cargo」；首部在首字符是字母/数字时才加。
function englishOcrRegex(text) {
    const tokens = text.match(/[A-Za-z0-9]+|[^A-Za-z0-9\s]+/g);
    if (!tokens) return "";
    const lead = /^[A-Za-z0-9]/.test(text) ? "\\b" : "";
    const trail = /[A-Za-z0-9]$/.test(text) ? "\\b" : "";
    return `(?i)${lead}${tokens.map(escapeRegexLiteral).join("\\s*")}${trail}`;
}

function asList(value) {
    if (value === undefined || value === null || value === "") return [];
    return Array.isArray(value) ? value.filter((v) => v) : [value];
}

// 一行映射 -> expected 五语条目 [{out, width}]：out 是写入 expected 的正则串，
// width 是按剥离标记后的原文测得的显示宽（正则元字符与 (?i)/\s* 不占渲染宽度）。
// zh 即键本身，跨语种去重，缺失语种跳过。raw=true 用于识别历史版本的产物。
function expandRow(zh, row, raw = false) {
    const out = [];
    const seen = new Set();
    const push = (display, value) => {
        if (value && !seen.has(value)) {
            seen.add(value);
            out.push({out: value, width: displayWidth(display)});
        }
    };
    push(zh, zh);
    // MaaFW 把 expected 项按正则校验/匹配，映射值来自官方纯文本，统一转义；
    // 英文另走 (?i) 宽松正则（内部已转义）。raw=true 用于识别历史版本的产物。
    for (const value of asList(row.tw)) push(stripTags(value), raw ? value : escapeRegexLiteral(stripTags(value)));
    for (const value of asList(row.en)) {
        const display = stripTags(value);
        push(display, englishOcrRegex(display));
        if (raw) {
            // 历史版本的英文正则没有 \b 词边界，deExpand 需要一并识别为旧产物
            const legacy = englishOcrRegex(display).replace(/\\b$/, "");
            push(display, legacy);
        }
    }
    for (const value of asList(row.jp)) push(stripTags(value), raw ? value : escapeRegexLiteral(stripTags(value)));
    for (const value of asList(row.kr)) push(stripTags(value), raw ? value : escapeRegexLiteral(stripTags(value)));
    return out;
}

function lookupRow(nodeName, zh) {
    const override = nodeOverrides[nodeName];
    const rows = Array.isArray(override) ? override : override ? [override] : [];
    for (const row of rows) {
        if (row.zh === zh) return row;
    }
    return texts[zh] ?? null;
}

// ---------------------------------------------------------------- 显示宽度

// 宽字符（CJK/假名/谚文/全角）按 2 列计，近似 east_asian_width 的 W/F
const WIDE =
    /[\u1100-\u115F\u2E80-\u303E\u3041-\u33FF\u3400-\u4DBF\u4E00-\u9FFF\uA000-\uA4CF\uA960-\uA97F\uAC00-\uD7A3\uF900-\uFAFF\uFE10-\uFE19\uFE30-\uFE6F\uFF00-\uFF60\uFFE0-\uFFE6]/;

function displayWidth(text) {
    let width = 0;
    for (const ch of text) width += WIDE.test(ch) ? 2 : 1;
    return width;
}

// ---------------------------------------------------------------- JSONC 定位

function prop(objNode, key) {
    for (const member of objNode.children ?? []) {
        if (member.children?.[0]?.value === key) return member.children?.[1];
    }
    return undefined;
}

// 返回成员节点（含 key 与 value），prop() 只返回值节点
function propMember(objNode, key) {
    for (const member of objNode.children ?? []) {
        if (member.children?.[0]?.value === key) return member;
    }
    return undefined;
}

// 收集节点上所有待展开的 expected 单元：主识别 + Or/And 复合识别的 any_of/all_of
// 子识别（含嵌套复合）。每个单元自带 recNode（roi 所在的识别对象），子识别不回退
// 节点级 roi。
function collectUnits(body) {
    const units = [];
    const walk = (recNode, container, allowBodyRoi, depth) => {
        if (!recNode || depth > 8) return;
        if (recNode.type === "string") {
            // 简写 recognition: "OCR"——expected 在容器层（顶层为节点级，子层为 item 级）
            if (recNode.value === "OCR") {
                const m = propMember(container, "expected");
                if (m) units.push({member: m, recNode: null, allowBodyRoi});
            }
            return;
        }
        if (recNode.type !== "object") return;
        const type = prop(recNode, "type")?.value;
        if (type === "OCR") {
            const param = prop(recNode, "param");
            const m =
                (param?.type === "object" ? propMember(param, "expected") : undefined) ??
                propMember(recNode, "expected") ??
                (allowBodyRoi ? propMember(container, "expected") : undefined);
            if (m) units.push({member: m, recNode, allowBodyRoi});
            return;
        }
        if (type === "Or" || type === "And") {
            const param = prop(recNode, "param");
            for (const key of [
                "any_of",
                "all_of",
            ]) {
                const list = prop(param ?? {}, key);
                for (const item of list?.type === "array" ? list.children : []) {
                    if (item?.type !== "object") continue;
                    walk(prop(item, "recognition"), item, false, depth + 1);
                }
            }
        }
    };
    walk(prop(body, "recognition"), body, true, 0);
    return units;
}

// 字符串 roi 是前置识别的结果框，运行前无法得知尺寸。只处理固定矩形，保留手调位移。
function roiWidthEdit(unit, body, widths) {
    const param = unit.recNode && prop(unit.recNode, "param");
    const container = param && prop(param, "roi") ? param : unit.allowBodyRoi ? body : null;
    if (!container) return null;
    const roi = prop(container, "roi");
    const offset = prop(container, "roi_offset");
    const isRect = (node) =>
        node?.type === "array" && node.children.length === 4 && node.children.every((n) => n.type === "number");
    if (!isRect(roi)) return null;
    if (offset && (!isRect(offset) || offset.children.some((n, i) => (i === 2 ? n.value < 0 : n.value !== 0))))
        return null;

    const x = roi.children[0].value;
    const width = roi.children[2].value;
    if (width <= 0) return null;
    const source = Math.max(0, ...widths.map(([w]) => w));
    const longest = Math.max(0, ...widths.flat());
    const extra = source > 0 ? Math.ceil((width * longest) / source) - width : 0;
    const desired = Math.max(0, Math.min(extra, SCREEN_WIDTH - x - width));
    const current = offset?.children[2];
    if (desired === (current?.value ?? 0)) return null;
    if (current) return {start: current.offset, end: current.offset + current.length, replacement: String(desired)};
    const end = roi.offset + roi.length;
    return {start: end, end, replacement: `, "roi_offset": [0, 0, ${desired}, 0]`};
}

function lineIndent(text, offset) {
    const lineStart = text.lastIndexOf("\n", offset - 1) + 1;
    const indent = text.slice(lineStart).match(/^[ \t]*/);
    return indent ? indent[0] : "";
}

function buildArrayText(values, indent) {
    const inner = values.map((v) => `${indent}    ${JSON.stringify(v)}`).join(",\n");
    return `[\n${inner}\n${indent}]`;
}

// ---------------------------------------------------------------- 展开

function* walkJsonFiles(dir) {
    for (const entry of readdirSync(dir, {withFileTypes: true})) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) yield* walkJsonFiles(full);
        else if (entry.name.endsWith(".json")) yield full;
    }
}

// 展开块上方的作者意图标记：`// @i18n-src: ["原文", ...]`。
// 重跑时从标记重建 expected，映射变更留下的旧展开产物因此不会残留。
function findSrcMarker(text, keyOffset) {
    const m = text.slice(0, keyOffset).match(/\/\/\s*@i18n-src:\s*(\[[^\n]*\])\s*$/);
    if (!m) return null;
    try {
        const items = JSON.parse(m[1]);
        return Array.isArray(items) && items.every((v) => typeof v === "string") ? items : null;
    } catch {
        return null;
    }
}

// 无标记的已展开数组（历史版本产物）逆向还原作者意图：键保留，紧跟其后的
// 当前/历史两代展开产物跳过，其余是作者手写的 leftover。
function deExpand(nodeName, items) {
    const intent = [];
    let products = null;
    for (const item of items) {
        if (typeof item !== "string") {
            intent.push(item);
            continue;
        }
        const zh = normalizeText(item);
        const row = lookupRow(nodeName, zh);
        if (row) {
            intent.push(item);
            products = new Set([
                ...expandRow(zh, row).map((p) => p.out),
                ...expandRow(zh, row, true).map((p) => p.out),
            ]);
            continue;
        }
        if (products?.has(item)) continue;
        products = null;
        intent.push(item);
    }
    return intent;
}

const stats = {files: 0, ocrNodes: 0, skipped: 0, changedNodes: 0, changedFiles: new Set()};
const problemSet = new Set();

for (const file of walkJsonFiles(PIPELINE_DIR)) {
    const text = readFileSync(file, "utf8");
    const root = parseTree(text);
    if (!root || root.type !== "object") continue;
    stats.files++;

    const edits = [];
    for (const nodeProp of root.children ?? []) {
        const nodeName = nodeProp.children?.[0]?.value;
        const body = nodeProp.children?.[1];
        if (typeof nodeName !== "string" || body?.type !== "object") continue;

        for (const unit of collectUnits(body)) {
            const expectedMember = unit.member;
            const expected = expectedMember.children[1];
            if (expected.type !== "string" && expected.type !== "array") continue;
            stats.ocrNodes++;
            if (text.slice(expected.offset, expected.offset + expected.length).includes(SKIP_MARKER)) {
                stats.skipped++;
                continue;
            }

            const current = expected.type === "string" ? [expected.value] : expected.children.map((n) => n.value);
            const marker = findSrcMarker(text, expectedMember.children[0].offset);
            const intent = marker ?? deExpand(nodeName, current);

            // 作者意图 -> 规范数组：键展开五语，非键项原样保留
            const canonical = [];
            const widths = []; // 每条被展开映射的 [旧宽, 新宽]（按剥离标记后的原文测宽）
            for (const item of intent) {
                if (typeof item !== "string") {
                    canonical.push(item);
                    continue;
                }
                const zh = normalizeText(item);
                const row = lookupRow(nodeName, zh);
                if (!row) {
                    canonical.push(item);
                    if (CJK.test(zh) && !untranslatableSet.has(zh)) {
                        problemSet.add(
                            `${file}: ${nodeName} 的 expected「${zh}」不在映射表中（补 texts/node_overrides 或 untranslatable，或 @i18n-skip）`,
                        );
                    }
                    continue;
                }
                const expansion = expandRow(zh, row);
                canonical.push(...expansion.map((p) => p.out));
                widths.push([
                    displayWidth(zh),
                    ...expansion.map((p) => p.width),
                ]);
            }

            const arrayDiffers =
                canonical.length !== current.length || canonical.some((value, i) => value !== current[i]);
            // 最后一条译文被移除时，仍须按已有标记还原原文，避免旧候选绕过写回和校验。
            if (!marker && widths.length === 0) continue;

            const roiEdit = roiWidthEdit(unit, body, widths);
            if (marker && !arrayDiffers && !roiEdit) continue; // 幂等：意图、数组、ROI 都已就位

            stats.changedNodes++;
            stats.changedFiles.add(file);

            const expectedKey = expectedMember.children[0];
            const indent = lineIndent(text, expectedKey.offset);
            if (!marker) {
                edits.push({
                    start: expectedKey.offset,
                    end: expectedKey.offset,
                    replacement: `// @i18n-src: ${JSON.stringify(intent)}\n${indent}`,
                });
            }
            if (arrayDiffers) {
                edits.push({
                    start: expected.offset,
                    end: expected.offset + expected.length,
                    replacement: buildArrayText(canonical, indent),
                });
            }
            if (roiEdit) edits.push(roiEdit);
        }
    }

    if (!CHECK) {
        edits.sort((a, b) => b.start - a.start);
        let result = text;
        for (const edit of edits) {
            result = result.slice(0, edit.start) + edit.replacement + result.slice(edit.end);
        }
        if (edits.length > 0) writeFileSync(file, result);
    }
}
const problems = [...problemSet];

// ---------------------------------------------------------------- 汇总

if (CHECK) {
    const sanity = [
        ...mappingSanityProblems(),
        ...taskExpectedProblems(),
    ];
    if (sanity.length > 0) {
        for (const p of sanity.slice(0, 20)) console.error("x " + p);
        if (sanity.length > 20) console.error(`x ... and ${sanity.length - 20} more`);
        process.exit(1);
    }
    if (stats.changedNodes > 0) {
        console.error(
            `x ${stats.changedNodes} 个 OCR 节点的 expected 或 ROI 与映射展开结果不一致，请运行: node tools/i18n/sync-ocr.mjs`,
        );
        process.exit(1);
    }
    if (problems.length > 0) {
        for (const problem of problems.slice(0, 20)) console.error("x " + problem);
        if (problems.length > 20) console.error(`x ... and ${problems.length - 20} more`);
        process.exit(1);
    }
    console.log(`[OK] ocr expected is consistent (${stats.ocrNodes} OCR units, ${stats.skipped} skipped by marker)`);
} else {
    console.log(
        `files: ${stats.files} | OCR units: ${stats.ocrNodes} | skipped: ${stats.skipped} | changed: ${stats.changedNodes} nodes in ${stats.changedFiles.size} files`,
    );
    if (problems.length > 0) {
        for (const problem of problems.slice(0, 20)) console.warn("! " + problem);
        if (problems.length > 20) console.warn(`! ... and ${problems.length - 20} more`);
        console.warn("运行 pnpm format 归一化排版后提交");
    }
}
