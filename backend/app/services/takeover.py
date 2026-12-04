"""超时回收接管领域服务：待接续查询单、死信队列领取与接管回写。

流程：
1. 值班员对待接管的超时回收登记建立「待接续查询单」，查询单固化一份有序快照，
   翻页过程不受后续登记或派工影响。
2. 死信队列凭查询单逐页领取，领取在跨模块事务内原子完成：写回回收待办并留受理记录。
3. 同一回收记录的重复领取只回显已经受理的结果，不会二次派工。
4. 掉线恢复后凭原回收号补报实际派单号，受理记录与回收待办都按原号可追溯。
"""
from __future__ import annotations

from typing import Any

from app.store import store

TICKET_MODULE = "timeout_ticket"
CLAIM_MODULE = "timeout_claim"
TIMEOUT_MODULE = "timeout"

# 排序键与超时回收列表保持一致：回收时间为主、id 兜底，相同回收时间也能稳定定位。
SORT_KEY = lambda row: (str(row.get("回收时间", "")), int(row.get("id", 0)))


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


class TimeoutTakeoverService:
    """接管流程不注册进通用资源路由，由专用路由 /api/timeout-takeover 调用。"""

    def _open_rows(self) -> list[dict[str, Any]]:
        """待接管：仍挂起（pending）且未被任何受理记录领走的回收记录。"""
        claimed_ids = {int(row["回收记录id"]) for row in store.rows(CLAIM_MODULE)}
        rows = [
            row for row in store.rows(TIMEOUT_MODULE)
            if row.get("pending") and int(row["id"]) not in claimed_ids
        ]
        rows.sort(key=SORT_KEY)
        return rows

    def create_ticket(self, filters: dict[str, str] | None = None) -> dict[str, Any]:
        """建立待接续查询单：固化当前待接管记录的有序 id 快照。"""
        with store.edit_many(TICKET_MODULE, TIMEOUT_MODULE, CLAIM_MODULE):
            rows = self._open_rows()
            for field, expected in (filters or {}).items():
                expected = expected.strip()
                if expected:
                    rows = [
                        row for row in rows
                        if expected.casefold() in str(row.get(field, "")).casefold()
                    ]
            tickets = store.rows(TICKET_MODULE)
            ticket = {
                "id": _next_id(tickets),
                "查询单号": f"TK-{len(tickets) + 1:04d}",
                "筛选条件": {key: value for key, value in (filters or {}).items() if value.strip()},
                "快照ids": [int(row["id"]) for row in rows],
                "快照条数": len(rows),
            }
            tickets.append(ticket)
            return dict(ticket)

    def _get_ticket(self, ticket_id: int) -> dict[str, Any] | None:
        return store.find(TICKET_MODULE, ticket_id)

    def ticket_page(
        self, ticket_id: int, cursor: int = 0, size: int = 20
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        """按查询单快照取一页。游标是快照下标，已领记录会标注受理信息但仍留在原位，
        保证快照顺序、分页位置在派工后不变。"""
        ticket = self._get_ticket(ticket_id)
        if ticket is None:
            raise KeyError(ticket_id)
        snapshot = list(ticket["快照ids"])
        if cursor < 0 or cursor > len(snapshot):
            raise ValueError("cursor")
        page_ids = snapshot[cursor:cursor + size]
        timeout_rows = {int(row["id"]): row for row in store.rows(TIMEOUT_MODULE)}
        claims_by_timeout = {
            int(row["回收记录id"]): row for row in store.rows(CLAIM_MODULE)
        }
        items: list[dict[str, Any]] = []
        for timeout_id in page_ids:
            row = timeout_rows.get(timeout_id)
            if row is None:
                continue
            claim = claims_by_timeout.get(timeout_id)
            item = dict(row)
            item["已领取"] = claim is not None
            item["接管受理"] = dict(claim) if claim else None
            items.append(item)
        next_cursor = cursor + size
        return dict(ticket), items, next_cursor if next_cursor < len(snapshot) else None

    def claim(
        self, ticket_id: int, timeout_id: int, executor: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """死信队列凭查询单领取一条回收记录。

        返回 (受理记录, 消息, 是否新建)；重复领取时受理记录原样回显、ok 语义不变，
        不会把同一条记录再派给另一位执行器。
        """
        with store.edit_many(TICKET_MODULE, TIMEOUT_MODULE, CLAIM_MODULE):
            ticket = self._get_ticket(ticket_id)
            if ticket is None:
                return None, f"待接续查询单 {ticket_id} 不存在", False
            if timeout_id not in ticket["快照ids"]:
                return None, f"回收记录 {timeout_id} 不在查询单 {ticket_id} 的接续清单内", False
            timeout_row = store.find(TIMEOUT_MODULE, timeout_id)
            if timeout_row is None:
                return None, f"超时回收 {timeout_id} 不存在或已归档", False

            claims = store.rows(CLAIM_MODULE)
            existing = next(
                (row for row in claims if int(row["回收记录id"]) == timeout_id), None
            )
            if existing is not None:
                # 幂等：重复提交同一条接管申请，只认已经领走的结果。
                return dict(existing), f"回收记录已由执行器「{existing['执行器编号']}」领走，回显原受理", False

            if not timeout_row.get("pending"):
                return None, f"超时回收 {timeout_id} 已办结，不在待接管范围内", False

            claim = {
                "id": _next_id(claims),
                "受理编号": f"CL-{len(claims) + 1:04d}",
                "查询单号": ticket["查询单号"],
                "回收记录id": timeout_id,
                "关联回收号": timeout_row.get("租约编号", ""),
                "执行器编号": executor.strip(),
                "接管状态": "已受理",
                "派单号": "",
                "备注": (remark or "").strip(),
            }
            claims.append(claim)

            # 接管结果回写回收待办：状态字段保持原有流转，只追加接管去向信息，
            # 原回收编号（租约编号）不变，已受理记录仍可按原编号追查。
            timeout_row["接管状态"] = "已受理"
            timeout_row["接管受理编号"] = claim["受理编号"]
            timeout_row["接管执行器"] = claim["执行器编号"]
            timeout_row["派单号"] = ""
            return dict(claim), "接管申请已受理，回收待办已回写", True

    def report_dispatch(
        self, timeout_id: int, dispatch_no: str
    ) -> tuple[dict[str, Any] | None, str]:
        """接手方恢复连接后补报实际派单号，凭原回收记录 id 核到真实去向。"""
        dispatch_no = dispatch_no.strip()
        if not dispatch_no:
            return None, "派单号不能为空"
        with store.edit_many(TIMEOUT_MODULE, CLAIM_MODULE):
            claim = next(
                (row for row in store.rows(CLAIM_MODULE)
                 if int(row["回收记录id"]) == timeout_id),
                None,
            )
            if claim is None:
                return None, f"回收记录 {timeout_id} 尚未受理接管，无法补报派单号"
            claim["派单号"] = dispatch_no
            claim["接管状态"] = "已派单"
            timeout_row = store.find(TIMEOUT_MODULE, timeout_id)
            if timeout_row is not None:
                timeout_row["派单号"] = dispatch_no
                timeout_row["接管状态"] = "已派单"
            return dict(claim), "实际派单号已补报，受理记录与回收待办均已更新"

    def list_claims(
        self, *, recovery_no: str | None = None, executor: str | None = None
    ) -> list[dict[str, Any]]:
        """已领记录查询：可按关联回收号追踪，也可按执行器过滤。"""
        rows = list(store.rows(CLAIM_MODULE))
        if recovery_no and recovery_no.strip():
            key = recovery_no.strip().casefold()
            rows = [row for row in rows if key in str(row.get("关联回收号", "")).casefold()]
        if executor and executor.strip():
            key = executor.strip().casefold()
            rows = [row for row in rows if key in str(row.get("执行器编号", "")).casefold()]
        rows.sort(key=lambda row: int(row["id"]))
        return [dict(row) for row in rows]


takeover_service = TimeoutTakeoverService()
