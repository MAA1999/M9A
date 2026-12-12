import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {test} from "node:test";
import {fileURLToPath} from "node:url";
import {parse} from "jsonc-parser";

test("最后一个译文被剔除后，校验拒绝旧候选，写回仅保留原文", (t) => {
    const cwd = mkdtempSync(join(tmpdir(), "m9a-ocr-"));
    t.after(() => rmSync(cwd, {recursive: true, force: true}));
    const script = fileURLToPath(new URL("../tools/i18n/sync-ocr.mjs", import.meta.url));
    const run = (...args) =>
        spawnSync(
            process.execPath,
            [
                script,
                ...args,
            ],
            {cwd, encoding: "utf8"},
        );
    mkdirSync(join(cwd, "tasks"));
    mkdirSync(join(cwd, "tools/i18n"), {recursive: true});
    mkdirSync(join(cwd, "resource/base/pipeline"), {recursive: true});
    writeFileSync(
        join(cwd, "tools/i18n/ocr_text.json"),
        JSON.stringify({texts: {}, node_overrides: {}, untranslatable: ["空白"]}),
    );
    const file = join(cwd, "resource/base/pipeline/test.json");
    writeFileSync(
        file,
        `{
    "Blank": {
        "recognition": "OCR",
        // @i18n-src: ["空白"]
        "expected": ["空白", "OldNickname"]
    }
}`,
    );
    const before = run("--check");
    assert.equal(before.status, 1);
    assert.match(before.stderr, /1 个 OCR 节点/);
    assert.equal(run().status, 0);
    assert.deepEqual(parse(readFileSync(file, "utf8")).Blank.expected, ["空白"]);
    assert.equal(run("--check").status, 0);
});
