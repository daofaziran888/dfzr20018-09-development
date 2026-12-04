"""温度异常记录领域服务：温控超温登记后进入封存流转，最终归档。

状态流转由封存登记与复测服务驱动：
待处理 → 封存中 → 复验中 → 已解封 → 已归档
本服务负责异常登记与归档两个动作，中间状态不允许手工跳转。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService

# 温度异常记录的状态顺序，封存/复验/解封服务按此常量写状态。
ANOMALY_STATUSES = ["待处理", "封存中", "复验中", "已解封", "已归档"]


class TemperatureAnomalyService(BaseModuleService):
    MODULE = "temperature_anomaly"
    ENTITY = "温度异常记录"
    OPERATION_TERM = "登记异常"
    LIST_FIELDS = [
        "登记编号", "货架编号", "关联仓储批次", "异常开始时间", "异常结束时间",
        "实测温度", "阈值上限", "异常原因", "备注说明",
    ]
    REQUIRED_FIELDS = ["货架编号", "关联仓储批次", "异常开始时间", "异常结束时间", "异常原因"]
    STATUS_ORDER = ANOMALY_STATUSES
    ACTION_RULES = {"登记异常": "待处理", "归档异常": "已归档"}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None
    CASCADE_CHECK = False
    CODE_PREFIX = "TA"

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is not None:
            # 温度异常本身就是异常事项，纳入概览异常量。
            entry["abnormal"] = True
            entry["pending"] = True
        return entry, errors

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action == "归档异常":
            current = entry.get("status")
            if current == "待处理":
                return "温度异常记录尚未登记封存，不能直接归档"
            if current == "已归档":
                return "温度异常记录已归档，不能重复归档"
        return None
