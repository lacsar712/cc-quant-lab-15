# -*- coding: utf-8 -*-
"""失败测甲（红一）：作废回测批后，权益点不得被加回/上涨。

骨签 quant-15-作废旁路互证。
作废只谈真值：废批的权益点须沉归档轨，现行（活）轨曲线只读作废后真值集，
禁止把权益点悄悄加回去，禁止做成软删除标记。
"""
import asyncio

import pytest

pytestmark = pytest.mark.asyncio


async def _login(client):
    resp = await client.post("/api/login", json={"username": "admin", "password": "123456"})
    assert resp.status_code == 200


def _load_incident(conn):
    """用夹具造事故：作废批 + 加点多。返回 (batch_id, 事故数据)。"""
    from services import 作废 as void_svc

    return void_svc.load_void_incident_fixture(conn, "void_reincident.json")


async def test_void_drains_live_equity_and_rejects_reinjection(client, monkeypatch):
    await _login(client)
    from app.db import get_db
    from services import 回测 as bt_svc
    from services import 作废 as void_svc

    # 夹具造事故：一批带 6 个真值权益点的回测批
    with get_db() as conn:
        bid, incident = _load_incident(conn)
        base_n = len(incident["base_points"])
        surplus = incident["surplus_points"]
        surplus_fp = incident["surplus_fingerprint"]

        # 先作废该批
        ticket = void_svc.void_batch(conn, bid, reason="quant-15-作废旁路互测甲", ticket="A-void")
        assert ticket["状态"] == "作废"

        # 断言 1：作废后活轨权益点必须清空（沉归档），现行曲线不得再含该批任何点
        live_points = bt_svc.batch_equity_curve(conn, bid)
        assert live_points == [], f"作废后活轨仍残留 {len(live_points)} 个权益点，曲线虚胖"

        # 断言 2：归档轨须保存作废前真值，点数与原批一致，终值不被加点抬高
        archived = void_svc.archived_equity_curve(conn, bid)
        assert len(archived) == base_n, "虚点沉归档须保留作废前全部真值点"
        assert archived[-1]["净值"] == incident["expect"]["true_void_final_equity"]

        # 断言 3：在已作废批上加点必须被显式拒绝（不得 silent 回灌）
        res = void_svc.add_equity_points(
            conn, bid, surplus, fingerprint=surplus_fp, ticket="A-add-after-void"
        )
        assert res.get("ok") is False, "向已作废批加点必须拒绝，禁止权益回灌"
        assert res.get("rejected") is True

        # 断言 4：拒绝后活轨仍为空，归档点终值仍是作废真值（没有上涨）
        assert bt_svc.batch_equity_curve(conn, bid) == []
        again = void_svc.archived_equity_curve(conn, bid)
        assert again[-1]["净值"] == incident["expect"]["true_void_final_equity"], "权益点被悄悄加回，作废真值被覆盖"

    # 断言 5：HTTP 侧同真——作废详情与曲线接口都读作废后真值，活曲线不上涨
    eq = await client.get(f"/api/backtest/batches/{bid}/equity")
    eq_json = await eq.get_json()
    assert eq_json.get("points") == [], "现行曲线接口对作废批必须返回空活轨"

    detail = await client.get(f"/api/backtest/void/{bid}")
    detail_json = await detail.get_json()
    assert detail_json["batch"]["状态"] == "作废"
    assert detail_json["true_void"]["final_equity"] == incident["expect"]["true_void_final_equity"]
    assert detail_json["live_points"] == 0
