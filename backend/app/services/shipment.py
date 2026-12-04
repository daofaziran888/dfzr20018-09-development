"""出库发运领域服务：校验订单和仓储批次已确认后才允许发运。

温控封存联动规则：
- 登记发运时若填写出库箱号，未实交的装车请求与生效封存会拦截出库，
  未实交且受影响的箱不能另开一份出库到车边；
- 存在生效封存的批次须凭温控解封凭证登记，凭证按实际出库批次核销；
- 复测确认期间车辆仍可通过装车请求的等待查询查看在等哪份检测。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.sealing import (
    active_seals_for_batch,
    batch_outbound_block_reason,
    parse_box_list,
)
from app.store import store


class ShipmentService(BaseModuleService):
    MODULE = "shipment"
    ENTITY = "发运单"
    OPERATION_TERM = "登记发运"
    LIST_FIELDS = [
        "发运批次", "承运单位", "发运日期", "收货地址", "出库箱号", "温控解封凭证",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["发运批次", "承运单位", "发运日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记发运": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None

    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors = []
        purchase_id = values.get("关联订单")
        if purchase_id:
            po = store.find_by_field("purchase", "登记编号", purchase_id)
            if po is None:
                errors.append(f"采购订单 {purchase_id} 不存在")
            elif po.get("status") != "已确认":
                errors.append(f"采购订单 {purchase_id} 状态为 {po.get('status')}，需先确认订单")
        warehouse_id = values.get("关联仓储批次")
        if warehouse_id:
            wh = store.find_by_field("warehouse", "登记编号", warehouse_id)
            if wh is None:
                errors.append(f"仓储批次 {warehouse_id} 不存在")
            elif wh.get("status") != "已确认":
                errors.append(f"仓储批次 {warehouse_id} 状态为 {wh.get('status')}，需先确认入库")

        # 出库箱号级拦截：未实交装车请求优先，其次是生效封存。
        box_nos = parse_box_list(values.get("出库箱号"))
        unknown = [box_no for box_no in box_nos
                   if store.find_by_field("box_ledger", "登记编号", box_no) is None]
        if unknown:
            errors.append(f"出库箱 {'、'.join(unknown)} 在货架箱位台账中不存在")
        if warehouse_id:
            wrong_batch = [
                box_no for box_no in box_nos
                if (box := store.find_by_field("box_ledger", "登记编号", box_no)) is not None
                and box.get("关联仓储批次") != warehouse_id
            ]
            if wrong_batch:
                errors.append(
                    f"出库箱 {'、'.join(wrong_batch)} 不属于仓储批次 {warehouse_id}，"
                    "出库发运须用实际批次登记")
            block_reason = batch_outbound_block_reason(str(warehouse_id), box_nos)
            if block_reason:
                errors.append(block_reason)

            # 批次仍有生效封存时必须凭温控解封凭证，并核对凭证覆盖范围。
            active_seals = active_seals_for_batch(str(warehouse_id))
            voucher_id = str(values.get("温控解封凭证") or "").strip()
            if active_seals and not voucher_id:
                errors.append(
                    f"仓储批次 {warehouse_id} 存在生效封存 "
                    f"{'、'.join(seal.get('登记编号', '') for seal in active_seals)}，"
                    "须凭覆盖封存箱的温控解封凭证才能登记发运")
            elif voucher_id:
                voucher = store.find_by_field("unlock_voucher", "登记编号", voucher_id)
                if voucher is None:
                    errors.append(f"温控解封凭证 {voucher_id} 不存在")
                elif voucher.get("关联仓储批次") != str(warehouse_id):
                    errors.append(
                        f"凭证 {voucher_id} 属于批次 {voucher.get('关联仓储批次')}，"
                        f"与实际出库批次 {warehouse_id} 不一致")
                elif voucher.get("status") != "待使用":
                    errors.append(
                        f"温控解封凭证 {voucher_id} 状态为 {voucher.get('status')}，不能用于本次出库")
        return errors

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 全部校验（含封存拦截与凭证核对）先在基类登记流程里完成；
        # 凭证核销放在登记成功之后，避免登记失败时凭证被提前消耗、无法随失败回滚。
        entry, errors = super().create_entry(values)
        if entry is None:
            return None, errors

        voucher_id = str(values.get("温控解封凭证") or "").strip()
        if voucher_id:
            from app.services import service_for
            voucher_service = service_for("unlock_voucher")
            write_off_time = str(values.get("发运日期") or datetime.now().strftime("%Y-%m-%d"))
            voucher, message = voucher_service.write_off(
                voucher_id, str(values["关联仓储批次"]), write_off_time)
            if voucher is None:
                return entry, [message]
            entry["凭证核销结果"] = message
        return entry, []

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action in ("登记发运", "提交确认"):
            purchase_id = entry.get("关联订单")
            if purchase_id:
                po = store.find_by_field("purchase", "登记编号", purchase_id)
                if po and po.get("status") != "已确认":
                    return f"采购订单 {purchase_id} 未确认，无法{action}"
        return None
