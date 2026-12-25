---
order: 6
icon: mdi:information-outline
description: What each M9A automated task does — starting the game, collecting from the Wilderness, daily tasks — and which options each one exposes.
---

# Feature Introduction

## Start Game

Start the game and wait for it to enter the main interface.

::: warning
This feature is currently not supported on the Global server PC client. If you need this feature, please configure it in Software Settings → Launch Settings.
:::

## Collect Wasteland

Collect wasteland production, including the following options:

- **Wellspring**: Collect wellspring production
- **Gather Magic Essence**: Collect magic essence production items
- **Deliver Orders**: Complete order delivery

## Daily Psychube (Will Analysis)

Farm daily free Will Analysis attempts, including the following options:

- **Double Analysis Bonus Battle**: Use stamina for combat when double analysis bonus is available
- **Consume Candy**: Automatically use psychube candy

## Smart Balanced Material Farming

Farm materials: with "Depot maintain" enabled it tops up each material to its target amount; otherwise it farms whichever material you have the least of (insight stages excluded). Options include:

- **Depot maintain**: master switch (off by default); the two settings below appear only when enabled
    - **Participating materials**: tick the materials to top up and fill in each one's target amount and candy uses
- **Consume Candy**: Automatically use candy
- **Custom Combat Count**: Specify combat count. It will consume all stamina when disabled.
- **Drop Statistics Report**: Report stage drop data

## Regular Combat

Execute regular stage combat, including the following options:

- **Custom Combat Stage**: Manually specify combat stage
    - When disabled, you can select stage type (Main Story/Resource/Insight)
    - When enabled, you can input specific main story stage number
- **Consume Candy**: Automatically use candy
- **Custom Combat Count**: Specify combat count. It will consume all stamina when disabled.
- **Drop Statistics Report**: Report stage drop data

::: tip
Chapter 13 has been updated. Welcome to farm new stages to help update the one-image guide!
:::

## Event Token Farming

Farm event stages, including the following options:

- **Rerun Mode**: Choose whether it's a rerun event
- **Event Difficulty**: Select event stage difficulty
- **Consume Candy**: Automatically use candy
- **Custom Combat Count**: Specify combat count

::: warning
When a main story version is live, disabling rerun mode will skip the current task. If you need to farm main story stages, please use the Regular Combat feature.
:::

## Auto Deep Sleep

Automatically complete Deep Sleep battles, including the following options:

- **First Half Formation**: Select formation for the first half area
- **Second Half Formation**: Select formation for the second half area
- **Only Claim Weekly Shallow Sleep Rewards**: Only claim rewards without battling

::: note

- Avoid duplicating first and second half formations
- Supports both old and new formation systems
- Supports custom formation naming
- Future support for formations beyond the first four
  :::

## Auto Awakening Dream

Automatically complete Awakening Dream battles, including the following options:

- **Awakening Dream First Half Formation**: Select formation for the first half area
- **Awakening Dream Second Half Formation**: Select formation for the second half area

::: note

- Avoid duplicating first and second half formations
- Supports both old and new formation systems
- Supports custom formation naming
- Future support for formations beyond the first four
  :::

## Bank Shopping

Automatically purchase specified items at the bank, including the following options:

- **Counter Specials**: Purchase counter special items
- **Lower Counter**: Purchase lower counter items
- **Psychube Observation**: Purchase psychube observation
- **Dream Narrative**: Purchase dream narrative

## Claim Rewards

Claim various rewards, including the following options:

- **Claim Mail Rewards**: Collect rewards from mail
- **Claim Task Rewards**: Claim daily and weekly task rewards
- **Claim Roar Roar Jukebox**: Claim Roar Roar Jukebox rewards
- **Event Box Rewards**: Claim event box rewards
- **Mystery Sea Weekly Sweep Rewards**: Complete the Suspended in the Rain: Mystery Sea "Think" weekly sweep and claim rewards

## Redeem Codes

Automatically enter and redeem codes, including the following options:

- **Custom Redeem Codes**: Enter one or more codes (separated by spaces, commas, or semicolons)

::: note
Already-used codes for the current account are skipped automatically
:::

## Switch Account

Leave the field empty to scroll to the bottom of the account list and switch to the final account. If a target account is provided, the task will keep scrolling through the account list until it finds and switches to that account. The task fails if the target account cannot be found.

::: note

- After switching, you can continue adding tasks for multi-account multi-configuration task execution
- Currently only supports Official server

:::

## Switch Art Framework

Switch the main interface art framework. Available options:

- **Suitcase Standard (Default)**
- **What Icarus Saw**
- **Diminuendo Heartstring**
- **Paper-Cut Plum Adornment**

## Close Game

Close the game process.

::: warning
This feature is currently not supported on the Global server PC client. If you need this feature, please configure it in Software Settings → Launch Settings.
:::

## Outside Deduction: The Series of Dusks

Roguelike mode for farming credits, including the following options:

- **Catalyst Selection**: Choose the catalyst to use (only effective in non-fast mode)
- **Fast Mode**: When enabled, only uses the Arcane Lantern to farm the first floor
- **Deduction Difficulty**: Select deduction difficulty

