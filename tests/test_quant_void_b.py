# -*- coding: utf-8 -*-
"""失败测乙（红二）：校验互证须读真作废集合，不得把加点影误标作废而齐绿。

骨签 quant-15-作废旁路互证。
互证改读真作废集合：作废批的状态、权益曲线、校验互证三处须同真作废集。
若现行（活）轨里仍挂着该作废批的加点影，互证必须标红，禁止假绿；
互证区须写出作废真值，且“不加点多”——归档点数等于作废前真值点数。
"""
import pytest

pytestmark = pytest.mark.asyncio


async def _login(client):
    resp = await client.post("/api/login", json={"username": "admin", "password": "123456"})
    assert resp.status_code == 200


async def test_cross_verify_reads_true_void_set_and_flags_shadow(client):
    await _login(client)
    from app.db import get_db
    from services import 回测 as bt_svc
    from services import 校验 as val_svc
    from services import 作废 as void_svc

    with get_db() as conn:
        bid, incident = void_svc.load_void_incident_fixture(conn, "void_reincident.json")
        base_n = len(incident["base_points"])
        surplus = incident["surplus_points"]
        fp = incident["surplus_fingerprint"]

        # 模拟事故旁路：作废流程若有缺陷，会把加点影“悄悄加回”活轨。
        # 这里直接往活轨权益点表灌入多余点（绕过写口防护），制造加点影。
        void_svc.void_batch(conn, bid, reason="quant-15-互证乙", ticket="B-void")
        leaked = void_svc.inject_shadow_points(conn, bid, surplus, fingerprint=fp)
        assert leaked == len(surplus)

        # 互证读真作废集合：该批确在真作废集里
        true_void = val_svc.true_voided_batch_ids(conn)
        assert bid in true_void

        report = val_svc.cross_verify_void(conn, bid)
        assert report is not None
        assert report["batch_id"] == bid
        assert report["voided"] is True

        # 真作废集里的批，活轨却仍有权益点 → 必须判为不一致（红），不得齐绿
        assert report["consistent"] is False, "加点影挂在真作废批上，互证须标红，禁止假绿"
        assert report["all_green"] is False
        assert report["shadow_live_points"] == len(surplus), "互证须数出活轨里的加点影"

        # 互证须写出作废真值，且不加点多：归档真值点数 == 作废前点数，终值不被抬高
        assert report["archived_points"] == base_n
        assert report["true_void_final_equity"] == incident["expect"]["true_void_final_equity"]
        assert report["points_inflated"] is True, "活轨点数多于作废真值，须识别为加点多"

    # HTTP 互证卡片同真：返回红，不返回假绿
    card = await client.get(f"/api/backtest/void/{bid}/cross-verify")
    card_json = await card.get_json()
    assert card_json["voided"] is True
    assert card_json["all_green"] is False
    assert card_json["consistent"] is False
    assert card_json["shadow_live_points"] == len(incident["surplus_points"])


async def test_clean_void_is_green(client):
    """对照组：干净作废（无加点影）时互证才允许齐绿，证明不是无脑标红。"""
    await _login(client)
    from app.db import get_db
    from services import 校验 as val_svc
    from services import 作废 as void_svc

    with get_db() as conn:
        bid, incident = void_svc.load_void_incident_fixture(conn, "void_reincident.json")
        void_svc.void_batch(conn, bid, reason="quant-15-互证乙对照", ticket="B-void-clean")
        report = val_svc.cross_verify_void(conn, bid)
        assert report["voided"] is True
        assert report["consistent"] is True
        assert report["all_green"] is True
        assert report["shadow_live_points"] == 0
        assert report["archived_points"] == len(incident["base_points"])
