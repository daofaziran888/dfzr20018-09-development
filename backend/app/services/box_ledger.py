"""货架箱位台账领域服务：记录箱的当前货架、位置修正与在架状态。

封存登记以本台账为依据做“货架 + 异常时段”快照；箱的在架状态由封存/交接等
领域动作驱动，本服务只提供登记与离库标记。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class BoxLedgerService(BaseModuleService):
    MODULE = "box_ledger"
    ENTITY = "货架箱位"
    OPERATION_TERM = "登记箱位"
    LIST_FIELDS = [
        "箱号", "关联仓储批次", "当前货架", "箱状态", "上架时间",
        "位置修正时间", "原货架", "备注说明",
    ]
    REQUIRED_FIELDS = ["箱号", "关联仓储批次", "当前货架"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "登记箱位": "已确认",
        "提交确认": "待确认",
        "标记离库": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None
    # 关联的仓储批次可能仍处于待确认，箱位台账不套用“上游必须已确认”的级联。
    CASCADE_CHECK = False

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is not None:
            # 箱位的业务编号就是箱号，复测错架判定按登记编号反查箱位时依赖该约定。
            entry["登记编号"] = entry["箱号"]
            # 新登记箱位默认在架；离库由“标记离库”或车队交接动作驱动。
            entry["箱状态"] = "在架"
        return entry, errors

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "标记离库":
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("箱状态") == "已离库":
                return None, f"箱 {entry.get('箱号')} 已标记离库，不能重复标记"
            entry["箱状态"] = "已离库"
            return entry, f"箱 {entry.get('箱号')} 已标记离库"
        return super()._run_action(entry_id, action)