### Fast Mode

::: warning

1. Before using fast mode, please fully level up `Engrave Growth - Song of Guidance` and `Engrave Growth - Building Code`
2. Please increase difficulty level as much as possible (difficulty 11 achieves maximum credit efficiency of 200%) and max out credit efficiency bonuses in the tech tree to prevent insufficient score of 2,500 leading to farming failure
   :::

### Non-Fast Mode

::: tip

1. Before use, you can pin (mark) four characters in your box as deployment characters
2. Team composition should include a healer
3. Please ensure the last battle was in auto-battle mode before use, M9A cannot check if it's in auto-battle
   :::

::: warning
M9A does not handle story content, tutorials, and other elements that only appear when playing roguelike for the first time. You need to complete these once manually before using this feature.
:::

::: note
Due to the complexity of this feature's implementation, strange issues may occur. If possible, please enable emulator screen recording. When encountering problems, try to preserve sufficient information (all content under `debug` and `logs` directories) so developers can quickly locate and resolve the issue. [Click here to submit an issue](https://github.com/MAA1999/M9A/issues/new/choose)
:::

#### Pinning Demonstration

![Pinning Demonstration](/images/en-us/introduction-pin-example.webp)

#### Pinning Successful

![Pinning Successful](/images/en-us/introduction-pin-success.webp)

## Outside Deduction: The Syndrome of Silence

Syndrome of Silence roguelike mode, including the following options:

- **Battle Formation**: Select battle formation to use
- **Carry a Good Companion**: Choose whether to carry a good companion
- **Difficulty Selection**: Select game difficulty
- **Instrument Selection**: Select instrument to use

::: warning

1. M9A does not process the gameplay instructions page that only appears when playing roguelike for the first time. Please manually progress to at least the second floor before using
2. M9A cannot check if it's in auto-battle mode. Please ensure your most recent battle was in auto-battle mode before using
   :::

::: tip
Based on testing, it's best to choose difficulty 2 or 3 for the mission. Difficulty 4 makes it easy to die in battle
:::

---

## Standalone Tasks

The following tasks need to be **run independently** at specified interfaces and cannot be combined with other tasks:

### Rerun Event Stage Clear

Complete rerun event stage clear according to task list, including the following options:

- **Consume Candy**: Automatically use candy

::: note
This task completes tasks according to the task list, only supports previously completed rerun event stages
:::

### Artefact Masters (Rubbing Acrobatics)

Complete the first floor sweep of the arena.

::: warning
Please manually open the arena page before running this task
:::

### When the Alarm Sounds (High-Level Required)

Complete When the Alarm Sounds sweep, including the following options:

- **Sweep Difficulty**: Select sweep difficulty

::: warning
This feature does not change characters and takes all debuffs, so it's only suitable for high-level teams
:::

::: tip

- Recommended team: Big Three (37, Eternity, 6) + 66, Tooth Fairy + Tutu, or pursuit team
- Please manually open the When the Alarm Sounds main page (with "Rain Mark Tracking" and "Rain Mark Disposal" text in the middle) before use
- **Fast option**: Directly fight boss stage without 5th position buff, suitable for fully-built Big Three + double healer team
- Non-fast mode will max out 5th position buff before fighting boss, improving clear stability
- Test team: 37 + Eternity + Melmoth + Semmelweis + Tutu (note: place main DPS in 5th position)
  :::

### Event Stage Clear (Main Story and Events)

Automatically clear main-story / event stage maps, including the following options:

- **Select Event**: Choose current page, current event, or a specified past event
- **Clear Mode**:
    - **Story/Main**: Automatically detect unfinished stages marked with a gray star next to the stage number and clear them in order; after finishing, it will try Path stages
    - **Exploration Mode**: Unlocked in later event phases; if currently on the Story page it will switch to Exploration first. Main-story maps without Exploration mode are skipped automatically
- **Consume Candy**: Automatically use candy when stamina is depleted

::: warning

- Please manually open the main-story / event stage map page before running this task
- If the task hits mini-games, special tutorials, or other screens it cannot handle, it will stop automatically (error screenshots are saved under `debug/on_error`). Finish those manually, return to the stage map page, and rerun to continue

:::

### Critter Crash Fast Farm

Auto-plays "Challenge Mode" for rewards: prefers 小叶尼塞 as leader, fills the board with 鹿蜀, then upgrades; uses only free refreshes each round.

::: warning

- Start at any of: the event entry page "参与游戏" / the Critter Crash main menu / an ongoing match
- Supports CN server version 4.0
- If 小叶尼塞 is not offered, it picks from the available slots and still plays
- If the encounter (which decides the shop pool) is not on the whitelist (杻阳有兽 / 大大大礼帽 / 库存盘点 / 装修计划), it **forfeits the run and starts over** to reroll, up to 15 times; forfeiting does not affect your rating (in-game prompt: "此时放弃对战评分不变")
- When started from the main menu with an unfinished run (the ✕ next to "箱中对决" is still there), the task forfeits that run first and starts a new one — otherwise it would only resume the old run and never reroll the encounter. Starting from an ongoing match keeps playing that match instead
- After a match wraps up the game may drop back to the event entry page; the task clicks "参与游戏" to get back in and keeps farming. If the page stays on the entry page after that click (it cannot get in), the task **ends normally** instead of erroring out
- Once the rank is maxed (level 8, 「棋艺人生」) the season's rewards are complete, so the task **ends normally** on the main menu instead of farming on
  :::

