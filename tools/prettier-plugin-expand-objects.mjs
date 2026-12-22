import {parseTree} from "jsonc-parser";

// Prettier 的 objectWrap 默认 preserve：只要 `{` 后没有换行，对象就保持单行开头。
// 对象因数组换行而跨行时，会出现 `{"type": "OCR", "param": {"roi": [\n...` 这种混合风格。
// 在解析前给这类对象补一个换行，让 Prettier 按多行对象输出。
function expandMixedObjects(text) {
    const tree = parseTree(text, undefined, {allowTrailingComma: true});
    if (!tree) return text;

    const insertAt = [];
    const visit = (node) => {
        if (node.type === "object" && node.children?.length) {
            const end = node.offset + node.length;
            const startsMultiline = text.slice(node.offset + 1, node.children[0].offset).includes("\n");
            if (!startsMultiline && text.slice(node.offset, end).includes("\n")) {
                insertAt.push(node.offset + 1);
            }
        }
        for (const child of node.children ?? []) visit(child);
    };
    visit(tree);

    if (insertAt.length === 0) return text;
    insertAt.sort((a, b) => a - b);
    let result = "";
    let cursor = 0;
    for (const offset of insertAt) {
        result += text.slice(cursor, offset) + "\n";
        cursor = offset;
    }
    return result + text.slice(cursor);
}

export function patchPlugin(plugin) {
    const parsers = {...plugin.parsers};
    for (const name of [
        "json",
        "jsonc",
    ]) {
        const parser = parsers[name];
        if (!parser) continue;
        const basePreprocess = parser.preprocess;
        parsers[name] = {
            ...parser,
            async preprocess(text, options) {
                const prepared = basePreprocess ? await basePreprocess(text, options) : text;
                return typeof prepared === "string" ? expandMixedObjects(prepared) : prepared;
            },
        };
    }
    return {...plugin, parsers};
}
