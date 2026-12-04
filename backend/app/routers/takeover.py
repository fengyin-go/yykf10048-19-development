"""超时回收接管接口：待接续查询单、分页领取、派单补报与已领记录追踪。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.services.timeout import TimeoutService
from app.services.takeover import takeover_service

router = APIRouter(prefix="/api/timeout-takeover", tags=["超时回收接管"])


class TicketCreatePayload(BaseModel):
    filters: dict[str, str] = Field(default_factory=dict)


class ClaimPayload(BaseModel):
    executor: str
    remark: str | None = None


class DispatchPayload(BaseModel):
    dispatch_no: str


@router.post("/tickets")
def create_ticket(payload: TicketCreatePayload) -> dict[str, Any]:
    unknown = set(payload.filters) - set(TimeoutService.LIST_FIELDS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"不支持的筛选字段：{'、'.join(sorted(unknown))}")
    ticket = takeover_service.create_ticket(payload.filters)
    return {"ok": True, "message": "待接续查询单已建立", "ticket": ticket}


@router.get("/tickets/{ticket_id}")
def ticket_page(
    ticket_id: int,
    cursor: int = Query(default=0, ge=0),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    try:
        ticket, items, next_cursor = takeover_service.ticket_page(ticket_id, cursor, size)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"待接续查询单 {ticket_id} 不存在")
    except ValueError:
        raise HTTPException(status_code=400, detail="游标超出查询单快照范围")
    return {
        "ticket": ticket,
        "items": items,
        "cursor": cursor,
        "size": size,
        "next_cursor": next_cursor,
    }


@router.post("/tickets/{ticket_id}/claims")
def claim(ticket_id: int, timeout_id: int, payload: ClaimPayload) -> dict[str, Any]:
    executor = payload.executor.strip()
    if not executor:
        raise HTTPException(status_code=400, detail="执行器编号不能为空")
    record, message, created = takeover_service.claim(
        ticket_id, timeout_id, executor, payload.remark)
    if record is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "created": created, "claim": record}


@router.post("/timeouts/{timeout_id}/dispatch")
def report_dispatch(timeout_id: int, payload: DispatchPayload) -> dict[str, Any]:
    record, message = takeover_service.report_dispatch(timeout_id, payload.dispatch_no)
    if record is None:
        raise HTTPException(status_code=409, detail=message)
    return {"ok": True, "message": message, "claim": record}


@router.get("/claims")
def list_claims(
    recovery_no: str | None = Query(default=None),
    executor: str | None = Query(default=None),
) -> dict[str, Any]:
    items = takeover_service.list_claims(recovery_no=recovery_no, executor=executor)
    return {"items": items, "total": len(items)}
