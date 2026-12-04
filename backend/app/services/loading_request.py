"""车队装车请求领域服务：登记车队的装车请求与库边实际交接。

装车请求提交后车辆可能尚未离库：
- 登记交接时记录实际交过的箱，重新打开旧交接即可追查实际交接；
- 未实交且受封存影响的箱不能另开一份出库到车边（出库发运会拦截）；
- 复测确认期间仍可查询本车正在等待哪份复测和封存原因。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.sealing import (
    active_seals,
    box_outbound_block_reason,
    parse_box_list,
    retests_for_seal,
    sealed_boxes,
)
from app.store import store


class LoadingRequestService(BaseModuleService):
    MODULE = "loading_request"
    ENTITY = "装车请求"
    OPERATION_TERM = "登记装车请求"
    LIST_FIELDS = [
        "登记编号", "车队车辆", "关联仓储批次", "请求货架", "请求箱号",
        "请求时间", "实交箱号", "交接时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["车队车辆", "关联仓储批次", "请求货架", "请求箱号", "请求时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "登记装车请求": "待确认",
        "提交确认": "待确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None
    CASCADE_CHECK = False
    CODE_PREFIX = "LR"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is not None:
            # 装车请求是等待处理事项，登记后保持待确认直到完成交接。
            entry["status"] = "待确认"
            entry["pending"] = True
            entry["实交箱号"] = ""
            entry["交接时间"] = ""
        return entry, errors

    def register_handover(
        self, request_id: int, handed_boxes: Any, handover_time: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """登记库边实际交接的箱；封存中的箱不能交接装车。"""
        with store.edit(self.MODULE):
            request = store.find(self.MODULE, request_id)
            if request is None:
                return None, f"{self.ENTITY} {request_id} 不存在或已归档"
            if request.get("status") != "待确认":
                return None, f"装车请求 {request.get('登记编号')} 状态为 {request.get('status')}，不能重复交接"

            handed = parse_box_list(handed_boxes)
            requested = parse_box_list(request.get("请求箱号"))
            unknown = [box_no for box_no in handed if box_no not in requested]
            if unknown:
                return None, (
                    f"实际交接箱 {'、'.join(unknown)} 不在请求 {request.get('登记编号')} 的请求范围内，"
                    "请重新核对装车请求")

            for box_no in handed:
                reason = box_outbound_block_reason(box_no, exclude_request_id=request["id"])
                if reason:
                    return None, reason

            request["实交箱号"] = "、".join(handed)
            request["交接时间"] = handover_time
            request["status"] = "已确认"
            request["pending"] = False

        # 主事务提交后再更新箱位：只有实际交过的箱标记离库，未实交箱保留在架继续追查。
        for box in store.rows("box_ledger"):
            if str(box.get("箱号")) in handed:
                store.update_row("box_ledger", box["id"], {"箱状态": "已离库"})
        return request, f"装车请求 {request['登记编号']} 已登记实际交接 {len(handed)} 箱"

    def waiting_detail(self, request_id: int) -> dict[str, Any]:
        """车辆尚未离库时，查询本车在等待的封存、复测与解封凭证。"""
        request = store.find(self.MODULE, request_id)
        if request is None:
            return {"error": f"装车请求 {request_id} 不存在或已归档"}

        requested = parse_box_list(request.get("请求箱号"))
        handed = parse_box_list(request.get("实交箱号"))
        affected = [box_no for box_no in requested if box_no not in handed]

        seal_rows = []
        for seal in active_seals():
            covered = [box_no for box_no in sealed_boxes(seal) if box_no in affected]
            if not covered:
                continue
            retests = retests_for_seal(str(seal.get("登记编号")))
            seal_rows.append({
                "封存编号": seal.get("登记编号"),
                "封存状态": seal.get("status"),
                "封存原因": seal.get("封存原因"),
                "受影响箱": covered,
                "等待复测": [
                    {
                        "复测编号": retest.get("登记编号"),
                        "状态": retest.get("status"),
                        "是否错架样本": retest.get("是否错架样本"),
                        "错架箱号": retest.get("错架箱号"),
                        "复测箱号": retest.get("复测箱号"),
                    }
                    for retest in retests
                ],
                "解封凭证": [
                    {
                        "凭证编号": voucher.get("登记编号"),
                        "状态": voucher.get("status"),
                    }
                    for voucher in store.rows("unlock_voucher")
                    if voucher.get("关联封存登记") == seal.get("登记编号")
                ],
            })
        return {
            "装车请求": request.get("登记编号"),
            "车队车辆": request.get("车队车辆"),
            "是否离库": request.get("status") != "待确认" or bool(handed),
            "请求箱号": requested,
            "实交箱号": handed,
            "未实交且受影响箱": affected,
            "等待项": seal_rows,
        }
