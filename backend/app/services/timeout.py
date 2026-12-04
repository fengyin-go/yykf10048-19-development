"""超时回收领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class TimeoutService(BaseModuleService):
    MODULE = "timeout"
    ENTITY = "超时回收"
    OPERATION_TERM = "回收确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["租约编号", "超时时长", "回收时间", "回收原因", "负责人", "附注"]
    REQUIRED_FIELDS = ["租约编号", "超时时长", "回收时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"回收确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        # 复用基类的筛选规则，但改用稳定次序：回收时间相同的记录按 id 区分，
        # 保证翻页与同分钟录入场景下逐条定位都不会错位。
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        rows.sort(key=lambda row: (str(row.get("回收时间", "")), int(row.get("id", 0))))
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total
