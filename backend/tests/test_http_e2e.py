"""HTTP 端到端冒烟：通过真实 uvicorn 服务验证封存流转全部接口。"""
import json
import urllib.request

BASE = "http://127.0.0.1:8014/api"
ok = 0
fail = 0


def call(method: str, path: str, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read().decode())


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✓ {name}")
    else:
        fail += 1
        print(f"  ✗ {name} {detail}")


print("1) 健康检查")
check("24 个模块", call("GET", "/health")["modules"] == 24)

print("2) 封存登记：货架/时段核对 + 在架快照")
r = call("POST", "/storage_seal", {"values": {
    "关联温度异常": "TA-001", "关联仓储批次": "WARE-003", "封存货架": "A-02",
    "封存开始时间": "2026-11-27 20:00", "封存结束时间": "2026-11-28 06:00", "封存原因": "x"}})
check("货架不符拦截", not r["ok"])
seal = call("POST", "/storage_seal", {"values": {
    "关联温度异常": "TA-001", "关联仓储批次": "WARE-003", "封存货架": "A-03",
    "封存开始时间": "2026-11-27 20:00", "封存结束时间": "2026-11-28 06:00",
    "封存原因": "化霜故障超温"}})["entry"]
check("封存成功且快照三箱",
      seal["status"] == "封存中" and seal["封存箱号"] == "BOX-A03-01、BOX-A03-02、BOX-A03-03")
check("正常货 BOX-A02-01 未封存", "BOX-A02-01" not in seal["封存箱号"])

print("3) 复测：错架样本拦截，全覆盖确认")
call("POST", "/retest", {"values": {
    "关联封存登记": "SEAL-001", "复测项目": "二氧化硫", "采样货架": "A-02",
    "采样时间": "2026-11-28 08:30", "复测箱号": "BOX-A03-01", "复测结果": "合格"}})
call("POST", "/retest/1/actions", {"action": "提交确认"})
r = call("POST", "/retest/1/actions", {"action": "确认复测"})
check("错架样本不能确认", not r["ok"] and "错架样本" in r["message"])
call("POST", "/retest", {"values": {
    "关联封存登记": "SEAL-001", "复测项目": "全项", "采样货架": "A-03",
    "采样时间": "2026-11-29 14:00",
    "复测箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03", "复测结果": "合格"}})
call("POST", "/retest/2/actions", {"action": "提交确认"})
check("全覆盖复测确认", call("POST", "/retest/2/actions", {"action": "确认复测"})["ok"])

print("4) 解封凭证")
r = call("POST", "/unlock_voucher", {"values": {
    "关联封存登记": "SEAL-001", "关联复测": "RT-001", "关联仓储批次": "WARE-003",
    "解封箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03", "签发说明": "x"}})
check("错架复测不能签发凭证", not r["ok"])
voucher = call("POST", "/unlock_voucher", {"values": {
    "关联封存登记": "SEAL-001", "关联复测": "RT-002", "关联仓储批次": "WARE-003",
    "解封箱号": "BOX-A03-01、BOX-A03-02、BOX-A03-03", "签发说明": "合格"}})["entry"]
check("凭证签发待使用", voucher["status"] == "待使用")
check("封存联动已解封", call("GET", "/storage_seal/1")["status"] == "已解封")

print("5) 交接与等待查询")
r = call("POST", "/loading_request/1/handover",
         {"handed_boxes": ["BOX-A03-01"], "handover_time": "2026-11-30 09:30"})
check("解封后登记交接", r["ok"])
waiting = call("GET", "/loading_request/2/waiting")
check("旧交接追查实交箱", waiting["实交箱号"] == ["BOX-A02-02"] and waiting["是否离库"] is True)

print("6) 出库发运与凭证核销")
for module, entry_id, act in [
    ("seed_source", 3, "登记种源"), ("plot", 3, "登记地块"), ("harvest", 3, "登记采收"),
    ("processing", 3, "登记加工"), ("quality_test", 3, "提交检测"),
    ("warehouse", 3, "登记入库"), ("purchase", 3, "下达订单"),
]:
    call("POST", f"/{module}/{entry_id}/actions", {"action": act})
r = call("POST", "/shipment", {"values": {
    "发运批次": "SHIP-010", "承运单位": "鸿运", "发运日期": "2026-11-30", "收货地址": "长沙",
    "关联订单": "PURC-003", "关联仓储批次": "WARE-003",
    "出库箱号": "BOX-A03-02、BOX-A03-03", "温控解封凭证": "UV-001"}})
check("发运登记并核销凭证", r["ok"] and "核销" in r["entry"].get("凭证核销结果", ""))
v = call("GET", "/unlock_voucher/1")
check("凭证已核销且记录实际批次", v["status"] == "已核销" and v["核销批次"] == "WARE-003")
r = call("POST", "/shipment", {"values": {
    "发运批次": "SHIP-011", "承运单位": "鸿运", "发运日期": "2026-11-30", "收货地址": "长沙",
    "关联订单": "PURC-003", "关联仓储批次": "WARE-003", "温控解封凭证": "UV-001"}})
check("已核销凭证不能重复使用", not r["ok"])

print("7) 归档联动")
r = call("POST", "/storage_seal/1/actions", {"action": "归档封存"})
check("封存归档", r["ok"] and r["entry"]["status"] == "已归档")
check("温度异常联动归档", call("GET", "/temperature_anomaly/1")["status"] == "已归档")

print(f"\nHTTP E2E 结果：通过 {ok}，失败 {fail}")
raise SystemExit(1 if fail else 0)
