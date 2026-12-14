---
order: 3
icon: ri:calendar-event-line
---

# 活动数据协议

> [!TIP]
>
> 本文档说明游戏版本和活动数据的存储格式和结构

## 资源存放位置

活动数据自 2026-12 起拆为两层，按内容与档期分别存放于 `data/activity/` 目录：

- `versions.json` - 内容层：各服共享的活动内容（`event_type` / `name` / `alias` / `override`），按版本键存放
- `servers/cn.json` - 简体中文（国服）档期
- `servers/en.json` - 英文（国际服）档期
- `servers/jp.json` - 日文（日服）档期
- `servers/tw.json` - 繁体中文（港澳台服）档期

两层由 loader 在运行时合成（见 `agent/custom/action/activity.py`）：档期条目给出时间窗与内容引用，内容层给出与服务器无关的活动内容。同一版本在各服只有开放时间不同时，共享一条内容；追进度期的内容差异（如外服 3.0 复刻的是另一场活动）以 `<版本>@<组>` 变体键存放在内容层，档期条目用 `content` 字段指向。

::: note
loader 对档期做倒序全量扫描，不依赖版本顺序；档期按时间序存放是编辑约定，便于人工审阅与 diff 对比。
:::

## 文件结构

内容层 `versions.json`：

```jsonc
{
    "版本号或变体键": {
        "activity": {
            // 活动内容（与服务器无关）
        },
    },
}
```

档期层 `servers/cn.json`：

```jsonc
{
    "版本号": {
        "version_name": "版本名称",
        "start_time": 开始时间戳,
        "end_time": 结束时间戳,
        "combat": {
            "start_time": 开始时间戳,
            "end_time": 结束时间戳,
            "content": "内容键"  // 可选：仅在与默认版本键不同时出现
        }
    }
}
```

## 字段说明

### 内容层

- `版本号或变体键`：游戏版本号，格式为 `"x.y"`、`"spXX"`（如 `"2.6"`, `"3.1"`, `"sp01"`）；变体键额外带 `@组` 后缀（如 `"3.0@os"`），表示某版本在各服实际内容不一致时的非基准内容
- `activity`：该版本包含的活动内容

#### combat - 战斗活动内容

主线或支线剧情战斗活动。

```jsonc
{
    "combat": {
        "event_type": "MainStory" | "SideStory",  // 活动类型
        "override": {}  // 可选：覆盖配置
    }
}
```

**event_type 说明**：

- `MainStory` - 主线剧情活动
- `SideStory` - 支线剧情活动

#### re-release - 复刻活动内容

往期活动的复刻。`name` 与 `alias` 是复刻活动卡片的匹配文案（`alias` 优先，供 `ActivityRe_releaseChapter` OCR 定位复刻卡片），取值为字符串或字符串数组——数组即多语言候选、中文优先，与 pipeline OCR 的五语展开形态一致；候选按正则 search 匹配（与引擎 OCR `expected` 同语义），英文候选为带词边界的正则（如 `(?i)\bTrailer\b`）。候选为**无标点片段**：各语言活动名按标点拆分后逐段放入（alias 机制本就为规避标点误读而设），短候选已包含长候选时后者不重复保留。各服的复刻卡片候选已按解包语言表预填五语（简/繁/EN 正则/日/韩）；完整原生语言链路仍依赖 pipeline OCR 的五语展开，在此之前外服客户端仍需在游戏设置中切换中文界面。

```jsonc
{
    "re-release": {
        "name": "活动名称",
        "alias": "活动简称",
        "override": {}, // 可选：覆盖配置
    },
}
```

#### anecdote - 轶闻活动

轶闻通常只需配置档期时间窗；确需覆盖节点时，把 `anecdote` 的 `override` 放在内容层（如 `3.1` 的轶闻 override），档期层的 `anecdote` 只承载时间窗。

### 档期层

- `版本号`：不含变体后缀的版本键
- `version_name`：版本名称（从各服公告解析，如 `"疯癫与文明"`, `"Folie et Déraison"`）
- `start_time` / `end_time`：版本窗口，Unix 时间戳（毫秒）
- `combat` / `anecdote` / `re-release`：板块时间窗 `{start_time, end_time}`；板块在该服不存在即不写
- `content`：可选，板块实际使用的内容层键；缺省等于版本号，仅在与默认键不同时出现

## 数据维护

- 自动更新（每日 CI，`tools/activity_data/main.py`）只追加各服档期与内容层的 `combat.event_type` 骨架，不覆盖任何既有内容
- 人工适配随后补内容层：`override`、复刻 `name` / `alias` 等
- 复刻窗口落地而内容未补时，`DuringRe_release` 会拒绝匹配并走 `ActivityRe_releaseChapterError`；一致性测试（`tests/test_activity_data.py`）会在发布前拦下这类缺口

## override 覆盖配置

### 概述

`override` 字段用于覆盖默认的节点识别和动作配置，以适配特定活动的特殊界面或流程。

### 结构

```jsonc
{
    "override": {
        "节点名称": {
            "recognition": {}, // 识别配置
            "action": {}, // 动作配置
            "next": [], // 下一个节点列表
            "focus": {}, // 焦点配置（用于提示信息）
        },
    },
}
```

### 配置说明

`override` 用于覆盖默认节点的配置，支持以下字段：

- `recognition` - 覆盖识别配置（识别区域、识别类型、期望内容等）
- `action` - 覆盖动作配置（点击位置、滑动参数等）
- `next` - 覆盖下一个节点列表
- `focus` - 设置焦点提示信息（用于显示警告或说明）

### 配置示例

#### 示例 1：覆盖识别区域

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

#### 示例 2：覆盖动作目标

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

#### 示例 3：覆盖下一个节点

```jsonc
{
    "override": {
        "JudgeDuringRe_release": {
            "next": ["ActivityMainChapter"],
        },
    },
}
```

#### 示例 4：设置焦点提示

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

## 使用说明

这些数据主要用于：

1. **活动判断**：根据当前时间判断哪些活动正在进行
2. **版本识别**：识别当前游戏版本
3. **界面适配**：通过 override 配置适配不同活动的特殊界面
4. **流程定制**：为特定活动定制专门的执行流程
