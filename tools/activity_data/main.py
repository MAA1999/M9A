import json
import os
import sys
from typing import Any, Literal

from analyzeContent import analyzeContent
from getContent import getContent

SECTION_NAMES = ("combat", "anecdote", "re-release")
SCHEDULE_DIR = "data/activity/servers"
VERSIONS_PATH = "data/activity/versions.json"


def _atomic_write_json(file_path: str, data: Any) -> None:
    """同目录临时文件写完后再原子替换，避免写入失败截断既有共享数据。"""
    tmp_path = f"{file_path}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
            f.write("\n")
        os.replace(tmp_path, file_path)
    except Exception:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _section_times(activity: dict[str, Any], section: str) -> dict[str, Any] | None:
    """从解析结果里提取板块时间窗（档期层只存时间，内容归 versions.json）。"""
    block = activity.get(section)
    if not isinstance(block, dict):
        return None
    times = {field: block[field] for field in ("start_time", "end_time") if field in block}
    return times or None


def save_schedule_entry(resource: Any, version_id: Any, entry: dict[str, Any]) -> Literal["saved", "skipped", "failed"]:
    """将新版本档期合并进 data/activity/servers/<resource>.json。

    返回 saved / skipped（版本已存在）/ failed（解析、读取或写入失败）。
    """
    file_path = f"{SCHEDULE_DIR}/{resource}.json"

    if os.path.exists(file_path):
        try:
            with open(file_path, encoding="utf-8") as f:
                try:
                    existing_data = json.load(f)
                    print(f"Successfully loaded existing data from {file_path}")
                except json.JSONDecodeError:
                    # 档期历史不可由公告重新生成，解析失败时中止，绝不以空数据覆写
                    print(f"Error: {file_path} contains invalid JSON, aborting without overwrite")
                    return "failed"

            if version_id in existing_data:
                print(f"Version {version_id} already exists in {file_path}, skipping")
                return "skipped"

            merged_data = {**existing_data, version_id: entry}
            print("Merging new version schedule with existing data")

        except Exception as e:
            print(f"Error reading {file_path}: {e}")
            return "failed"
    else:
        print(f"{file_path} does not exist, creating new file")
        merged_data = {version_id: entry}

    os.makedirs(SCHEDULE_DIR, exist_ok=True)
    try:
        _atomic_write_json(file_path, merged_data)
        print(f"Successfully saved schedule to {file_path}")
        return "saved"
    except Exception as e:
        print(f"Error writing to {file_path}: {e}")
        return "failed"


def upsert_content(version_id: Any, activity: dict[str, Any]) -> bool:
    """新版本的内容层骨架：仅当版本键不存在时写入 combat.event_type。

    人工适配（override / 复刻 name 等）后续直接补在 versions.json
    对应版本键上；自动更新不覆盖既有内容。
    """
    combat = activity.get("combat", {})
    event_type = combat.get("event_type") if isinstance(combat, dict) else None
    if not event_type:
        print(f"Version {version_id} has no combat event_type, schedule untouched")
        return False

    if os.path.exists(VERSIONS_PATH):
        try:
            with open(VERSIONS_PATH, encoding="utf-8") as f:
                try:
                    versions = json.load(f)
                except json.JSONDecodeError:
                    # 共享内容层承载人工适配且四服依赖，解析失败时中止，绝不重置
                    print(f"Error: {VERSIONS_PATH} contains invalid JSON, aborting without overwrite")
                    return False
        except Exception as e:
            print(f"Error reading {VERSIONS_PATH}: {e}")
            return False
    else:
        print(f"{VERSIONS_PATH} does not exist, creating new file")
        versions = {}

    if version_id in versions:
        existing = versions[version_id]
        existing_activity = existing.get("activity") if isinstance(existing, dict) else None
        existing_combat = existing_activity.get("combat") if isinstance(existing_activity, dict) else None
        existing_event_type = existing_combat.get("event_type") if isinstance(existing_combat, dict) else None
        if not isinstance(existing_event_type, str) or not existing_event_type:
            print(
                f"Version {version_id} already exists in {VERSIONS_PATH} "
                "but has no combat.event_type, content untouched"
            )
            return False
        print(f"Version {version_id} already exists in {VERSIONS_PATH}, content untouched")
        return True

    versions[version_id] = {"activity": {"combat": {"event_type": event_type}}}
    try:
        _atomic_write_json(VERSIONS_PATH, versions)
        print(f"Successfully saved content skeleton to {VERSIONS_PATH}")
        return True
    except Exception as e:
        print(f"Error writing to {VERSIONS_PATH}: {e}")
        return False


if __name__ == "__main__":
    updated_resources = []
    skipped_resources = []
    failed_resources = []

    for resource in ["cn", "en", "jp", "tw"]:
        try:
            success, result = getContent(resource)
            if not success:
                print(f"[{resource}] Failed to fetch matching activity notice")
                failed_resources.append(resource)
                continue

            if result is None:
                print(f"[{resource}] Fetch reported success but returned empty result")
                failed_resources.append(resource)
                continue

            activity = analyzeContent(resource, result[-1])
            combat = activity.get("combat", {})
            start_time = combat.get("start_time")
            combat_end_time = combat.get("end_time")

            if start_time is None or combat_end_time is None:
                print(f"[{resource}] Parsed notice but combat time is incomplete, skipping version {result[1]}")
                failed_resources.append(resource)
                continue

            version_id = result[1]
            print(f"Processing {resource} data for version: {version_id}")

            end_time = combat_end_time + 3 * 24 * 60 * 60 * 1000
            entry = {
                "version_name": result[2],
                "start_time": start_time,
                "end_time": end_time,
            }
            for section in SECTION_NAMES:
                times = _section_times(activity, section)
                if times:
                    entry[section] = times

            # 内容骨架先行：骨架缺失或写入失败时不落档期，避免提交只有时间窗、
            # 运行时按"作战内容缺失"静默跳过的半成品更新（重试时骨架已存在可补齐）
            content_ok = upsert_content(version_id, activity)
            if not content_ok:
                print(f"[{resource}] Content skeleton missing or failed for version {version_id}, schedule untouched")
                failed_resources.append(resource)
                continue

            saved = save_schedule_entry(resource, version_id, entry)
            if saved == "saved":
                updated_resources.append(resource)
            elif saved == "skipped":
                skipped_resources.append(resource)
            else:
                print(f"[{resource}] Failed to save schedule for version {version_id}")
                failed_resources.append(resource)
        except Exception as e:
            print(f"[{resource}] Unexpected error: {e}")
            failed_resources.append(resource)

    print(
        "Summary:",
        {
            "updated": updated_resources,
            "skipped": skipped_resources,
            "failed": failed_resources,
        },
    )
    if failed_resources:
        sys.exit(1)