### Pre-Storm Protocol

Complete Pre-Storm Protocol mini-game, including the following options:

- **Pre-Storm Protocol Farming Mode**: Select corresponding mode based on tutorial progress

::: warning
This task needs to run independently, please navigate to the mini-game main page before running
:::

::: note
This task has two scenarios:

1. Have not defeated the boss on the third day of the tutorial (i.e., clicking "Start Simulation" does not lead to difficulty selection interface)
2. Have defeated the boss on the third day of the tutorial (i.e., clicking "Start Simulation" leads to difficulty selection interface)

Please select the corresponding option based on your situation
:::

### UTTU Flicker Assembly

Automatically clear UTTU Flicker Assembly stages.

::: warning

- Start after configuring your team on the first floor of each UTTU phase
- Clears four floors automatically; trial characters are removed on the next floor, so please use your own characters

:::

### Complete Induction

Complete the Complete Induction mini-game.

::: warning
This task needs to run independently. Please navigate to the mini-game main page before running.
:::

::: note
Please complete one full round manually first to finish the tutorial, then start the task on the interface with the "Start Research" button.
:::

### 8-bit Arcade Show

Farms Pixel Cassettes in the 4.1 "8-bit Arcade Show: Dungeon Survivors" (spent in the Noise Tracker reward track), including the following options:

- **Movement Input**: taps the on-screen D-pad by default; switch to the keyboard arrow keys on PC if tapping does not move the character

Each run: enter One-Way Coin I → pick a blessing → clear the 3 normal levels of stage 1 → pause at the boss level and return to the hall to settle → start again. A run takes about 3 minutes and pays 30 Pixel Cassettes and 30 Pixel Gems.

- **In a level**: moves in a fixed up→left→down→right rhythm; during "Defeat all monsters" it walks toward a straggler once only a few monsters remain and none is inside weapon range, and sweeps a wider area if no monster is visible for several steps
- **Shop (Underground Exchange)**: buys affordable stat-only Muse relics (damage, attack range, HP, crit, dodge) from left to right, skips relics that spawn bombs or summons or change shop rules, and buys nothing in the shop right before the boss

::: warning
This task needs to run on its own and loops until you stop it. You can start it from the game's main screen, the event page, or the Muse arcade hall.
:::

::: note
The first entry into the mode forces a tutorial. Finish it by hand once before using this task.
:::

### Corner of the Otherworld

Uses up the day's Afterglow (余光) in the permanent mode "Corner of the Otherworld" (隙中仙境), continuing from whatever stage the account is at. It has no options.

Flow: tidy up the town → fill empty slots on the exploration map → advance 5 rounds → repeat until Afterglow runs out. Tidying up the town includes:

- **Upgrading**: upgrades buildings whenever resources allow, in no particular priority
- **Recruiting**: only when a goal asks for more companions or when a slot has nobody to fill it, up to 3 each time
- **Assigning**: fills empty slots in production buildings with idle companions (not the dormitory or the academy), picking those with the thumbs-up mark first; assigned companions are never replaced or moved from elsewhere

::: warning
Finish the mode's opening tutorial first, until Explore appears at the top right of the town. Unlock new buildings yourself; the task staffs and upgrades them afterwards. Afterglow comes from spending stamina (1 for every 30, up to 25), so place this task after the ones that spend stamina.
:::

::: note
It does not take market orders, reroll specialties, level up companions, or open stories. Two-choice events while advancing always take the first option.
:::

### Character Upgrade (beta)

Automatically upgrade the character (resonance + level) when entering the character detail page, until materials are insufficient or the cap (Insight 3 / Resonance 9) is reached. After each Insight breakthrough the character starts again at level 1 of the next Insight tier (Insight 1: 1→30, Insight 2: 1→40, ...); the task ends at 1/60 after the final breakthrough and does not keep leveling — that part is left to you. It includes the following options:

- **Consume Candy**: Automatically use candy when stamina is insufficient

::: warning
Please manually enter the character detail page (showing "Personal Attributes") before running.
Only supports farming attribute breakthrough materials; non-attribute breakthrough materials need to be farmed manually.
This is a beta feature; please report any issues encountered.
:::

### Trust Rewards

Starting from the main interface, the task enters the character list and scans downward from the current list position for red dots or `NEW` badges at the upper-right corners of cards. It only opens marked characters to check for and collect Single/Culture trust rewards.

::: note
Start the task from the main interface. A `NEW` badge replaces the red dot display, so characters marked `NEW` are also opened for confirmation; unmarked characters are not opened one by one.
:::
