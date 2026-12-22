"""面向客户端的 Agent 文案。游戏 OCR 的语言由 pipeline 独立处理。"""

import json
from functools import lru_cache
from pathlib import Path

from . import pienv
from .logger import logger
from .runtime_paths import get_runtime_paths

DEFAULT_LANGUAGE = "zh_cn"
LANGUAGES = ("zh_cn", "en_us")


@lru_cache(maxsize=8)
def _read(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("读取译文失败 {}: {}", path, exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, str) and v.strip()}


def t(key: str, **values: str | int) -> str:
    """优先使用客户端语言，缺少译文或参数不匹配时回退到简中，最后保留键名。"""
    lang = pienv.client_language().strip().lower().replace("-", "_")
    languages = [DEFAULT_LANGUAGE]
    if lang in LANGUAGES and lang != DEFAULT_LANGUAGE:
        languages.insert(0, lang)
    root = get_runtime_paths().resolve("locales")
    # Agent 词条优先。共享的 PI 选项名（例如材料名和关卡）直接读界面语言表。
    for directory in (root / "agent", root):
        for code in languages:
            template = _read(directory / f"{code}.json").get(key)
            if template is None:
                continue
            try:
                return template.format_map(values)
            except (KeyError, ValueError, AttributeError, IndexError, TypeError):
                logger.warning("译文占位符不匹配 {} ({})", key, code)
    return key
