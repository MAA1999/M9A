---
order: 10
icon: mdi:translate-variant
---

# Runtime Text Localisation

M9A text comes in two layers: **interface text** (task names, options, descriptions, etc., through the Project Interface V2 `$key` mechanism — see [Interface Localisation](./i18n.md)) and **runtime text** (text that appears while tasks run and interact with the game). This document is the reference for the latter.

Runtime text falls into five categories.

| Location                     | Content                                                      | Mechanism                                     | Status                                                                    |
| ---------------------------- | ------------------------------------------------------------ | --------------------------------------------- | ------------------------------------------------------------------------- |
| pipeline `focus`             | Node notifications / toasts: task progress and failure hints | PI `$key` → `locales/*.json`                  | Landed                                                                    |
| pipeline OCR `expected`      | Recognising in-game text                                     | Expanded from Chinese using a mapping         | Consistency checked                                                       |
| Agent custom OCR             | In-game labels                                               | Named pipeline nodes                          | Per-feature coverage                                                      |
| Item-name data               | `data/combat/items.json`                                     | Five-language `names` committed with the data | Partially landed                                                          |
| Agent notifications and logs | Dynamic task messages                                        | Client language                               | [Notifications and diagnostics](#agent-notifications-and-diagnostic-logs) |

What they share: MaaFW loads a single pipeline at runtime, and recognition/display is only correct if the text matches or expresses the current language — so translation never duplicates resources; each layer solves it in place.

## Focus messages

A pipeline node's `focus` field is the first-hand feedback users see in the client's notification panel (task progress, failure reasons, self-recovery hints). MaaFW PI v2 resolves `$key` in focus templates — in both the shorthand string form and the `content` of the object form:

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

Rules:

- Focus text is always `$Focus.<node name>`; when one node carries several events, append an event suffix to disambiguate;
- Display markup such as `<span>` goes into the locale value, not the pipeline;
- `tools/validate-i18n.mjs` scans the focus of every `resource/*/pipeline`: Chinese that is not a `$key` fails the check, and missing/orphan keys go through the same validation as interface text.

## Translation data is maintained in this repository

The OCR `expected` approach: the pipeline stays a single version, and a tool expands the Simplified Chinese `expected` in place into five-language arrays (CN/TC/EN/JP/KR) — no duplicated pipeline copies and no per-language recognition overrides in overlays.

The translation data this expansion relies on is **maintained entirely in this repository**, with no external data source:

- The Simplified-Chinese-to-four-languages mapping needed for expansion, and the expanded five-language `expected` arrays themselves, are **committed to this repository**;
- The mapping is hand-editable: fixing a translation or adding new text is a normal PR;
- When a game update introduces new text, or same-word-different-translation and version renames show up, the maintainer is responsible for reviewing and extending the mapping (see the [maintenance checklist](#maintenance-checklist-for-game-updates)).

Day-to-day maintenance is therefore self-contained for regular contributors: edit the mapping or run the tool, and `pnpm check` keeps the pipelines and the mapping consistent.

## Data contract: the OCR text mapping

`tools/i18n/ocr_text.json` is the single translation source for recognition text, and it is hand-editable. It serves only the development-time maintenance tooling and validation — the agent never reads it at runtime — so it lives under `tools/` and is not shipped in releases, a deliberate line against `data/` (runtime data that ships, such as item names):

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

- `texts` is keyed by the Simplified Chinese source text (after newline/whitespace normalisation), with tw/en/jp/kr as values; Chinese is the key itself and is not stored twice;
- Each language accepts a string or an array. Any candidate can trigger a match, so check the context of ambiguous translations.
- Use `node_overrides` to replace one or more entire rows for a specific node. These take precedence over `texts`. For example, the Japanese arcade entry `p_8bit_overseas__txt_enter` displays 「確認」 for 「进入」, so `8bitLevelEntry` uses only that Japanese label.
- English is stored as **plain text**; converting it to the `(?i)` case-insensitive, `\s*`-relaxed-spacing regex happens uniformly at expansion time inside the tool; every mapping value is regex-escaped before being written into `expected` (MaaFW validates and matches `expected` items as regexes);
- `untranslatable` records text without a global translation, including regexes, fragments and dynamic messages. The tool keeps the source text when neither `node_overrides` nor `texts` provides a match.
- `m9a-sync` filters robot names by their references in the international client's `json_party_ai.json`. Some `language_9*` keys also identify UI text. Use `excluded_keys` for additional exceptions such as “+” for 「提升」 and “Exit” for 「确认」 that do not fit the current nodes. When the last translation disappears, the tool still restores and checks the source from `@i18n-src`.
- Fixing a translation in any language is a normal PR against this file — no special workflow involved.

### Truncated labels, line breaks and ambiguous names

Run `uv run r1999 m9a-sync ../M9A --dry-run` in the unpack repository. The report lists unresolved nodes, match counts and up to five candidates in `fragments`, plus available UI references in `ui_references`. Check the screen even for a single match. The home button 「角色」 uses Crew from `p_mainview_actor`. Character and People belong to other screens.

1. Put the complete Simplified Chinese label in the node's `@i18n-src`, for example `["角色"]`. Bind the verified ID in `ocr_aliases` using one row or an array per node.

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

2. Run `m9a-sync` to refresh the official translations in `ocr_sources`. It preserves the manually maintained `ocr_aliases`. Review missing or excluded IDs and changes to the Chinese label before syncing again. For edits to existing aliases, run `node tools/i18n/sync-ocr.mjs` in M9A.
3. Select distinctive phrases for each language. Check competing nodes in the same `next` list so a short alias cannot preempt a more specific label. Maintain regular expressions with numeric captures or negative conditions separately.

MaaFW searches for substrings in OCR results. When an `expected` list contains `数量限定`, the generator omits `数量限定:` because the shorter label also matches text with the colon. The mapping and `@i18n-src` retain the full labels, and ROI calculations still use the full translations. Remove the short alias and regenerate to restore the longer label.

The generator compares literals only within one OCR condition. It excludes handwritten regexes and English patterns with word boundaries. When `condition` or `order_by: "Expected"` is set, it keeps both labels to preserve capture values and match order.

## The sync tool

The tool is `tools/i18n/sync-ocr.mjs` and consumes the mapping above:

```bash
node tools/i18n/sync-ocr.mjs            # expand/rewrite OCR expected of the base pipelines in place
node tools/i18n/sync-ocr.mjs --check    # dry-run validation, wired into pnpm check (check:ocr)
```

- **expand**: JSONC-aware in-place replacement — comments and formatting are preserved; running it again is a no-op.
- **check**: fails when an `expected` array differs from what the mapping would produce, or when a Chinese text outside the mapping (and not registered as untranslatable) shows up.

### Detection and write-back rules

- OCR node detection: `recognition == "OCR"` or `recognition.type == "OCR"`; OCR sub-recognitions inside Or/And composites (`any_of`/`all_of`, nested included) are covered as well;
- `expected` is resolved as `recognition.param.expected` → `recognition.expected` → node-level `expected`; both a single string and a string array are accepted, and the write-back is always an array;
- The five languages are expanded from the mapping; identical texts across languages are de-duplicated and missing languages are skipped;
- The write-back keeps a `// @i18n-src: ["original", ...]` comment above the array to pin down the author's intent: re-runs rebuild from that comment, so stale expansion products never accumulate after mapping changes;
- Author-written non-mapping items (regexes, numbers, etc.) are preserved verbatim in the array;
- `check:ocr` checks both strings and arrays under `tasks/**` → `pipeline_override`. Task files use strict JSON, so write the deduplicated candidates directly into the array. For nodes bound to a language ID, the validator can also look up translations from a short alias that matches the full Simplified Chinese label. For example, `WaitReplay` still requires the other languages when you use `复现`. Numbers and counter regexes can stay as strings.

### ROI widening

For a fixed rectangle, the tool scales the width by the ratio between the longest translated label and the source text. It caps the right edge at 1280 and manages nonnegative width offsets of the form `[0, 0, w, 0]`. Shorter translations can shrink this offset. `--check` flags both excess and missing width. Manual shifts, height changes and negative widths are preserved.

A string `roi` resolves to the previous recognition result box at runtime. The generator expands the text and preserves the measured `roi_offset`. For example, `SoldOutTinyGlobe(1)` looks for the sold-out label above the matched item name.

### The `@i18n-skip` escape hatch

For nodes that intentionally keep a regex or fragment and should not be translated, add a comment inside the `expected` array:

```json
"expected": [
    // @i18n-skip truncated match; full-sentence lookup is meaningless
    "^售"
],
```

The comment must be inside the array brackets; once present, the tool leaves the whole node untouched and the check no longer requires it to be expandable.

## Five-language item names

`data/combat/items.json` commits five-language `names` directly (short names for a few dozen materials, shipped with releases). Adding items and verifying version renames are the maintainer's responsibility, merged in as normal PRs; when adding items, keep the existing rarity grouping and ordering.

## Authoring rules

When adding or modifying pipelines:

- Write OCR `expected` as **complete Simplified Chinese text** by default and let the tool expand it from the mapping; never hand-write five-language arrays;
- Prefer `ocr_aliases` for truncated labels. Reserve `@i18n-skip` for cases that must bypass expansion and explain why in a comment.
- Focus text is always `$Focus.<node name>`, with every declared language added to `locales/*.json`;
- Never write a single-language `expected` or focus in an overseas overlay — it would override everything back down to one language;
- For text missing from the mapping, extend the mapping first, then run the expansion; the check catches anything left over;
- Generated pipelines (`tools/pipeline-generate/`) maintain five-language `names` maps inside the generator, bake multi-language `expected` directly, and fail hard on missing translations.

## Division of labour with overseas overlays

Once base is expanded, `resource/global_*/pipeline` and `resource/tw/pipeline` keep only **language-independent regional differences**: startup package names, entry actions, channel resource selectors, and so on. Recognition fields and focus never go into overlays.

## Maintenance checklist for game updates

When a game update introduces new UI text:

1. **Maintainer**: review and extend the mapping (five-language translations of new text, ambiguity resolution, version-rename checks) and commit the mapping diff;
2. **All contributors**: run the expansion to write the pipelines back, and review the diff;
3. Merge new item names into `items.json`;
4. Pass `pnpm check` and `pnpm check:py` and submit with the version-adaptation PR.

## Agent custom OCR

Define OCR for game labels in the pipeline and call it with `context.run_recognition`. In Complete Induction both researcher pages share `CIResearcherBlocked`, `CIResearcherRecruit` and `CIResearcherPrice`. Python overrides only the card's `roi`. The first two nodes use `node_overrides` for level and recruitment labels in five languages. The price node uses a numeric regex.

Direct `JOCR` calls bypass `sync-ocr`. Matching task descriptions to Complete Induction strategies still relies on Chinese text, so other languages may fall back to a generic strategy.

## Agent notifications and diagnostic logs

The client and game may use different languages. Use `PI_CLIENT_LANGUAGE` for progress updates and failure notices. Keep diagnostic logs in their original language and match OCR candidates against the game screen.

## Boundaries and known limitations

These nodes have translation candidates. Verify clipping, line breaks and recognition on each client.

| Context                                                               | Recognition target                                            |
| --------------------------------------------------------------------- | ------------------------------------------------------------- |
| `CUB_LackOfMaterial`                                                  | Material shortage and item-specific shortage messages         |
| `all_in`, `psychube`, `eat_candy` and task overrides for `WaitReplay` | Replay and Replaying, with fallbacks for clipped Chinese text |
| `NoTinyGlobe(1)`, `NoEnlightenmentI/II`, `ODR_ShopSingleCompleted`    | The Sold Out notification                                     |
| `LimboStageRightest`, `LucidscapeFlagInAwards`                        | Stage title prefixes without the level number                 |
| `AP_UnlockInsufficientCanister`, `AP_NavInsufficientCanister`         | The localised shortage message with the Penumbra Can name     |

- Template images and initial ROIs still require real emulator screenshots (1280x720 baseline); the tool only widens existing ROIs;
- The mapping covers texts that have appeared; new text is blocked by the check until the mapping is extended — this is intended;
- Server-authoritative data such as drop rates is out of scope; the mapping and item names cover names and declarative data only;
- Context disambiguation (same word, different translation) is resolved by the maintainer when updating the mapping; if a translation does not match the actual screen, fix it via `node_overrides`;
- **Overseas versions lag behind**: new text that has shipped on the CN client but not yet on overseas clients has no translation in the unpacked language tables, so it is first registered as `untranslatable` (CN only); once an overseas build containing it is released, decrypt that build's language tables and run `m9a-sync --lang-dir <new-lang-dir>` to promote it to a five-language mapping automatically — no manual translation needed.

## Status

- **Focus messages**: landed (43 `$Focus.*` entries; validation wired into `pnpm check`; this layer was completed separately on main in #1034);
- **OCR mapping and sync** are part of `pnpm check`. Run `pnpm check:ocr` for the current number of OCR units checked. The check covers generated content consistency. Recognition still needs testing in each client language.
