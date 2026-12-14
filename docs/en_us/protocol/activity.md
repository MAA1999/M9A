---
order: 3
icon: ri:calendar-event-line
---

# Activity Data Protocol

> [!TIP]
>
> This document describes the storage format and structure of game version and activity data

## Resource Location

Since December 2026, activity data is split into two layers under the `data/activity/` directory, separating content from schedules:

- `versions.json` - Content layer: activity content shared across servers (`event_type` / `name` / `alias` / `override`), keyed by version
- `servers/cn.json` - Simplified Chinese (CN Server) schedule
- `servers/en.json` - English (Global Server) schedule
- `servers/jp.json` - Japanese (JP Server) schedule
- `servers/tw.json` - Traditional Chinese (TW Server) schedule

The loader composes the two layers at runtime (see `agent/custom/action/activity.py`): schedule entries provide time windows and content references, while the content layer provides server-agnostic activity content. When a version only differs in open times across servers, it shares a single content entry; content differences from the catch-up era (for example, the TW/EN/JP 3.0 re-release ran a different event) are stored under `<version>@<group>` variant keys in the content layer, referenced by the `content` field of schedule entries.

::: note
The loader scans schedules in reverse without early exit, so version order is not load-bearing; keeping schedules time-ordered is an editing convention for review and diff readability.
:::

## File Structure

Content layer `versions.json`:

```jsonc
{
    "version or variant key": {
        "activity": {
            // Activity content (server-agnostic)
        },
    },
}
```

Schedule layer `servers/cn.json`:

```jsonc
{
    "version": {
        "version_name": "Version Name",
        "start_time": start_timestamp,
        "end_time": end_timestamp,
        "combat": {
            "start_time": start_timestamp,
            "end_time": end_timestamp,
            "content": "content key"  // Optional: present only when it differs from the default version key
        }
    }
}
```

## Field Reference

### Content Layer

- `version or variant key`: game version, formatted as `"x.y"` or `"spXX"` (for example `"2.6"`, `"3.1"`, `"sp01"`); variant keys carry an extra `@group` suffix (for example `"3.0@os"`) and hold non-baseline content for versions whose actual content differs across servers
- `activity`: the activity content of the version

#### combat - Combat Event Content

Main story or side story combat events.

```jsonc
{
    "combat": {
        "event_type": "MainStory" | "SideStory",  // Event type
        "override": {}  // Optional: override configuration
    }
}
```

**event_type reference**:

- `MainStory` - main story event
- `SideStory` - side story event

#### re-release - Re-release Event Content

Re-runs of past events. `name` and `alias` are the matching text of the re-release event card (`alias` takes precedence and is used by `ActivityRe_releaseChapter` to locate the card via OCR); each accepts a string or an array of strings - the array is a multi-language candidate list with Chinese first, mirroring the five-language expansion of pipeline OCR. Candidates are matched as regexes via search, mirroring the engine's OCR `expected` semantics - English candidates are word-boundary regexes (for example `(?i)\bTrailer\b`). Candidates are **punctuation-free fragments**: each language's event name is split at punctuation and every fragment is included (the alias mechanism exists precisely to dodge OCR punctuation misreads), and a longer fragment is dropped when a shorter candidate already contains it. The re-release card candidates have been pre-filled with five languages (Simplified / Traditional / EN regex / Japanese / Korean) from the unpacked language tables; the full native-language chain still depends on the five-language expansion of pipeline OCR, and until then overseas clients must switch the in-game language to Chinese.

```jsonc
{
    "re-release": {
        "name": "Event Name",
        "alias": "Event Short Name",
        "override": {}, // Optional: override configuration
    },
}
```

#### anecdote - Anecdote Event

Anecdote collection events usually need schedule time windows only; when node overrides are required, put the `anecdote` `override` in the content layer (see the `3.1` anecdote override) - the schedule-layer `anecdote` carries the time window only.

### Schedule Layer

- `version`: version key without a variant suffix
- `version_name`: version name parsed from each server's notice (for example `"疯癫与文明"`, `"Folie et Déraison"`)
- `start_time` / `end_time`: version window, Unix timestamp in milliseconds
- `combat` / `anecdote` / `re-release`: section time windows `{start_time, end_time}`; a section absent on a server is simply omitted
- `content`: optional, the content layer key actually used by the section; defaults to the version key and is present only when it differs

## Data Maintenance

- The daily auto-update CI (`tools/activity_data/main.py`) only appends per-server schedules and the `combat.event_type` skeleton in the content layer, never overwriting existing content
- Human adaptations then fill the content layer afterwards: `override`, re-release `name` / `alias`, and so on
- When a re-release window lands before its content is filled, `DuringRe_release` refuses to match and routes to `ActivityRe_releaseChapterError`; the consistency tests (`tests/test_activity_data.py`) catch this gap before a release

## Override Configuration

### Overview

The `override` field overrides default node recognition and action configuration to adapt to the special UI or flow of a specific event.

### Structure

```jsonc
{
    "override": {
        "NodeName": {
            "recognition": {}, // Recognition configuration
            "action": {}, // Action configuration
            "next": [], // Next node list
            "focus": {}, // Focus configuration (for notifications)
        },
    },
}
```

### Configuration Reference

`override` replaces the default node configuration and supports the following fields:

- `recognition` - overrides recognition configuration (ROI, recognition type, expected text, etc.)
- `action` - overrides action configuration (click targets, swipe parameters, etc.)
- `next` - overrides the next node list
- `focus` - sets focus notifications (used for warnings or notes)

### Examples

#### Example 1: Override the recognition ROI

```jsonc
{
    "override": {
        "FlagInActivityMain": {
            "recognition": {
                "param": {
                    "roi": [1029, 33, 96, 22],
                    "expected": "成就",
                    "only_rec": true,
                },
            },
        },
    },
}
```

#### Example 2: Override the action target

```jsonc
{
    "override": {
        "EnterTheActivityMain": {
            "action": {
                "param": {
                    "target": [881, 127, 156, 55],
                },
            },
        },
    },
}
```

#### Example 3: Override the next nodes

```jsonc
{
    "override": {
        "JudgeDuringRe_release": {
            "next": ["ActivityMainChapter"],
        },
    },
}
```

#### Example 4: Set a focus notification

```jsonc
{
    "override": {
        "focus": {
            "focus": {
                "Node.Action.Starting": "当前任务只适用旧版轶事派遣，请手动完成当期轶事",
            },
        },
    },
}
```

## Usage

This data is mainly used for:

1. **Activity detection**: determining which activities are currently running based on the time
2. **Version identification**: identifying the current game version
3. **UI adaptation**: adapting to event-specific UIs via override configuration
4. **Flow customization**: customizing execution flows for specific events
