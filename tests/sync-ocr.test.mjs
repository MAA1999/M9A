import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {test} from "node:test";
import {fileURLToPath} from "node:url";
import {parse} from "jsonc-parser";

function ocrRegex(pattern) {
    return new RegExp(pattern.replace(/^\(\?i\)/, ""), pattern.startsWith("(?i)") ? "i" : "");
}

test("活动商店五语限购行只捕获剩余数量，角标和价格不能触发购买", () => {
    const file = new URL("../resource/base/pipeline/event_shop.json", import.meta.url);
    const nodes = parse(readFileSync(file, "utf8"));
    const guard = nodes.EventShopClear.recognition.param.any_of;
    assert.ok(guard.includes("EventShopLimitLabelKR"));
    const patterns = guard.find((item) => item.sub_name === "ShopText").recognition.param.expected;
    assert.ok(patterns.includes("数量限定"));
    assert.ok(!patterns.includes("数量限定:"));
    const labels = patterns.map(ocrRegex);
    const row = ocrRegex(nodes.EventShopLimitText.recognition.param.expected);
    for (const label of [
        "限购：",
        "限購：",
        "Purchase limit: ",
        "購入制限：",
        "한정 구매: ",
    ]) {
        assert.ok(
            labels.some((pattern) => pattern.test(label)),
            label,
        );
        assert.equal(row.exec(label + "12")?.[1], "12", label);
        assert.equal(row.exec(label + "0")?.[1], "0", label);
        assert.ok(!row.test(label), label);
    }
    for (const text of [
        "限定",
        "Limited",
        "한정",
        "1000",
        "0/3",
        "Repurchase limit: 2",
    ]) {
        assert.ok(!row.test(text), text);
    }
    for (const name of [
        "EventShopLimitText",
        "EventShopLimitCount",
        "EventShopLimitCountKR",
    ]) {
        assert.equal(nodes[name].recognition.param.condition, "$1 > 0");
    }
});

