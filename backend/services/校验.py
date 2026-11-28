"""入参校验与 API 守卫辅助。"""
from __future__ import annotations


def true_voided_batch_ids(conn) -> set[int]:
    """真作废集：以回测批次状态='作废'且账册在册为准，旁路加点影无权改写它。"""
    rows = conn.execute(
        """SELECT b.id FROM 回测批次 b
           JOIN 作废账册 z ON z.回测批次_id = b.id
           WHERE b.状态='作废'"""
    ).fetchall()
    return {r["id"] for r in rows}


def cross_verify_void(conn, batch_id: int) -> dict | None:
    """作废三方互证：批状态、权益点活轨、归档真值须同真作废集。

    真作废批的活轨里若仍挂权益点（加点影），即判不一致并标红，禁止假绿；
    互证区同时写出作废真值与“不加点多”的归档口径。
    """
    batch = conn.execute("SELECT * FROM 回测批次 WHERE id=?", (batch_id,)).fetchone()
    if batch is None:
        return None
    ledger = conn.execute(
        "SELECT * FROM 作废账册 WHERE 回测批次_id=?", (batch_id,)
    ).fetchone()
    voided = batch["状态"] == "作废" and ledger is not None

    live_count = conn.execute(
        "SELECT COUNT(*) c FROM 权益点 WHERE 回测批次_id=?", (batch_id,)
    ).fetchone()["c"]
    archived_count = conn.execute(
        "SELECT COUNT(*) c FROM 权益点归档 WHERE 回测批次_id=?", (batch_id,)
    ).fetchone()["c"]
    quarantined = conn.execute(
        "SELECT COUNT(*) c FROM 虚点隔离 WHERE 回测批次_id=?", (batch_id,)
    ).fetchone()["c"]

    points_inflated = voided and live_count > 0
    consistent = (not voided) or (live_count == 0)

    true_final = ledger["作废真值终值"] if ledger else None
    true_points = ledger["真值点数"] if ledger else None

    return {
        "batch_id": batch_id,
        "批次号": batch["批次号"],
        "voided": voided,
        "consistent": consistent,
        "all_green": consistent,
        "shadow_live_points": live_count,
        "archived_points": archived_count,
        "quarantined_shadow_points": quarantined,
        "true_void_points": true_points,
        "true_void_final_equity": true_final,
        "points_inflated": points_inflated,
    }


def require_fields(body: dict, fields: list[str]) -> tuple[bool, str]:
    for f in fields:
        if f not in body or body[f] in (None, ""):
            return False, f"缺少字段 {f}"
    return True, ""


def positive_int(value, name: str = "值") -> tuple[bool, str, int]:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return False, f"{name}须为整数", 0
    if n <= 0:
        return False, f"{name}须大于零", 0
    return True, "", n


def finite_float(value, name: str = "值") -> tuple[bool, str, float]:
    try:
        x = float(value)
    except (TypeError, ValueError):
        return False, f"{name}须为数字", 0.0
    if x != x:
        return False, f"{name}无效", 0.0
    return True, "", x


def sanitize_direction(raw: str) -> str:
    if raw in ("多", "买", "long", "BUY"):
        return "多"
    if raw in ("空", "卖", "short", "SELL"):
        return "空"
    return "多"


def sanitize_offset(raw: str) -> str:
    if raw in ("开", "open", "OPEN"):
        return "开"
    if raw in ("平", "close", "CLOSE"):
        return "平"
    return "开"