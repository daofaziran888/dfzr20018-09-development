"""温控封存流转专用接口：车队交接登记与待离库等待查询。

通用资源接口已覆盖各模块的查询、登记和动作；这里补充不能由单一模块动作
表达的两类跨领域操作。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.schemas import ActionResult, HandoverPayload
from app.services import service_for

router = APIRouter(prefix="/api", tags=["温控封存流转"])


@router.post("/loading_request/{request_id}/handover", response_model=ActionResult)
def register_handover(request_id: int, payload: HandoverPayload) -> ActionResult:
    """登记车队实际交接的箱；封存箱或未离库的重复出库会在此拦截。"""
    service = service_for("loading_request")
    entry, message = service.register_handover(
        request_id, payload.handed_boxes, payload.handover_time.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/loading_request/{request_id}/waiting")
def waiting_detail(request_id: int) -> dict:
    """车辆尚未离库时，查询本车在等哪份复测、封存原因与解封凭证状态。"""
    service = service_for("loading_request")
    result = service.waiting_detail(request_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result
