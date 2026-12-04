"""温控异常封存流转的端到端场景测试（服务层驱动，使用独立临时数据库）。

覆盖业务规则：
1. 登记封存同时核对货架与异常时段；
2. 封存快照只含异常时段实际在架的箱，异常后移入的正常货不封存；
3. 采于货架位置修正之前的复测为错架样本，只能留记录、不能解封；
4. 复测必须覆盖全部实际封存箱才能确认并签发凭证；
5. 车队未离库装车请求与生效封存会拦截出库，凭证按实际批次核销；
6. 复测确认期间可查本车在等哪份检测和封存原因；
7. 旧交接可追查实际交过的箱。

运行：.venv/bin/python -I tests/test_sealing_flow.py
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须在导入 app 之前指定独立数据库文件，避免触碰运行库。
_TMP_DB = os.path.join(tempfile.mkdtemp(prefix="wb-seal-test-"), "workbench.sqlite3")
os.environ["WORKBENCH_DB"] = _TMP_DB

from app.services import SERVICES  # noqa: E402
from app.services.sealing import parse_box_list  # noqa: E402
from app.store import store  # noqa: E402

passed = 0
failed = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global passed, failed
    if condition:
        passed += 1
        print(f"  ✓ {name}")
    else:
        failed += 1
        print(f"  ✗ {name} {detail}")


def find(module: str, code: str) -> dict:
    row = store.find_by_field(module, "登记编号", code)
    assert row is not None, f"{module} 中缺少种子/登记记录 {code}"
    return row


def create(module: str, values: dict):
    return SERVICES[module].create_entry(values)


def action(module: str, code: str, act: str):
    entry_id = find(module, code)["id"]
    return SERVICES[module].run_action(entry_id, act)


# 出库发运有上游级联校验，先把当归链路的种子记录置为已确认，
# 让测试聚焦在封存/凭证规则而不是既有链路的待确认状态。
for module_name, codes in {
    "seed_source": ["SS-003"],
    "plot": ["PLOT-003"],
    "harvest": ["HARV-003"],
    "processing": ["PROC-003"],
    "quality_test": ["QUAL-003"],
    "warehouse": ["WARE-003"],
    "purchase": ["PURC-003"],
}.items():
    for row in store.rows(module_name):
        if row.get("登记编号") in codes:
            store.update_row(module_name, row["id"],
                             {"status": "已确认", "pending": False, "abnormal": False})


print("== 场景前置：A-03 货架温控异常 TA-001，车队 LR-001 按原位置 A-02 请求装车未离库 ==")
ta = find("temperature_anomaly", "TA-001")
check("温度异常初始为待处理", ta["status"] == "待处理")
lr1 = find("loading_request", "LR-001")
check("LR-001 待确认且未实交", lr1["status"] == "待确认" and not lr1.get("实交箱号"))

print("\n== 1. 封存必须同时核对货架与异常时段 ==")
seal_service = SERVICES["storage_seal"]
base_seal = {
    "关联温度异常": "TA-001",
    "关联仓储批次": "WARE-003",
    "封存货架": "A-03",
    "封存开始时间": "2026-11-27 20:00",
    "封存结束时间": "2026-11-28 06:00",
    "封存原因": "冷藏机组化霜故障导致夜间超温，暂停装车等待复测",
}
_, errors = create("storage_seal", {**base_seal, "封存货架": "A-02"})
check("货架不一致拒绝封存", any("货架" in e for e in errors), str(errors))
_, errors = create("storage_seal", {**base_seal, "封存开始时间": "2026-11-28 02:00"})
check("封存时段不覆盖异常时段拒绝封存", any("异常时段" in e for e in errors), str(errors))

print("\n== 2. 封存快照：只封存异常时段实际在架的箱 ==")
seal, errors = create("storage_seal", base_seal)
check("封存登记成功", seal is not None and not errors, str(errors))
sealed = parse_box_list(seal["封存箱号"])
check("封存三箱 BOX-A03-01/02/03", sealed == ["BOX-A03-01", "BOX-A03-02", "BOX-A03-03"], str(sealed))
check("异常后移入的 BOX-A03-04 不封存", "BOX-A03-04" not in sealed)
check("后移入的正常货 BOX-A02-01 不随它封存", "BOX-A02-01" not in sealed)
check("已离库的 BOX-A02-02 不封存", "BOX-A02-02" not in sealed)
check("封存登记进入封存中", seal["status"] == "封存中")
check("温度异常联动为封存中", find("temperature_anomaly", "TA-001")["status"] == "封存中")
for code in sealed:
    check(f"{code} 箱状态转为封存", find("box_ledger", code)["箱状态"] == "封存")
check("正常货 BOX-A02-01 仍在架", find("box_ledger", "BOX-A02-01")["箱状态"] == "在架")
_, errors = create("storage_seal", base_seal)
check("同一批箱不能重复封存", any("没有实际在架的箱" in e for e in errors), str(errors))

print("\n== 3. 错架样本复测（采于货架位置修正之前）只能留记录 ==")
# 封存登记编号由系统生成，复测按实际编号登记。
seal_code = seal["登记编号"]
rt_wrong, errors = create("retest", {
    "登记编号": "RT-001",
    "关联封存登记": seal_code,
    "复测项目": "二氧化硫+含量测定",
    "采样货架": "A-02",
    "采样时间": "2026-11-28 08:30",
    "复测箱号": "BOX-A03-01",
    "复测结果": "合格",
    "备注说明": "样本在位置修正前于原货架A-02抽取",
})
check("错架复测登记成功并标记", rt_wrong is not None and rt_wrong["是否错架样本"] == "是", str(errors))
check("错架箱号记录为 BOX-A03-01", rt_wrong["错架箱号"] == "BOX-A03-01")
action("retest", "RT-001", "提交确认")
_, message = action("retest", "RT-001", "确认复测")
check("错架样本不能确认解封", message and "错架样本" in message, message or "")
check("错架复测仍停留待确认（留作记录）", find("retest", "RT-001")["status"] == "待确认")
check("封存不因错架样本改变", find("storage_seal", seal_code)["status"] == "封存中")

print("\n== 4. 复测未覆盖全部封存箱也不能解封 ==")
rt_partial, errors = create("retest", {
    "登记编号": "RT-002",
    "关联封存登记": seal_code,
    "复测项目": "二氧化硫+含量测定",
    "采样货架": "A-03",
    "采样时间": "2026-11-29 09:00",
    "复测箱号": "BOX-A03-01、BOX-A03-02",
    "复测结果": "合格",
})
check("部分覆盖复测登记成功", rt_partial is not None, str(errors))
check("修正后采样不算错架", rt_partial["是否错架样本"] == "否")
action("retest", "RT-002", "提交确认")
_, message = action("retest", "RT-002", "确认复测")
check("覆盖不全拒绝确认", message and "未覆盖实际封存箱" in message and "BOX-A03-03" in message, message or "")

print("\n== 5. 复测确认期间可查本车在等哪份检测和封存原因 ==")
waiting = SERVICES["loading_request"].waiting_detail(lr1["id"])
check("等待查询返回封存原因", any(item["封存原因"] for item in waiting["等待项"]))
wait_item = waiting["等待项"][0]
check("等待项包含待确认复测 RT-001",
      any(r["复测编号"] == "RT-001" and r["状态"] == "待确认" for r in wait_item["等待复测"]))
check("未实交受影响箱列出", "BOX-A03-01" in waiting["未实交且受影响箱"], str(waiting["未实交且受影响箱"]))

print("\n== 6. 覆盖全部封存箱的复测确认后进入复验中 ==")
rt_full, errors = create("retest", {
    "登记编号": "RT-003",
    "关联封存登记": seal_code,
    "复测项目": "全项复测（含量、二氧化硫、微生物）",
    "采样货架": "A-03",
    "采样时间": "2026-11-29 14:00",
    "复测箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03",
    "复测结果": "合格（各项指标符合《中国药典》2025版）",
})
check("全覆盖复测登记成功", rt_full is not None, str(errors))
action("retest", "RT-003", "提交确认")
_, message = action("retest", "RT-003", "确认复测")
check("全覆盖复测确认成功", message and "已确认复测" in message, message or "")
check("封存进入复验中", find("storage_seal", seal_code)["status"] == "复验中")
check("温度异常联动为复验中", find("temperature_anomaly", "TA-001")["status"] == "复验中")

print("\n== 7. 凭证只能依据已确认且覆盖封存箱的复测签发 ==")
voucher_service = SERVICES["unlock_voucher"]
blocked_voucher, voucher_errors = create("unlock_voucher", {
    "登记编号": "UV-BAD",
    "关联封存登记": seal_code,
    "关联复测": "RT-001",
    "关联仓储批次": "WARE-003",
    "解封箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03",
    "签发说明": "尝试用错架样本开凭证",
})
check("错架复测不能签发凭证", blocked_voucher is None and any(
    "错架样本" in e or "复测" in e for e in voucher_errors), str(voucher_errors))
voucher, errors = create("unlock_voucher", {
    "登记编号": "UV-001",
    "关联封存登记": seal_code,
    "关联复测": "RT-003",
    "关联仓储批次": "WARE-003",
    "解封箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03",
    "签发说明": "全项复测合格，同意解封恢复装车",
})
check("解封凭证签发成功", voucher is not None and voucher["status"] == "待使用", str(errors))
check("封存联动为已解封", find("storage_seal", seal_code)["status"] == "已解封")
check("温度异常联动为已解封", find("temperature_anomaly", "TA-001")["status"] == "已解封")
for code in sealed:
    check(f"{code} 恢复在架可装车", find("box_ledger", code)["箱状态"] == "在架")

print("\n== 8. 出库发运拦截与凭证按实际批次核销 ==")
ship_service = SERVICES["shipment"]
# 8a. 封存期间曾尝试另开出库到车边：LR-001 未实交且箱受影响，出库被拦。
blocked, errors = ship_service.create_entry({
    "发运批次": "SHIP-BLOCK-1",
    "承运单位": "鸿运冷链物流",
    "发运日期": "2026-11-29",
    "收货地址": "湖南省长沙市岳麓区桐梓坡路186号",
    "关联订单": "PURC-003",
    "关联仓储批次": "WARE-003",
    "出库箱号": "BOX-A03-01",
})
check("未实交装车请求拦截另开出库", blocked is None and any("装车请求" in e for e in errors), str(errors))

# 8b. 先完成 LR-001 的实际交接（凭证已解封，允许交接）。
handed, message = SERVICES["loading_request"].register_handover(
    lr1["id"], ["BOX-A03-01"], "2026-11-30 09:30")
check("解封后可登记实际交接", handed is not None and handed["实交箱号"] == "BOX-A03-01", message)
check("LR-001 变为已确认", find("loading_request", "LR-001")["status"] == "已确认")
check("实交箱 BOX-A03-01 标记离库", find("box_ledger", "BOX-A03-01")["箱状态"] == "已离库")

# 8c. 凭证批次与实际出库批次不一致时拒绝核销（直接校验核销规则，避免提前消耗凭证）。
voucher_row = find("unlock_voucher", "UV-001")
wrong, write_msg = voucher_service.write_off("UV-001", "WARE-002", "2026-11-30")
check("凭证按实际批次核销：批次不符拒绝", wrong is None and "不一致" in write_msg, write_msg)
check("核销失败不改变凭证状态", voucher_row["status"] == "待使用")

# 8d. 正常登记发运，凭证按实际批次核销。
ship, errors = ship_service.create_entry({
    "发运批次": "SHIP-010",
    "承运单位": "鸿运冷链物流",
    "发运日期": "2026-11-30",
    "收货地址": "湖南省长沙市岳麓区桐梓坡路186号",
    "关联订单": "PURC-003",
    "关联仓储批次": "WARE-003",
    "出库箱号": "BOX-A03-02、BOX-A03-03",
    "温控解封凭证": "UV-001",
})
check("发运登记成功并核销凭证", ship is not None and "核销" in ship.get("凭证核销结果", ""), str(errors))
voucher_after = find("unlock_voucher", "UV-001")
check("凭证状态为已核销", voucher_after["status"] == "已核销", str(voucher_after.get("status")))
check("凭证记录核销批次 WARE-003", voucher_after["核销批次"] == "WARE-003")
_, write_msg = voucher_service.write_off("UV-001", "WARE-003", "2026-11-30")
check("凭证不能重复核销", "重复使用" in write_msg, write_msg)

print("\n== 9. 封存归档与旧交接追查 ==")
_, message = action("storage_seal", seal_code, "归档封存")
check("已解封封存可归档", message and "已归档封存" in message, message or "")
check("温度异常随最后封存归档", find("temperature_anomaly", "TA-001")["status"] == "已归档")

lr2 = find("loading_request", "LR-002")
old_handover = SERVICES["loading_request"].waiting_detail(lr2["id"])
check("旧交接可追查实际交过的箱", old_handover["实交箱号"] == ["BOX-A02-02"], str(old_handover["实交箱号"]))
check("旧交接车辆已离库", old_handover["是否离库"] is True)

print(f"\n结果：通过 {passed} 项，失败 {failed} 项")
sys.exit(1 if failed else 0)
