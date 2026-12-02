"""教学链协会整改会签服务 —— 通用序列化/时间工具（仅用标准库）。"""

from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from typing import Any


def as_date(value: Any) -> date:
    """把 ISO 字符串 / date / datetime 统一成 date。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def as_dt(value: Any) -> datetime:
    """把 ISO 字符串 / date 统一成 datetime（naive，按本地业务时钟解释）。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, 9, 0, 0)
    return datetime.fromisoformat(str(value))


def jsonable(obj: Any) -> Any:
    """把领域对象递归转成可 JSON 序列化的原生结构。"""
    if is_dataclass(obj):
        return {k: jsonable(v) for k, v in asdict(obj).items()}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [jsonable(v) for v in obj]
    return obj


def dumps(obj: Any, *, indent: int | None = 2) -> str:
    return json.dumps(jsonable(obj), ensure_ascii=False, indent=indent, sort_keys=False)


def canonical_json(obj: Any) -> str:
    """签名用的规范化 JSON（键排序、无空白、非 ASCII 不转义）。"""
    return json.dumps(
        jsonable(obj),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
