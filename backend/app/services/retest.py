"""复测记录领域服务：封存后的复测登记与确认。

同一货架可能先后有两份复测：采于货架位置修正之前的样本属于“错架样本”，
只留作记录、不能用于解封；复测只有覆盖实际封存有风险的全部箱时，才允许
确认并作为温控解封凭证的依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.sealing import (
    ACTIVE_SEAL_STATUSES,
    is_mispositioned_sample,
    parse_box_list,
    sealed_boxes,
)
from app.store import store

class RetestService(BaseModuleService):
    MODULE = "retest"
    ENTITY = "复测记录"
    OPERATION_TERM = "登记复测"
    LIST_FIELDS = [
        "登记编号", "关联封存登记", "复测项目", "采样货架", "采样时间",
        "复测箱号", "复测结果", "错架箱号", "备注说明",
    ]
    REQUIRED_FIELDS = [
        "关联封存登记", "复测项目", "采样货架", "采样时间", "复测箱号", "复测结果",
    ]
    CODE_PREFIX = "RT"
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "确认复测": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None
    CASCADE_CHECK = False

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
        if seal.get("status") not in ACTIVE_SEAL_STATUSES:
            return None, [
                f"封存登记 {seal['登记编号']} 状态为 {seal.get('status')}，不再受理复测"]

        sample_boxes = parse_box_list(values.get("复测箱号"))
        sealed = sealed_boxes(seal)
        unknown = [box_no for box_no in sample_boxes if box_no not in sealed]
        if unknown:
            return None, [
                f"箱 {'、'.join(unknown)} 不属于封存登记 {seal['登记编号']} 的实际封存范围，"
                "复测只能针对实际封存有风险的货"]

        sample_shelf = str(values["采样货架"]).strip()
        sample_time = str(values["采样时间"]).strip()
        mispositioned: list[str] = []
        for box_no in sample_boxes:
            box = store.find_by_field("box_ledger", "登记编号", box_no)
            if box is not None and is_mispositioned_sample(box, sample_shelf, sample_time):
                mispositioned.append(box_no)

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = self._next_code(rows)
        entry["复测箱号"] = "、".join(sample_boxes)
        entry["错架箱号"] = "、".join(mispositioned)
        entry["是否错架样本"] = "是" if mispositioned else "否"
        entry["status"] = "草稿"
        entry["pending"] = True
        entry["abnormal"] = bool(mispositioned)
        rows.append(entry)
        return entry, []

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action != "确认复测":
            return None
        seal = store.find_by_field(
            "storage_seal", "登记编号", str(entry.get("关联封存登记") or ""))
        if seal is None:
            return f"封存登记 {entry.get('关联封存登记')} 不存在，无法确认复测"
        if seal.get("status") not in ACTIVE_SEAL_STATUSES:
            return f"封存登记 {seal['登记编号']} 已{seal.get('status')}，复测仅留作记录"

        result = str(entry.get("复测结果") or "").strip()
        if "不合格" in result:
            return f"复测结果不合格（{result}），封存不能解除，按异常品处置流程处理"

        sampled = parse_box_list(entry.get("复测箱号"))
        mispositioned = parse_box_list(entry.get("错架箱号"))
        effective = [box_no for box_no in sampled if box_no not in mispositioned]
        if mispositioned and not effective:
            return (
                f"复测样本 {'、'.join(mispositioned)} 均采于货架位置修正之前，属于错架样本，"
                "只能留作记录，不能据此解封装车"
            )

        sealed = sealed_boxes(seal)
        missing = [box_no for box_no in sealed if box_no not in effective]
        if missing:
            detail = "（错架样本不计入覆盖）" if mispositioned else ""
            return (
                f"复测未覆盖实际封存箱 {'、'.join(missing)}{detail}，"
                "复测只有覆盖实际封存有风险的货才能解封"
            )
        return None

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            updated, message = self._run_action(entry_id, action)
            if updated is not None:
                # 基类动作会重置异常标记，错架样本的标记需要随记录保留。
                updated["abnormal"] = bool(parse_box_list(updated.get("错架箱号")))
        if updated is None:
            return None, message
        if action == "确认复测":
            # 复测确认在主事务提交后，再联动封存与温度异常进入复验中。
            seal = store.find_by_field(
                "storage_seal", "登记编号", str(updated.get("关联封存登记") or ""))
            if seal is not None and seal.get("status") == "封存中":
                store.update_row("storage_seal", seal["id"], {"status": "复验中"})
            if seal is not None:
                anomaly = store.find_by_field(
                    "temperature_anomaly", "登记编号", str(seal.get("关联温度异常") or ""))
                if anomaly is not None and anomaly.get("status") == "封存中":
                    store.update_row("temperature_anomaly", anomaly["id"], {"status": "复验中"})
        return updated, message
