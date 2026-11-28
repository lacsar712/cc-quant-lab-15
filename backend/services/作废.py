"""回测批作废旁路：双轨沉档 + 废锁 + 加点指纹。

骨签 quant-15-作废旁路互证。
铁律：作废不得回灌权益点。
  - 活轨 权益点：只承载非作废批；指纹为 NULL 的点是回测真值，带指纹的点是旁路加点。
  - 作废：真值点沉「权益点归档」、加点影沉「虚点隔离」、活轨清零、批次置「作废」、登「作废账册」。
  - 加点：作废批一律拒、同指纹一律拒（拒回刷），绝不 silent。
  - 写口用 BEGIN IMMEDIATE 拿废锁串行化，作废与加点并发也不会互盖回灌。
两轨字段各自独立，禁止互借；这是真值沉档，不是软删除标记。
"""
from __future__ import annotations

import json
import random
from contextlib import contextmanager
from datetime import datetime

from app.config import Config
from app.db import rows_to_list


def _ticket() -> str:
    return "VOID" + datetime.now().strftime("%Y%m%d%H%M%S") + str(random.randint(1000, 9999))


@contextmanager
def _write_tx(conn):
    """废锁：先冲掉挂起的延迟事务，再以 BEGIN IMMEDIATE 独占写，串行化作废/加点。"""
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def load_void_incident_fixture(conn, name: str = "void_reincident.json"):
    """用夹具造事故：建一批带真值权益点（指纹 NULL）的完成批，返回 (batch_id, 事故数据)。"""
    path = Config.fixtures_dir() / name
    if not path.is_file():
        raise FileNotFoundError(f"事故夹具不存在: {name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    b = data["batch"]
    base = data["base_points"]
    conn.execute(
        """INSERT INTO 回测批次 (批次号, 策略_id, 品种_id, 起始资金, 结束资金, 状态)
           VALUES (?,?,?,?,?, '完成')""",
        (b["批次号"], b["策略_id"], b["品种_id"], b["起始资金"], base[-1]["净值"]),
    )
    bid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    for p in base:
        conn.execute(
            """INSERT INTO 权益点 (回测批次_id, 序号, 时间, 净值, 持仓市值)
               VALUES (?,?,?,?,?)""",
            (bid, p["序号"], p["时间"], p["净值"], p["持仓市值"]),
        )
    conn.commit()
    return bid, data


def _void_view(conn, batch_id: int) -> dict:
    batch = conn.execute("SELECT * FROM 回测批次 WHERE id=?", (batch_id,)).fetchone()
    ledger = conn.execute(
        "SELECT * FROM 作废账册 WHERE 回测批次_id=?", (batch_id,)
    ).fetchone()
    view = {k: batch[k] for k in batch.keys()}
    if ledger:
        view["作废票号"] = ledger["作废票号"]
        view["真值点数"] = ledger["真值点数"]
        view["隔离虚点数"] = ledger["隔离虚点数"]
    return view


def void_batch(conn, batch_id: int, reason: str = "", ticket: str | None = None) -> dict:
    """作废一批：真值沉归档、虚点沉隔离、活轨清零。同票跨表双写，废锁串行。"""
    ticket = ticket or _ticket()
    with _write_tx(conn):
        batch = conn.execute(
            "SELECT * FROM 回测批次 WHERE id=?", (batch_id,)
        ).fetchone()
        if not batch:
            raise ValueError(f"回测批不存在: {batch_id}")

        # 幂等：已作废则直接回读真作废账册，不重复沉档、不翻转状态。
        existing = conn.execute(
            "SELECT id FROM 作废账册 WHERE 回测批次_id=?", (batch_id,)
        ).fetchone()
        if existing:
            return _void_view(conn, batch_id)

        live = conn.execute(
            "SELECT * FROM 权益点 WHERE 回测批次_id=? ORDER BY 序号", (batch_id,)
        ).fetchall()
        truth = [r for r in live if r["指纹"] is None]
        shadow = [r for r in live if r["指纹"] is not None]

        # 真值沉归档轨
        for r in truth:
            conn.execute(
                """INSERT INTO 权益点归档
                   (回测批次_id, 序号, 时间, 净值, 持仓市值, 作废票号)
                   VALUES (?,?,?,?,?,?)""",
                (batch_id, r["序号"], r["时间"], r["净值"], r["持仓市值"], ticket),
            )
        # 加点影沉隔离轨，绝不进真值归档
        for r in shadow:
            conn.execute(
                """INSERT INTO 虚点隔离
                   (回测批次_id, 序号, 时间, 净值, 持仓市值, 指纹, 票号, 隔离票号)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (batch_id, r["序号"], r["时间"], r["净值"], r["持仓市值"],
                 r["指纹"], r["票号"], ticket),
            )

        # 活轨清零：现行曲线此后只读作废后真值集（对该批即空活轨）
        conn.execute("DELETE FROM 权益点 WHERE 回测批次_id=?", (batch_id,))

        true_final = truth[-1]["净值"] if truth else batch["结束资金"]
        conn.execute(
            "UPDATE 回测批次 SET 状态='作废' WHERE id=?", (batch_id,)
        )
        conn.execute(
            """INSERT INTO 作废账册
               (回测批次_id, 批次号, 作废票号, 作废原因, 真值点数, 隔离虚点数, 作废真值终值)
               VALUES (?,?,?,?,?,?,?)""",
            (batch_id, batch["批次号"], ticket, reason,
             len(truth), len(shadow), true_final),
        )
    return _void_view(conn, batch_id)


def archived_equity_curve(conn, batch_id: int) -> list[dict]:
    """读归档轨作废前真值曲线（现行活轨不含作废批）。"""
    cur = conn.execute(
        """SELECT 序号, 时间, 净值, 持仓市值 FROM 权益点归档
           WHERE 回测批次_id=? ORDER BY 序号""",
        (batch_id,),
    )
    return rows_to_list(cur)


def quarantined_points(conn, batch_id: int) -> list[dict]:
    """读隔离轨加点影（虚点），仅作核对，不参与任何活曲线。"""
    cur = conn.execute(
        """SELECT 序号, 时间, 净值, 持仓市值, 指纹 FROM 虚点隔离
           WHERE 回测批次_id=? ORDER BY 序号""",
        (batch_id,),
    )
    return rows_to_list(cur)


def add_equity_points(conn, batch_id: int, points: list[dict],
                      fingerprint: str, ticket: str | None = None) -> dict:
    """加点写口：作废批拒、指纹重复拒（拒回刷），禁止 silent 回灌。"""
    ticket = ticket or _ticket()
    with _write_tx(conn):
        batch = conn.execute(
            "SELECT 状态 FROM 回测批次 WHERE id=?", (batch_id,)
        ).fetchone()
        if not batch:
            return {"ok": False, "rejected": True, "reason": "回测批不存在"}
        if batch["状态"] == "作废":
            return {"ok": False, "rejected": True, "reason": "批已作废，禁止加点回灌权益"}

        dup = conn.execute(
            "SELECT 1 FROM 权益写指纹 WHERE 回测批次_id=? AND 指纹=?",
            (batch_id, fingerprint),
        ).fetchone()
        if dup:
            return {"ok": False, "rejected": True, "reason": "同指纹加点拒回刷"}

        max_seq = conn.execute(
            "SELECT COALESCE(MAX(序号),0) m FROM 权益点 WHERE 回测批次_id=?",
            (batch_id,),
        ).fetchone()["m"]
        for i, p in enumerate(points):
            seq = p.get("序号", max_seq + i + 1)
            conn.execute(
                """INSERT INTO 权益点
                   (回测批次_id, 序号, 时间, 净值, 持仓市值, 指纹, 票号)
                   VALUES (?,?,?,?,?,?,?)""",
                (batch_id, seq, p["时间"], p["净值"],
                 p.get("持仓市值", 0), fingerprint, ticket),
            )
        conn.execute(
            """INSERT INTO 权益写指纹 (回测批次_id, 指纹, 票号, 落点)
               VALUES (?,?,?,?)""",
            (batch_id, fingerprint, ticket, len(points)),
        )
    return {"ok": True, "rejected": False, "added": len(points), "fingerprint": fingerprint}


def inject_shadow_points(conn, batch_id: int, points: list[dict],
                         fingerprint: str, ticket: str = "SHADOW-BYPASS") -> int:
    """测试/事故复现专用：绕过写口防护，直接把加点影灌回活轨，模拟作废旁路泄漏。"""
    max_seq = conn.execute(
        "SELECT COALESCE(MAX(序号),0) m FROM 权益点 WHERE 回测批次_id=?",
        (batch_id,),
    ).fetchone()["m"]
    n = 0
    for i, p in enumerate(points):
        seq = p.get("序号", max_seq + i + 1)
        conn.execute(
            """INSERT INTO 权益点
               (回测批次_id, 序号, 时间, 净值, 持仓市值, 指纹, 票号)
               VALUES (?,?,?,?,?,?,?)""",
            (batch_id, seq, p["时间"], p["净值"],
             p.get("持仓市值", 0), fingerprint, ticket),
        )
        n += 1
    conn.commit()
    return n
