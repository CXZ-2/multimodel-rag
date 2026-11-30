"""本项目数据库已核实以UTC存储无时区时间戳；对外显式标注。"""
from datetime import datetime, timezone


def utc_timestamp(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
