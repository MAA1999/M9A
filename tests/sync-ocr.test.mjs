import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {test} from "node:test";
import {fileURLToPath} from "node:url";
import {parse} from "jsonc-parser";

test("研究员卡片由 pipeline 提供五语候选，覆盖招募与等级提示的不同语境", () => {
    const file = new URL("../resource/base/pipeline/activity/CompleteInduction.json", import.meta.url);
    const nodes = parse(readFileSync(file, "utf8"));
    const matches = (name, text) =>
        nodes[name].recognition.param.expected.some((pattern) =>
            new RegExp(pattern.replace(/^\(\?i\)/, ""), pattern.startsWith("(?i)") ? "i" : "").test(text),
        );
    for (const [
        recruit,
        requirement,
    ] of [
        [
            "解锁",
            "评级6解锁",
        ],
        [
            "解鎖",
            "評級6解鎖",
        ],
        [
            "RECRUIT",
            "Lv.6 Required",
        ],
        [
            "募集",
            "評定ランク6で解放",
        ],
        [
            "해제",
            "평점 6 해제",
        ],
    ]) {
        assert.ok(matches("CIResearcherRecruit", recruit));
        assert.ok(matches("CIResearcherBlocked", requirement));
        assert.ok(!matches("CIResearcherBlocked", recruit));
    }
    assert.ok(!matches("CIResearcherRecruit", "Recruitment"));
    assert.ok(!matches("CIResearcherRecruit", "Unlock"));
});

function fixture(t, mapping) {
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
        JSON.stringify({texts: {}, node_overrides: {}, untranslatable: [], ...mapping}),
    );
    const file = join(cwd, "resource/base/pipeline/test.json");
    return {file, run, task: join(cwd, "tasks/test.json")};
}

test("最后一个译文被剔除后，校验拒绝旧候选，写回仅保留原文", (t) => {
    const {file, run} = fixture(t, {untranslatable: ["空白"]});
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

test("任务字符串和数组均须带齐映射，按节点选取覆盖行并保留计数正则", (t) => {
    const {task, run} = fixture(t, {
        texts: {开始行动: {en: "Start"}},
        node_overrides: {Select: {zh: "雨痕处治", en: "Rain Hazard Containment"}},
    });
    const save = (expected) =>
        writeFileSync(
            task,
            JSON.stringify({task: [{pipeline_override: {Select: {recognition: {param: {expected}}}}}]}),
        );
    for (const input of [
        "开始行动",
        "雨痕处治",
        ["雨痕处治"],
    ]) {
        save(input);
        const result = run("--check");
        assert.equal(result.status, 1);
        assert.match(result.stderr, /缺少展开项/);
    }
    for (const input of [
        "^[0-9]/10$",
        [
            "雨痕处治",
            "(?i)\\bRain\\s*Hazard\\s*Containment\\b",
        ],
    ]) {
        save(input);
        assert.equal(run("--check").status, 0);
    }
});

test("只重算固定 ROI 的扩宽，字符串 ROI 保留实测偏移", (t) => {
    const {file, run} = fixture(t, {texts: {售罄: {en: "Sold Out"}}});
    const ocr = (roi, roi_offset) => ({
        recognition: "OCR",
        roi,
        roi_offset,
        expected: [
            "售罄",
            "(?i)\\bSold\\s*Out\\b",
        ],
    });
    const data = {
        Fixed: ocr(
            [
                100,
                20,
                100,
                40,
            ],
            [
                0,
                0,
                142,
                0,
            ],
        ),
        Ref: ocr(
            "Fixed",
            [
                -10,
                -100,
                20,
                85,
            ],
        ),
        Other: ocr("Fixed"),
        Edge: ocr([
            1170,
            0,
            100,
            40,
        ]),
    };
    writeFileSync(
        file,
        JSON.stringify(data, null, 4).replaceAll('"expected":', '// @i18n-src: ["售罄"]\n        "expected":'),
    );
    assert.equal(run("--check").status, 1);
    assert.equal(run().status, 0);
    const after = parse(readFileSync(file, "utf8"));
    assert.deepEqual(
        after.Fixed.roi_offset,
        [
            0,
            0,
            100,
            0,
        ],
    );
    assert.deepEqual(
        after.Edge.roi_offset,
        [
            0,
            0,
            10,
            0,
        ],
    );
    assert.deepEqual(after.Ref.roi_offset, data.Ref.roi_offset);
    assert.equal(after.Other.roi_offset, undefined);
    assert.equal(run("--check").status, 0);
});
