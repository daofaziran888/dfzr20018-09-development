"""封存登记领域服务：温度异常后把有风险的货登记封存。

登记封存时同时核对“货架 + 异常时段”，按货架箱位台账快照当时实际在架的箱；
异常结束后才移入货架的正常货不会进入封存范围。封存登记提交后联动温度异常
记录进入“封存中”，封存解除后可归档。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.sealing import sealed_boxes, snapshot_seal_boxes
from app.store import store


class StorageSealService(BaseModuleService):
    MODULE = "storage_seal"
    ENTITY = "封存登记"
    OPERATION_TERM = "登记封存"
    LIST_FIELDS = [
        "登记编号", "关联温度异常", "关联仓储批次", "封存货架", "封存开始时间",
        "封存结束时间", "封存箱号", "封存原因", "备注说明",
    ]
    REQUIRED_FIELDS = [
        "关联温度异常", "关联仓储批次", "封存货架", "封存开始时间", "封存结束时间", "封存原因",
    ]
    CODE_PREFIX = "SEAL"
    STATUS_ORDER = ["草稿", "封存中", "复验中", "已解封", "已归档"]
    ACTION_RULES = {"登记封存": "封存中", "归档封存": "已归档"}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None
    CASCADE_CHECK = False

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            entry, errors = self._create_entry(values)
        if entry is None:
            return None, errors

        # 主事务只持久化封存模块；箱位与温度异常的联动各自独立提交，避免跨模块写入丢失。
        box_ids = sealed_boxes(entry)
        for box in store.rows("box_ledger"):
            if str(box.get("箱号")) in box_ids and box.get("箱状态") != "封存":
                store.update_row("box_ledger", box["id"], {"箱状态": "封存"})
        anomaly = store.find_by_field(
            "temperature_anomaly", "登记编号", str(entry.get("关联温度异常") or ""))
        if anomaly is not None and anomaly.get("status") == "待处理":
            store.update_row("temperature_anomaly", anomaly["id"],
                             {"status": "封存中", "pending": True})
        return entry, []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 必填与跨模块引用（关联温度异常/关联仓储批次）先过通用校验。
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        ref_errors = store.validate_cross_ref(self.MODULE, values)
        if ref_errors:
            return None, [f"跨模块引用校验失败: {'; '.join(ref_errors)}"]

        anomaly = store.find_by_field(
            "temperature_anomaly", "登记编号", str(values["关联温度异常"]).strip())
        if anomaly is None:
            return None, [f"温度异常记录 {values['关联温度异常']} 不存在"]
        if anomaly.get("status") not in ("待处理", "封存中", "复验中"):
            return None, [
                f"温度异常记录 {anomaly['登记编号']} 状态为 {anomaly.get('status')}，不能再登记封存"]

        shelf = str(values["封存货架"]).strip()
        start = str(values["封存开始时间"]).strip()
        end = str(values["封存结束时间"]).strip()
        batch_id = str(values["关联仓储批次"]).strip()

        # 封存必须同时核对货架与异常时段，防止登记到未发生异常的货架/时段。
        if anomaly.get("货架编号") != shelf:
            return None, [
                f"封存货架 {shelf} 与温度异常货架 {anomaly.get('货架编号')} 不一致，"
                "封存须同时核对货架与异常时段"]
        if start > str(anomaly.get("异常开始时间")) or end < str(anomaly.get("异常结束时间")):
            return None, [
                f"封存时段 {start}~{end} 未覆盖异常时段 "
                f"{anomaly.get('异常开始时间')}~{anomaly.get('异常结束时间')}"]
        if start > end:
            return None, ["封存开始时间不能晚于封存结束时间"]
        if anomaly.get("关联仓储批次") != batch_id:
            return None, [
                f"封存批次 {batch_id} 与异常记录批次 {anomaly.get('关联仓储批次')} 不一致"]

        # 快照：只封存异常时段实际在架的箱，事后移入的正常货不随它封存。
        boxes = snapshot_seal_boxes(shelf, start, end, batch_id)
        if not boxes:
            return None, [
                f"货架 {shelf} 在异常时段 {start}~{end} 没有实际在架的箱，无法登记封存"]

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        if not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = self._next_code(rows)
        entry["封存箱号"] = "、".join(str(box["箱号"]) for box in boxes)
        entry["status"] = "封存中"
        entry["pending"] = True
        entry["abnormal"] = True
        rows.append(entry)
        # 箱位与温度异常的跨模块联动由 create_entry 在主事务提交后独立写入。
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry, message = self._run_action(entry_id, action)
        if entry is None:
            return None, message
        if action == "归档封存":
            anomaly = store.find_by_field(
                "temperature_anomaly", "登记编号", str(entry.get("关联温度异常") or ""))
            # 同一异常没有其他未结束封存时，异常记录一并归档。
            if anomaly is not None and not any(
                seal.get("status") not in ("已解封", "已归档")
                and seal.get("登记编号") != entry.get("登记编号")
                for seal in store.rows(self.MODULE)
            ):
                store.update_row("temperature_anomaly", anomaly["id"],
                                 {"status": "已归档", "pending": False})
        return entry, message

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action == "归档封存":
            status = entry.get("status")
            if status != "已解封":
                return f"封存登记当前为{status}，须凭温控解封凭证解封后才能归档"
        return None
