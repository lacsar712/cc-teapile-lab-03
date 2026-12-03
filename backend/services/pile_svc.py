# -*- coding: utf-8 -*-
"""渥堆发酵仓 · 渥堆批（茶叶主链，非窑火/冷链/色牢度同骨）。"""
from __future__ import annotations

import secrets
from typing import Any

from db import audit, connect, now_iso
from services.policy import (
    MOISTCFG_LOCKED_CODE,
    assert_moisture_target,
    can_change_target_moisture,
    moistcfg_fingerprint,
)


class MoistConfigError(ValueError):
    """目标含水工艺档改档闸口异常基类。"""


class MoistConfigLocked(MoistConfigError):
    """正式渥堆进行中目标含水工艺档已锁定，改档被拒回刷。"""

    def __init__(
        self,
        reason: str,
        *,
        pile_no: str | None = None,
        code: str = MOISTCFG_LOCKED_CODE,
        fingerprint: str | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        self.pile_no = pile_no
        self.code = code
        self.fingerprint = fingerprint


def _ledger_no() -> str:
    return "PFL-" + secrets.token_hex(8)


def _insert_flow_ledger(conn, *, pile_no: str, event_kind: str, actor: str,
                        reason: str | None = None, from_status: str | None = None,
                        to_status: str | None = None, target_moisture: float | None = None,
                        prev_moisture: float | None = None, attempted_value: float | None = None,
                        config_fingerprint: str | None = None,
                        presented_fingerprint: str | None = None, note: str = "") -> dict[str, Any]:
    """向渥堆切流账册（pile_flow_ledger）追加一条不可变事件。"""
    no = _ledger_no()
    cur = conn.execute(
        """INSERT INTO pile_flow_ledger(
             ledger_no, pile_no, event_kind, from_status, to_status,
             target_moisture, prev_moisture, attempted_value,
             config_fingerprint, presented_fingerprint, reason, actor, note, created_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            no, pile_no, event_kind, from_status, to_status,
            target_moisture, prev_moisture, attempted_value,
            config_fingerprint, presented_fingerprint, reason, actor or "system", note, now_iso(),
        ),
    )
    row = conn.execute("SELECT * FROM pile_flow_ledger WHERE id=?", (int(cur.lastrowid),)).fetchone()
    return dict(row) if row else {"ledger_no": no}


def press_config_lock(conn, pile: dict[str, Any], actor: str = "system", *,
                      reason: str | None = None) -> dict[str, Any]:
    """把正式渥堆目标含水工艺档的锁指纹压入渥堆切流账册（同批已有锁则幂等回读）。"""
    pile_no = pile["pile_no"]
    existing = conn.execute(
        "SELECT * FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK' ORDER BY id DESC LIMIT 1",
        (pile_no,),
    ).fetchone()
    if existing:
        return dict(existing)
    fp = moistcfg_fingerprint(
        pile_no, float(pile["target_moisture"]), pile.get("status"), pile.get("intake_no")
    )
    return _insert_flow_ledger(
        conn,
        pile_no=pile_no,
        event_kind="MOISTCFG_LOCK",
        from_status=None,
        to_status=pile.get("status"),
        target_moisture=float(pile["target_moisture"]),
        config_fingerprint=fp,
        reason=reason or "进入正式渥堆：目标含水工艺档锁指纹压入渥堆切流账册，改档拒回刷",
        actor=actor,
        note="正式渥堆锁档",
    )


def backfill_formal_locks(actor: str = "system") -> int:
    """启动/播种补压：为所有已是「正式渥堆」却缺锁账的批次压入锁指纹。"""
    pressed = 0
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM pile_batch WHERE status=? ORDER BY id", ("正式渥堆",)
        ).fetchall()
        for r in rows:
            pile = dict(r)
            exists = conn.execute(
                "SELECT 1 FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK' LIMIT 1",
                (pile["pile_no"],),
            ).fetchone()
            if not exists:
                press_config_lock(
                    conn, pile, actor=actor,
                    reason="补压：PILE 已在正式渥堆，目标含水工艺档锁指纹入账册",
                )
                pressed += 1
        conn.commit()
    return pressed


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM pile_batch ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM pile_batch WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def update_target_moisture(
    item_id: int | str | None = None,
    target_moisture: float | str | None = None,
    actor: str = "system",
    *,
    pile_no: str | None = None,
    fingerprint: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """目标含水工艺档唯一改档写口。

    闸口形态（tp-f03 落定方案）：
      - 检查与落库在同一 ``BEGIN IMMEDIATE`` 事务内，双会话并发抢改被 SQLite 写锁串行化；
      - policy 判定「正式渥堆」一律拒回刷：pile_batch.target_moisture 绝不改写，
        仅向 pile_flow_ledger 追加 MOISTCFG_WRITE_REFUSED 账（尝试值/锁指纹/拒因）；
      - 可改档（试堆）走原位条件 UPDATE（``WHERE id=? AND status=?``），不 INSERT 新档，
        同批工艺档永远只有一份；
      - 本口不写任何熟茶旁路/影子轨，不做双写两轨。
    """
    if target_moisture is None or target_moisture == "":
        raise ValueError("目标含水不能为空")
    try:
        value = float(target_moisture)
    except (TypeError, ValueError):
        raise ValueError("目标含水须为数值")
    assert_moisture_target(value)

    locked_exc: MoistConfigLocked | None = None
    updated_id: int | None = None
    old: dict[str, Any] | None = None

    with connect() as conn:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("BEGIN IMMEDIATE")
        if item_id is not None and str(item_id) != "":
            old_row = conn.execute("SELECT * FROM pile_batch WHERE id=?", (int(item_id),)).fetchone()
        elif pile_no:
            old_row = conn.execute(
                "SELECT * FROM pile_batch WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)
            ).fetchone()
        else:
            conn.rollback()
            raise ValueError("改档须指定渥堆批 id 或 pile_no")
        if old_row is None:
            conn.rollback()
            raise ValueError("渥堆批记录不存在")
        old = dict(old_row)

        ok, reason = can_change_target_moisture(old.get("status"))
        fp_now = moistcfg_fingerprint(
            old["pile_no"], float(old["target_moisture"]), old.get("status"), old.get("intake_no")
        )

        if not ok:
            # 正式渥堆（或已归档态）：拒回刷。只追加拒账，配置字段一字不改。
            _insert_flow_ledger(
                conn,
                pile_no=old["pile_no"],
                event_kind="MOISTCFG_WRITE_REFUSED",
                from_status=old.get("status"),
                to_status=old.get("status"),
                target_moisture=float(old["target_moisture"]),
                attempted_value=value,
                config_fingerprint=fp_now,
                presented_fingerprint=str(fingerprint) if fingerprint else None,
                reason=reason,
                actor=actor,
                note=note or "进行中偷改目标含水工艺档，闸口拒回刷",
            )
            conn.commit()
            locked_exc = MoistConfigLocked(
                reason, pile_no=old["pile_no"], fingerprint=fp_now
            )
        else:
            # 可改档：原位条件更新；状态在事务内若已变则 rowcount=0，拒回刷。
            new_fp = moistcfg_fingerprint(
                old["pile_no"], value, old.get("status"), old.get("intake_no")
            )
            cur = conn.execute(
                "UPDATE pile_batch SET target_moisture=?, updated_at=? WHERE id=? AND status=?",
                (value, now_iso(), old["id"], old["status"]),
            )
            if cur.rowcount != 1:
                conn.rollback()
                locked_exc = MoistConfigLocked(
                    "工艺档状态在改档瞬间已变化，改档被拒回刷",
                    pile_no=old["pile_no"],
                    fingerprint=fp_now,
                )
            else:
                _insert_flow_ledger(
                    conn,
                    pile_no=old["pile_no"],
                    event_kind="MOISTCFG_CHANGED",
                    from_status=old.get("status"),
                    to_status=old.get("status"),
                    target_moisture=value,
                    prev_moisture=float(old["target_moisture"]),
                    config_fingerprint=new_fp,
                    presented_fingerprint=str(fingerprint) if fingerprint else None,
                    reason=f"试堆工艺档目标含水 {old['target_moisture']}→{value}",
                    actor=actor,
                    note=note,
                )
                conn.commit()
                updated_id = int(old["id"])

    if locked_exc is not None:
        assert old is not None
        audit("pile_batch", old["id"], "moistcfg_refused", locked_exc.reason, actor)
        raise locked_exc

    audit(
        "pile_batch",
        updated_id,
        "moistcfg_update",
        f"目标含水 {old['target_moisture']}→{value}；{reason}",
        actor,
    )
    item = get_item(updated_id)
    if not item:
        raise ValueError("改档后读取失败")
    return item


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '试堆')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("pile_no") in (None, ""):
        raise ValueError("pile_no不能为空")
    if data.get("intake_no") in (None, ""):
        raise ValueError("intake_no不能为空")
    if data.get("target_moisture") in (None, ""):
        raise ValueError("target_moisture不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["target_moisture"] = float(data["target_moisture"])

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['pile_no', 'intake_no', 'target_moisture', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['pile_no', 'intake_no', 'target_moisture', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO pile_batch (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("pile_batch", item_id, "create", "渥堆批写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import FORMAL_PILE_STATUS, transition_note, validate_status
    validate_status("pile_batch", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE pile_batch SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        new_row = conn.execute("SELECT * FROM pile_batch WHERE id=?", (item_id,)).fetchone()
        new_pile = dict(new_row) if new_row else old
        _insert_flow_ledger(
            conn,
            pile_no=old["pile_no"],
            event_kind="STATUS_FLOW",
            from_status=str(old.get("status")),
            to_status=status,
            target_moisture=float(new_pile.get("target_moisture") or old.get("target_moisture") or 0.0),
            actor=actor,
            reason=transition_note("pile_batch", str(old.get("status")), status),
            note="渥堆切流",
        )
        if status == FORMAL_PILE_STATUS:
            # 切入正式渥堆：锁指纹当场压进渥堆切流账册（幂等）。
            press_config_lock(
                conn, new_pile, actor=actor,
                reason="状态切流进入正式渥堆：目标含水工艺档锁指纹压入切流账册，此后改档拒回刷",
            )
        conn.commit()
    audit("pile_batch", item_id, "status", transition_note("pile_batch", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "渥堆批", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "pile_svc.py",
        "title": "渥堆批",
        "table": "pile_batch",
        "summary": summarize(),
        "note": "渥堆批写口只服务本工序；下游可读须走 pile_gate 联读。",
    }


def pile_snapshot(pile_no: str) -> dict[str, Any]:
    with connect() as conn:
        pile = conn.execute("SELECT * FROM pile_batch WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        intake = None
        if pile:
            intake = conn.execute("SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1", (pile["intake_no"],)).fetchone()
        turn = conn.execute("SELECT * FROM turn_log WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        climate = conn.execute("SELECT * FROM climate_patrol WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        moisture = conn.execute("SELECT * FROM moisture_test WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        judge = conn.execute("SELECT * FROM ferment_judge WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        store = conn.execute("SELECT * FROM dry_store WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
        blend = conn.execute("SELECT * FROM blend_seal WHERE pile_no=? ORDER BY id DESC LIMIT 1", (pile_no,)).fetchone()
    return {
        "pile_no": pile_no,
        "intake": dict(intake) if intake else None,
        "pile": dict(pile) if pile else None,
        "turn": dict(turn) if turn else None,
        "climate": dict(climate) if climate else None,
        "moisture": dict(moisture) if moisture else None,
        "judge": dict(judge) if judge else None,
        "store": dict(store) if store else None,
        "blend": dict(blend) if blend else None,
    }


def tea_check_01() -> str:
    """茶仓值班核对 1：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_02() -> str:
    """茶仓值班核对 2：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_03() -> str:
    """茶仓值班核对 3：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_04() -> str:
    """茶仓值班核对 4：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_05() -> str:
    """茶仓值班核对 5：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_06() -> str:
    """茶仓值班核对 6：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_07() -> str:
    """茶仓值班核对 7：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_08() -> str:
    """茶仓值班核对 8：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_09() -> str:
    """茶仓值班核对 9：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_10() -> str:
    """茶仓值班核对 10：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_11() -> str:
    """茶仓值班核对 11：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_12() -> str:
    """茶仓值班核对 12：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_13() -> str:
    """茶仓值班核对 13：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_14() -> str:
    """茶仓值班核对 14：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_15() -> str:
    """茶仓值班核对 15：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def tea_check_16() -> str:
    """茶仓值班核对 16：渥堆批与邻工序对照。"""
    s = summarize()
    return '渥堆批核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def tea_bundle() -> list[str]:
    return [fn() for fn in [tea_check_01, tea_check_02, tea_check_03, tea_check_04, tea_check_05, tea_check_06, tea_check_07, tea_check_08, tea_check_09, tea_check_10, tea_check_11, tea_check_12, tea_check_13, tea_check_14, tea_check_15, tea_check_16]]
