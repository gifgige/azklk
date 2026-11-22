"""Shared Markdown front matter, filename, date, and metadata parsing."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from typing import Any

from .errors import ToolError

FRONT_MATTER_PATTERN = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
YAML_KEY_PATTERN = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
YEAR_FILENAME_PATTERN = re.compile(r"^(?P<year>(?:19|20)\d{2})\s*(?P<rest>.*)$")
TIMESTAMP_PATTERN = re.compile(
    r"更新时间[：:]\s*(\d{4})年(\d{2})月(\d{2})日(?:\s*(\d{2})时(\d{2})分(\d{2})秒)?"
)
SLUG_PATTERN = re.compile(r"^[a-z0-9\u4e00-\u9fff]+(?:-[a-z0-9\u4e00-\u9fff]+)*$")
LIST_SPLIT_PATTERN = re.compile(r"\s*,\s*")
DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S")
SLUG_MAX_LENGTH = 72

YAML_RESERVED = frozenset(
    {"yes", "no", "true", "false", "on", "off", "null", "~", "y", "n"}
)

# Channel vocabulary derived from legacy filename prefixes / source suffixes.
CHANNEL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("douyin", ("抖音",)),
    ("baidu", ("百度",)),
    ("lottery-analysis", ("走势", "规律", "公式", "计算", "技巧", "开奖", "计划", "预测")),
    ("platform-review", ("官网", "平台", "软件", "app", "下载", "正规", "下载安装")),
    ("mentor-program", ("导师", "带赚", "回血", "包赔", "一对一", "单带")),
)
DEFAULT_CHANNEL = "general"


class ParseError(ToolError):
    """A parsing or normalization step failed."""
