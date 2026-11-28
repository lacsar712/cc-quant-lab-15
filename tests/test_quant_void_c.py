# -*- coding: utf-8 -*-
"""失败测丙（红三）：作废与加点并发互盖，须有废锁串行化，禁止权益回灌。

骨签 quant-15-作废旁路互证。
硬推理：作废与加点并发会权益回灌、互证误读作废集。
收口：作废批状态、权益点曲线、校验互证同真作废集；写口同票、同锁（同票跨表双写）。
本测用两个独立连接的线程并发顶同一批的“作废”与“加点”，反复压测：
无论谁先谁后，最终都必须是——活轨零权益点、作废唯一、加点被拒、归档真值不变。
"""
import threading

import pytest

from app.config import Config


def _fresh_conn(tmp_path):
    from app.db import connect

    db_path = str(tmp_path / "concurrency.db")
    from app.db import init_db
    from app.seed import seed_database

    init_db(db_path)
    seed_database(db_path)
    conn = connect(db_path)
    conn.execute(f"PRAGMA busy_timeout = {int(Config.BUSY_TIMEOUT_MS)}")
    return conn, db_path


def test_concurrent_void_and_add_never_reinjects(tmp_path):
    from services import 回测 as bt_svc
    from services import 校验 as val_svc
    from services import 作废 as void_svc

    conn, db_path = _fresh_conn(tmp_path)
    bid, incident = void_svc.load_void_incident_fixture(conn, "void_reincident.json")
    surplus = incident["surplus_points"]
    fp = incident["surplus_fingerprint"]
    base_final = incident["expect"]["true_void_final_equity"]
    base_n = len(incident["base_points"])
    conn.close()

    outcomes = {"void": [], "add": []}

    def do_void():
        c = connect_with_timeout(db_path)
        try:
            r = void_svc.void_batch(c, bid, reason="quant-15-并发废", ticket="C-void")
            outcomes["void"].append(r)
        except Exception as exc:  # 锁竞争应被重试吸收，冒泡即缺陷
            outcomes["void"].append({"ok": False, "error": repr(exc)})
        finally:
            c.close()

    def do_add():
        c = connect_with_timeout(db_path)
        try:
            r = void_svc.add_equity_points(c, bid, surplus, fingerprint=fp, ticket="C-add")
            outcomes["add"].append(r)
        except Exception as exc:
            outcomes["add"].append({"ok": False, "error": repr(exc)})
        finally:
            c.close()

    def connect_with_timeout(path):
        from app.db import connect

        c = connect(path)
        c.execute(f"PRAGMA busy_timeout = {int(Config.BUSY_TIMEOUT_MS)}")
        return c

    # 多轮压测，覆盖“先废后加”与“先加后废”两种调度
    for _ in range(7):
        barrier = threading.Barrier(2)

        def v():
            barrier.wait()
            do_void()

        def a():
            barrier.wait()
            do_add()

        t1 = threading.Thread(target=v)
        t2 = threading.Thread(target=a)
        t1.start()
        t2.start()
        t1.join()
        t2.join()

    # 最终态核对（独立连接读真作废集）
    check = connect_with_timeout(db_path)
    try:
        # 1) 批唯一处于作废，无互盖导致的状态翻转
        row = check.execute("SELECT 状态 FROM 回测批次 WHERE id=?", (bid,)).fetchone()
        assert row["状态"] == "作废", f"并发后批状态被互盖为 {row['状态']}"

        # 2) 活轨零权益点：并发加点从未回灌成功
        live = bt_svc.batch_equity_curve(check, bid)
        assert live == [], f"并发回灌：活轨出现 {len(live)} 个权益点"

        # 3) 归档真值不变：点数与终值都是作废前真值，没有加点多
        archived = void_svc.archived_equity_curve(check, bid)
        assert len(archived) == base_n
        assert archived[-1]["净值"] == base_final

        # 4) 互证读真作废集，最终一致（绿），无加点影
        report = val_svc.cross_verify_void(check, bid)
        assert report["voided"] is True
        assert report["consistent"] is True
        assert report["all_green"] is True
        assert report["shadow_live_points"] == 0
        assert report["points_inflated"] is False
    finally:
        check.close()

    # 5) 每一轮加点要么在废前成功（随后作废须把它一并沉归档并保持真值口径），
    #    要么在废后被显式拒绝；绝不允许出现“作废后仍有活点”。
    #    由上面活轨恒空已强约束，这里再确认没有任何异常冒泡（锁被正确吸收）。
    for r in outcomes["void"]:
        assert r.get("状态") == "作废" or r.get("ok") is True or r.get("status") == "作废"
    for r in outcomes["add"]:
        assert "error" not in r or r.get("rejected") is True, "锁竞争冒泡成异常即缺陷"
