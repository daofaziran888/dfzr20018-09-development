"""温控封存流转的共享领域规则。

封存登记、复测、解封凭证、装车请求与出库发运都依赖同一套判定：
- 封存快照：按“货架 + 异常时段”取当时实际在架的箱；
- 错架样本：采样发生在货架位置修正之前，或采样货架是已修正的原货架；
- 出库阻塞：未实交的装车请求优先拦截，其次是生效封存中的箱。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# 封存仍对货物有约束力的状态：复验中仍在等待复测结论，箱不能装车。
ACTIVE_SEAL_STATUSES = ("封存中", "复验中")


def parse_box_list(value: Any) -> list[str]:
    """箱号字段允许用顿号、逗号或分号分隔，统一拆成去重后的列表。"""
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if not value:
        return []
    text = str(value)
    for separator in ("、", "，", ",", "；", ";", " "):
        text = text.replace(separator, "|")
    seen: list[str] = []
    for item in text.split("|"):
        item = item.strip()
        if item and item not in seen:
            seen.append(item)
    return seen


def sealed_boxes(seal: dict[str, Any]) -> list[str]:
    return parse_box_list(seal.get("封存箱号"))


def active_seals() -> list[dict[str, Any]]:
    return [
        seal for seal in store.rows("storage_seal")
        if seal.get("status") in ACTIVE_SEAL_STATUSES
    ]


def active_seals_for_batch(batch_id: str) -> list[dict[str, Any]]:
    return [seal for seal in active_seals() if seal.get("关联仓储批次") == batch_id]


def is_mispositioned_sample(box: dict[str, Any], sample_shelf: str, sample_time: str) -> bool:
    """判断一箱的复测样本是否为“错架样本”。

    两种情形都算错架：
    1. 采样时间早于该箱货架位置修正时间（样本采于修正之前）；
    2. 采样货架写的是已被修正掉的原货架，而箱当前已不在该货架。
    """
    correction = str(box.get("位置修正时间") or "").strip()
    original = str(box.get("原货架") or "").strip()
    if correction and sample_time and str(sample_time) < correction:
        return True
    if original and sample_shelf == original and box.get("当前货架") != original:
        return True
    return False


def snapshot_seal_boxes(shelf: str, start: str, end: str, batch_id: str) -> list[dict[str, Any]]:
    """按货架与异常时段快照“当时实际在架”的箱。

    - 必须当前仍在架、当前货架就是封存货架、属于封存批次；
    - 上架时间晚于异常结束时间的箱属于事后移入（含异常后补位的正常货），不封存；
    - 已被其他生效封存覆盖的箱不重复封存。
    """
    occupied: set[str] = set()
    for seal in active_seals():
        occupied.update(sealed_boxes(seal))

    result: list[dict[str, Any]] = []
    for box in store.rows("box_ledger"):
        if box.get("箱状态") != "在架":
            continue
        if box.get("当前货架") != shelf:
            continue
        if batch_id and box.get("关联仓储批次") != batch_id:
            continue
        put_at = str(box.get("上架时间") or "").strip()
        if not put_at or put_at > end:
            continue
        box_no = str(box.get("箱号") or "")
        if box_no in occupied:
            continue
        result.append(box)
    return result


def find_blocking_loading_request(box_no: str, exclude_id: int | None = None) -> dict[str, Any] | None:
    """未离库（待确认且未登记实交箱）且指向该箱的装车请求。

    登记某份请求自己的交接时通过 exclude_id 排除自身，避免请求把自己拦住。
    """
    for request in store.rows("loading_request"):
        if exclude_id is not None and request.get("id") == exclude_id:
            continue
        if request.get("status") != "待确认":
            continue
        if request.get("实交箱号"):
            continue
        if box_no in parse_box_list(request.get("请求箱号")):
            return request
    return None


def box_outbound_block_reason(box_no: str, exclude_request_id: int | None = None) -> str | None:
    """单箱出库/装车拦截原因：装车请求优先，封存其次。"""
    request = find_blocking_loading_request(box_no, exclude_id=exclude_request_id)
    if request is not None:
        return (
            f"箱 {box_no} 已有装车请求 {request.get('登记编号')}（车辆 {request.get('车队车辆')} 尚未离库），"
            "未实交且受影响的箱不能另开一份出库到车边"
        )
    for seal in active_seals():
        if box_no in sealed_boxes(seal):
            return (
                f"箱 {box_no} 处于封存登记 {seal.get('登记编号')}（{seal.get('status')}），"
                "须凭覆盖该箱的温控解封凭证才能恢复装车"
            )
    return None


def batch_outbound_block_reason(
    batch_id: str, box_nos: list[str] | None = None, exclude_request_id: int | None = None,
) -> str | None:
    """批次级出库拦截：指定箱号时只核对这些箱，否则核对该批次全部在架箱。"""
    target = set(box_nos or [])
    for box in store.rows("box_ledger"):
        if box.get("关联仓储批次") != batch_id:
            continue
        box_no = str(box.get("箱号") or "")
        if target and box_no not in target:
            continue
        reason = box_outbound_block_reason(box_no, exclude_request_id=exclude_request_id)
        if reason:
            return reason
    return None


def retests_for_seal(seal_id: str) -> list[dict[str, Any]]:
    return [
        row for row in store.rows("retest")
        if row.get("关联封存登记") == seal_id
    ]
