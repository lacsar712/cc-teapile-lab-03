# -*- coding: utf-8 -*-
"""失败测甲（test_tp_f03_m1）：正式渥堆中仍改写目标含水 → 字段变脏。

闸口归属：backend/services/pile_svc.py 的「目标含水工艺档改档写口」。

过关条款（只核这四条 + 账册留痕）：
  1. PILE-景迈03 确认 status=正式渥堆、target_moisture=17.5；
  2. 夹具「进行中偷改含水」经 pile_svc 改档写口必须被拒（MoistConfigLocked），
     拒因含「正式渥堆 / 目标含水」；
  3. 拒后目标含水仍为 17.5（字段不脏）、状态仍为正式渥堆；
  4. 同批 pile_batch 工艺档仍只有一份（不得并出两份）；
  5. 正式渥堆锁指纹已压入 pile_flow_ledger 渥堆切流账册，拒回刷留 REFUSED 痕；
  6. 拒因停在渥堆详情：pile_gate.snapshot(...).moistcfg 带 reason/last_refuse_reason。

另设正控：试堆 PILE-班章06 仍允许改档（本闸只堵正式渥堆进行中，不做一刀切）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import pile_gate, pile_svc  # noqa: E402


@pytest.fixture()
def lab_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "teapile-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "teapile.sqlite3")
    seed_data()
    return data_dir


def _jingmai():
    rows = pile_svc.list_items()
    jm = next((r for r in rows if r["pile_no"] == "PILE-景迈03"), None)
    assert jm is not None, "夹具须有种苗 PILE-景迈03"
    return jm


def test_m1_formal_pile_sneak_moisture_change_is_refused_and_field_stays_clean(lab_db):
    jm = _jingmai()
    # —— 夹具点亮：PILE-景迈03 已进入正式渥堆，目标含水工艺档原值 17.5 ——
    assert jm["status"] == "正式渥堆"
    assert float(jm["target_moisture"]) == 17.5

    # —— 工艺员（dispatcher）在正式渥堆中偷改目标含水 17.5 → 16.2 ——
    with pytest.raises(pile_svc.MoistConfigLocked) as exc:
        pile_svc.update_target_moisture(jm["id"], 16.2, actor="dispatcher", note="夹具进行中偷改含水")

    reason = str(exc.value)
    assert "正式渥堆" in reason, f"拒因须点明正式渥堆，实际：{reason}"
    assert "目标含水" in reason, f"拒因须点明目标含水工艺档，实际：{reason}"
    assert getattr(exc.value, "code", "") == "MOISTCFG_LOCKED"
    assert getattr(exc.value, "pile_no", "") == "PILE-景迈03"
    assert exc.value.fingerprint, "拒回刷须带回锁指纹"

    # —— 过关核 1：目标含水不被改写、字段不变脏 ——
    after = pile_svc.get_item(jm["id"])
    assert after["target_moisture"] == 17.5, f"目标含水被改写为 {after['target_moisture']}（字段变脏）"
    # —— 过关核 2：状态仍正式渥堆 ——
    assert after["status"] == "正式渥堆"

    # —— 过关核 3：同批工艺档不得并出两份 ——
    with db.connect() as conn:
        cfg_count = conn.execute(
            "SELECT COUNT(*) AS c FROM pile_batch WHERE pile_no=?", ("PILE-景迈03",)
        ).fetchone()["c"]
        dirty_count = conn.execute(
            "SELECT COUNT(*) AS c FROM pile_batch WHERE pile_no=? AND ABS(target_moisture-17.5)>1e-9",
            ("PILE-景迈03",),
        ).fetchone()["c"]
        lock_rows = conn.execute(
            "SELECT * FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK' ORDER BY id",
            ("PILE-景迈03",),
        ).fetchall()
        refused_rows = conn.execute(
            "SELECT * FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_WRITE_REFUSED' ORDER BY id",
            ("PILE-景迈03",),
        ).fetchall()
    assert cfg_count == 1, f"同批工艺档并出 {cfg_count} 份"
    assert dirty_count == 0
    assert len(lock_rows) >= 1, "正式渥堆锁指纹须压进渥堆切流账册"
    assert all(r["config_fingerprint"] for r in lock_rows), "锁指纹不得为空"
    assert any(abs(float(r["attempted_value"]) - 16.2) < 1e-9 for r in refused_rows), "拒回刷须记录尝试值"
    assert all("正式渥堆" in (r["reason"] or "") for r in refused_rows)

    # —— 过关核 4：拒因停在渥堆详情（联读快照的工艺档引用） ——
    snap = pile_gate.snapshot("PILE-景迈03")
    mc = snap.get("moistcfg") or {}
    assert mc.get("exists") is not False
    assert mc.get("can_change") is False
    assert mc.get("light") == "red"
    assert mc.get("phase") == "in_progress"
    assert "正式渥堆" in (mc.get("reason") or "")
    assert mc.get("fingerprint")
    assert mc.get("last_refuse_reason"), "最近拒因须停在渥堆详情供页面读取"
    assert "正式渥堆" in mc["last_refuse_reason"]
    # 详情对工艺档字段：快照里的 pile 字段仍是 17.5
    assert float(snap["pile"]["target_moisture"]) == 17.5
    assert snap["pile"]["status"] == "正式渥堆"


def test_m1_positive_control_trial_pile_still_allows_moistcfg_change(lab_db):
    """本闸只堵正式渥堆进行中：试堆档改目标含水仍须成功且原位更新、不生两份。"""
    bz = next(r for r in pile_svc.list_items() if r["pile_no"] == "PILE-班章06")
    assert bz["status"] == "试堆"
    before_count = 0
    with db.connect() as conn:
        before_count = conn.execute(
            "SELECT COUNT(*) AS c FROM pile_batch WHERE pile_no=?", ("PILE-班章06",)
        ).fetchone()["c"]
    item = pile_svc.update_target_moisture(bz["id"], 18.2, actor="dispatcher")
    assert float(item["target_moisture"]) == 18.2
    assert item["status"] == "试堆"
    with db.connect() as conn:
        after_count = conn.execute(
            "SELECT COUNT(*) AS c FROM pile_batch WHERE pile_no=?", ("PILE-班章06",)
        ).fetchone()["c"]
        changed = conn.execute(
            "SELECT COUNT(*) AS c FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_CHANGED'",
            ("PILE-班章06",),
        ).fetchone()["c"]
    assert after_count == before_count == 1, "可改档也只能原位更新，不得新增工艺档副本"
    assert changed >= 1


def test_m1_invalid_band_still_rejected_for_trial_pile(lab_db):
    bz = next(r for r in pile_svc.list_items() if r["pile_no"] == "PILE-班章06")
    with pytest.raises(ValueError):
        pile_svc.update_target_moisture(bz["id"], 99.0, actor="dispatcher")
    assert pile_svc.get_item(bz["id"])["target_moisture"] == 18.5
