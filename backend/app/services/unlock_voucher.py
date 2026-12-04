"""温控解封凭证领域服务：凭覆盖全部封存箱的已确认复测签发。

凭证是恢复装车的唯一凭据：出库发运登记时用实际批次核销凭证；复测仍在确认
时车辆可以查询正在等待哪份复测。错架样本不能作为签发依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.sealing import parse_box_list, sealed_boxes
from app.store import store


class UnlockVoucherService(BaseModuleService):
    MODULE = "unlock_voucher"
    ENTITY = "温控解封凭证"
    OPERATION_TERM = "登记凭证"
    LIST_FIELDS = [
        "登记编号", "关联封存登记", "关联复测", "关联仓储批次", "解封箱号",
        "核销批次", "核销时间", "签发说明", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联封存登记", "关联复测", "关联仓储批次", "解封箱号", "签发说明"]
    CODE_PREFIX = "UV"
    STATUS_ORDER = ["草稿", "待使用", "已核销", "已作废"]
    ACTION_RULES = {
        "签发凭证": "待使用",
        "核销凭证": "已核销",
        "作废凭证": "已作废",
    }
    NEGATIVE_ACTIONS = ["作废凭证"]
    ACTION_HOLD = None
    CASCADE_CHECK = False

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            entry, errors = self._create_entry(values)
        if entry is None:
            return None, errors

        # 凭证签发在主事务提交后联动：箱恢复在架、封存与异常进入已解封。
        box_ids = set(parse_box_list(entry.get("解封箱号")))
        for box in store.rows("box_ledger"):
            if str(box.get("箱号")) in box_ids and box.get("箱状态") == "封存":
                store.update_row("box_ledger", box["id"], {"箱状态": "在架"})
        seal = store.find_by_field(
            "storage_seal", "登记编号", str(entry.get("关联封存登记") or ""))
        if seal is not None:
            store.update_row("storage_seal", seal["id"],
                             {"status": "已解封", "pending": False})
            anomaly = store.find_by_field(
                "temperature_anomaly", "登记编号", str(seal.get("关联温度异常") or ""))
            if anomaly is not None:
                store.update_row("temperature_anomaly", anomaly["id"],
                                 {"status": "已解封", "pending": True})
        return entry, []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        ref_errors = store.validate_cross_ref(self.MODULE, values)
        if ref_errors:
            return None, [f"跨模块引用校验失败: {'; '.join(ref_errors)}"]

        seal = store.find_by_field(
            "storage_seal", "登记编号", str(values["关联封存登记"]).strip())
        if seal is None:
            return None, [f"封存登记 {values['关联封存登记']} 不存在"]
        if seal.get("status") not in ("封存中", "复验中"):
            return None, [
                f"封存登记 {seal['登记编号']} 状态为 {seal.get('status')}，不能签发解封凭证"]
        if seal.get("关联仓储批次") != str(values["关联仓储批次"]).strip():
            return None, [
                f"凭证批次 {values['关联仓储批次']} 与封存批次 {seal.get('关联仓储批次')} 不一致"]

        retest = store.find_by_field(
            "retest", "登记编号", str(values["关联复测"]).strip())
        if retest is None:
            return None, [f"复测记录 {values['关联复测']} 不存在"]
        if retest.get("关联封存登记") != seal.get("登记编号"):
            return None, [
                f"复测 {retest['登记编号']} 不属于封存登记 {seal['登记编号']}，不能作为解封依据"]
        if retest.get("status") != "已确认":
            return None, [
                f"复测 {retest['登记编号']} 状态为 {retest.get('status')}，"
                "正在等待复测确认，暂不能签发凭证"]
        mispositioned = parse_box_list(retest.get("错架箱号"))
        if mispositioned:
            effective = [
                box_no for box_no in parse_box_list(retest.get("复测箱号"))
                if box_no not in mispositioned
            ]
            if not effective:
                return None, [
                    f"复测 {retest['登记编号']} 全部是错架样本，只能留作记录，不能开装车"]

        voucher_boxes = parse_box_list(values.get("解封箱号"))
        sealed = sealed_boxes(seal)
        unknown = [box_no for box_no in voucher_boxes if box_no not in sealed]
        if unknown:
            return None, [f"箱 {'、'.join(unknown)} 不在封存范围内，不能凭此解封"]
        uncovered = [box_no for box_no in sealed if box_no not in voucher_boxes]
        if uncovered:
            return None, [
                f"凭证未覆盖实际封存有风险的箱 {'、'.join(uncovered)}，不能恢复装车"]

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = self._next_code(rows)
        entry["解封箱号"] = "、".join(voucher_boxes)
        entry["核销批次"] = ""
        entry["核销时间"] = ""
        entry["status"] = "待使用"
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        # 箱位、封存与温度异常的联动由 create_entry 在主事务提交后独立写入。
        return entry, []

    def write_off(self, voucher_id: str, batch_id: str, write_off_time: str) -> tuple[dict[str, Any] | None, str]:
        """出库发运登记时按实际批次核销凭证，返回 (凭证, 错误信息)。"""
        code = str(voucher_id).strip()
        with store.edit(self.MODULE):
            voucher = store.find_by_field(self.MODULE, "登记编号", code)
            if voucher is None:
                return None, f"温控解封凭证 {voucher_id} 不存在"
            if voucher.get("status") == "已核销":
                return None, f"温控解封凭证 {voucher_id} 已被批次 {voucher.get('核销批次')} 核销，不能重复使用"
            if voucher.get("status") == "已作废":
                return None, f"温控解封凭证 {voucher_id} 已作废，不能用于出库"
            if voucher.get("关联仓储批次") != str(batch_id).strip():
                return None, (
                    f"凭证 {voucher_id} 的批次 {voucher.get('关联仓储批次')} "
                    f"与实际出库批次 {batch_id} 不一致，不能核销")
            voucher["status"] = "已核销"
            voucher["pending"] = False
            voucher["核销批次"] = batch_id
            voucher["核销时间"] = write_off_time
            return voucher, f"凭证 {voucher_id} 已按批次 {batch_id} 核销"

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action == "核销凭证":
            return "凭证由出库发运登记按实际批次自动核销，请在出库发运中填写凭证编号"
        if action == "作废凭证" and entry.get("status") == "已核销":
            return f"凭证已被批次 {entry.get('核销批次')} 核销，不能作废"
        return None

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "核销凭证":
            return None, "凭证由出库发运登记按实际批次自动核销，请在出库发运中填写凭证编号"
        return super()._run_action(entry_id, action)