test("研究员卡片由 pipeline 提供五语候选，覆盖招募与等级提示的不同语境", () => {
    const file = new URL("../resource/base/pipeline/activity/CompleteInduction.json", import.meta.url);
    const nodes = parse(readFileSync(file, "utf8"));
    const matches = (name, text) =>
        nodes[name].recognition.param.expected.some((pattern) => ocrRegex(pattern).test(text));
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
    const mapFile = join(cwd, "tools/i18n/ocr_text.json");
    writeFileSync(mapFile, JSON.stringify({texts: {}, node_overrides: {}, untranslatable: [], ...mapping}));
    const file = join(cwd, "resource/base/pipeline/test.json");
    return {file, run, mapFile, task: join(cwd, "tasks/test.json")};
}

test("完整原文按节点选取，别名转义去重，复合节点的其他条件不受影响", (t) => {
    const {file, run, task, mapFile} = fixture(t, {
        texts: {角色: {en: "Character"}, 确认: {en: "Confirm"}},
        ocr_sources: {language_42: {zh: "角色", tw: "角色", en: "Crew", jp: "キャラ"}},
        ocr_aliases: {
            Main: {
                key: "language_42",
                zh: [
                    "角",
                    "角",
                    "角色",
                ],
                en: [
                    "Crew",
                    "My Crew",
                ],
                jp: ["役(割)"],
            },
        },
    });
    const ocr = (text) => ({recognition: {type: "OCR", param: {expected: text}}});
    writeFileSync(
        file,
        JSON.stringify({
            Main: {
                recognition: {
                    type: "Or",
                    param: {
                        any_of: [
                            ocr("角色"),
                            ocr("确认"),
                        ],
                    },
                },
            },
            Other: ocr("角色"),
        }),
    );
    assert.equal(run("--check").status, 1);
    assert.equal(run().status, 0);
    const result = parse(readFileSync(file, "utf8"));
    const [
        entry,
        confirm,
    ] = result.Main.recognition.param.any_of;
    const expected = entry.recognition.param.expected;
    assert.deepEqual(expected, [
        "(?i)\\bCrew\\b",
        "キャラ",
        "角",
        "(?i)\\bMy\\s*Crew\\b",
        "役\\(割\\)",
    ]);
    assert.deepEqual(confirm.recognition.param.expected, [
        "确认",
        "(?i)\\bConfirm\\b",
    ]);
    assert.deepEqual(result.Other.recognition.param.expected, [
        "角色",
        "(?i)\\bCharacter\\b",
    ]);
    assert.equal(run("--check").status, 0);
    const override = (values) => JSON.stringify({pipeline_override: {Main: ocr(values)}});
    writeFileSync(task, override("角"));
    assert.match(run("--check").stderr, /缺少展开项/);
    writeFileSync(task, override(expected.slice(0, -1)));
    assert.match(run("--check").stderr, /缺少展开项/);
    writeFileSync(task, override(expected));
    assert.equal(run("--check").status, 0);
    const mapping = JSON.parse(readFileSync(mapFile, "utf8"));
    delete mapping.ocr_aliases.Main.jp;
    writeFileSync(mapFile, JSON.stringify(mapping));
    assert.equal(run("--check").status, 1);
    assert.equal(run().status, 0);
    assert.ok(!readFileSync(file, "utf8").includes("役"));
    assert.match(run("--check").stderr, /未收录/);
    writeFileSync(task, override(expected.slice(0, -1)));
    assert.equal(run("--check").status, 0);
});

test("按原始字面量去重，ROI 仍按全文计算，删除别名后恢复全文", (t) => {
    const mapping = {
        untranslatable: [
            "^标识$",
            "标识([0-9]+)",
        ],
        ocr_sources: {language_1: {zh: "标识", jp: "数量限定:", kr: "항목.", en: "Go on"}},
        ocr_aliases: {Shop: {key: "language_1", zh: ["标"], jp: ["数量限定"], kr: ["."], en: ["Go"]}},
    };
    const {file, run, mapFile} = fixture(t, mapping);
    const expected = [
        "标识",
        "^标识$",
        "标识([0-9]+)",
        "\\\\",
    ];
    const roi = [
        10,
        20,
        100,
        30,
    ];
    writeFileSync(file, JSON.stringify({Shop: {recognition: "OCR", roi, expected}}));
    assert.equal(run().status, 0);
    const source = readFileSync(file, "utf8");
    assert.ok(source.includes("// @i18n-src: " + JSON.stringify(expected)));
    const shop = parse(source).Shop;
    assert.deepEqual(shop.expected, [
        "(?i)\\bGo\\s*on\\b",
        "标",
        "(?i)\\bGo\\b",
        "数量限定",
        "\\.",
        ...expected.slice(1),
    ]);
    assert.equal(shop.roi_offset[2], 125);
    assert.equal(run("--check").status, 0);
    assert.equal(run().status, 0);
    assert.equal(readFileSync(file, "utf8"), source);

    const updated = JSON.parse(readFileSync(mapFile, "utf8"));
    updated.ocr_aliases.Shop = {key: "language_1"};
    writeFileSync(mapFile, JSON.stringify(updated));
    assert.equal(run("--check").status, 1);
    assert.equal(run().status, 0);
    const restored = parse(readFileSync(file, "utf8")).Shop;
    assert.deepEqual(restored.expected, [
        "标识",
        "(?i)\\bGo\\s*on\\b",
        "数量限定:",
        "항목\\.",
        ...expected.slice(1),
    ]);
    assert.deepEqual(restored.roi_offset, shop.roi_offset);
});

test("只在同一 OCR 条件内比较字面量，保留 condition 和 Expected 排序依赖的匹配", (t) => {
    const {file, run} = fixture(t, {texts: {胜利: {}, 战斗胜利: {}, "胜利.*": {}}});
    const expected = [
        "战斗胜利",
        "胜利",
        "胜利.*",
    ];
    const ocr = (params) => ({recognition: {type: "OCR", param: {expected, ...params}}});
    const any_of = [
        ocr({}),
        ocr({condition: "$0 == 1"}),
        ocr({order_by: "Expected"}),
        ocr({expected: "战斗胜利"}),
    ];
    writeFileSync(
        file,
        JSON.stringify({
            Multi: {recognition: {type: "Or", param: {any_of}}},
            Flat: {recognition: "OCR", expected, order_by: "expected"},
        }),
    );
    assert.equal(run().status, 0);
    const result = parse(readFileSync(file, "utf8"));
    const choices = result.Multi.recognition.param.any_of.map((item) => item.recognition.param.expected);
    assert.deepEqual(choices, [
        expected.slice(1),
        expected,
        expected,
        "战斗胜利",
    ]);
    assert.deepEqual(result.Flat.expected, expected);
    assert.equal(run("--check").status, 0);
});

test("不同原文共用的译文只生成一次，手写正则原样保留", (t) => {
    const {file, run} = fixture(t, {texts: {账号: {en: "Account"}, 账户: {en: "Account"}}});
    const expected = [
        "账号",
        "账户",
        "^Account$",
    ];
    writeFileSync(file, JSON.stringify({Settings: {recognition: "OCR", expected}}));
    assert.equal(run().status, 0);
    assert.deepEqual(parse(readFileSync(file, "utf8")).Settings.expected, [
        "账号",
        "(?i)\\bAccount\\b",
        "账户",
        "^Account$",
    ]);
    assert.equal(run("--check").status, 0);
});

test("缺失来源和引用不存在节点的 OCR 别名均不能通过检查", (t) => {
    const {file, run, mapFile} = fixture(t, {ocr_aliases: {Main: {key: "language_42", zh: ["角"]}}});
    writeFileSync(file, "{}");
    assert.match(run("--check").stderr, /来源.*缺失/);
    const mapping = JSON.parse(readFileSync(mapFile, "utf8"));
    mapping.ocr_sources = {language_42: {zh: "角色", en: "Crew"}};
    writeFileSync(mapFile, JSON.stringify(mapping));
    assert.match(run("--check").stderr, /未使用的 OCR 别名/);
});

test("教程识别和退出检查共用分行候选，完整原文仍能命中", () => {
    const file = new URL("../resource/base/pipeline/activity/pvp.json", import.meta.url);
    const nodes = parse(readFileSync(file, "utf8"));
    const values = nodes.Colosseum_CombatTutorial.recognition.param.expected;
    assert.deepEqual(nodes.Colosseum_CombatTutorialReturn.recognition.param.expected, values);
    const full = "每位特邀偶人都拥有自己的独特技能，可以在特邀助阵栏位中查看。";
    assert.ok(!values.includes(full));
    assert.ok(values.some((pattern) => ocrRegex(pattern).test(full)));
    assert.ok(values.includes("能，可以在特邀助阵栏位中查看。"));
    assert.ok(values.includes("(?i)\\bGuest\\s*Puppet\\b"));
    assert.ok(values.includes("特別ゲスト"));
    assert.ok(values.includes("스페셜 인형"));
});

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
