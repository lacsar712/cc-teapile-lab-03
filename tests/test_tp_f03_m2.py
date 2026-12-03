# -*- coding: utf-8 -*-
"""失败测乙（test_tp_f03_m2）：工艺对账灯把正式渥堆中涂成可改绿（假绿）。

闸口归属（两处分开核）：
  - backend/services/policy.py：工艺策略 can_change_target_moisture / moistcfg_light；
  - backend/services/pile_gate.py：联读对账模型 moistcfg_reconcile / moistcfg_ref，
    把「进行中」与「可改档」两套读引用拆开。

过关条款：
  1. policy 对「正式渥堆」判不可改并给中文拒因；对「试堆」判可改；
  2. pile_gate 对账灯中 PILE-景迈03 必须是红灯/锁定（light != green, can_change=False），
     不得被涂成可改绿；PILE-班章06（试堆）才是绿灯可改；
  3. 读引用集合拆开：in_progress 含景迈03、changeable 不含景迈03，两集合不相交；
  4. 详情引用 moistcfg_ref 对得上工艺档字段 target_moisture=17.5 与锁指纹。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import pile_gate, policy  # noqa: E402


@pytest.fixture()
def lab_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "teapile-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "teapile.sqlite3")
    seed_data()
    return data_dir


def test_m2_policy_strategy_does_not_allow_formal_ferment_moistcfg_edit():
    ok, reason = policy.can_change_target_moisture("正式渥堆")
    assert ok is False, "正式渥堆中不得判为可改目标含水"
    assert reason and "正式渥堆" in reason and "目标含水" in reason
    assert policy.moistcfg_light("正式渥堆") == "red"

    ok_trial, reason_trial = policy.can_change_target_moisture("试堆")
    assert ok_trial is True, "试堆工艺档应可改"
    assert reason_trial
    assert policy.moistcfg_light("试堆") == "green"

    ok_done, _ = policy.can_change_target_moisture("已出堆")
    assert ok_done is False
    assert policy.moistcfg_light("已出堆") == "grey"

    ok_none, _ = policy.can_change_target_moisture(None)
    assert ok_none is False


def test_m2_gate_reconcile_light_for_jingmai_is_red_not_green(lab_db):
    rec = pile_gate.moistcfg_reconcile()
    assert rec["count"] >= 4
    by_no = {item["pile_no"]: item for item in rec["items"]}

    jm = by_no["PILE-景迈03"]
    assert jm["status"] == "正式渥堆"
    assert float(jm["target_moisture"]) == 17.5
    assert jm["can_change"] is False, "对账灯不得把正式渥堆中涂成可改绿"
    assert jm["light"] == "red", f"景迈03 对账灯应为红，实际 {jm['light']}"
    assert jm["phase"] == "in_progress"
    assert "正式渥堆" in jm["reason"]

    bz = by_no["PILE-班章06"]
    assert bz["status"] == "试堆"
    assert bz["can_change"] is True
    assert bz["light"] == "green"
    assert bz["phase"] == "changeable"

    # —— 工艺读引用拆开：进行中集合 vs 可改档集合 ——
    in_progress_nos = {r["pile_no"] for r in rec["in_progress"]}
    changeable_nos = {r["pile_no"] for r in rec["changeable"]}
    assert "PILE-景迈03" in in_progress_nos
    assert "PILE-南糯04" in in_progress_nos  # 另一批正式渥堆同样剔出可改集合
    assert "PILE-景迈03" not in changeable_nos
    assert "PILE-班章06" in changeable_nos
    assert in_progress_nos.isdisjoint(changeable_nos), "进行中与可改档读引用不得交叠"
    assert rec["locked_count"] == len(rec["in_progress"])
    assert rec["changeable_count"] == len(rec["changeable"])

    # 每条引用都带灯色与拒因，供「列表读拒因」
    for ref in rec["in_progress"]:
        assert ref["light"] == "red" and ref["reason"]
        assert ref["fingerprint"], "正式渥堆引用须带锁指纹"


def test_m2_moistcfg_ref_detail_matches_process_config_field(lab_db):
    ref = pile_gate.moistcfg_ref("PILE-景迈03")
    assert ref["exists"] is not False
    assert ref["pile_no"] == "PILE-景迈03"
    assert ref["status"] == "正式渥堆"
    assert float(ref["target_moisture"]) == 17.5, "详情工艺档字段须与 pile_batch.target_moisture 对齐"
    assert ref["can_change"] is False and ref["light"] == "red"
    assert ref["fingerprint"]
    # 锁指纹须已压账（seed/补压后存在 MOISTCFG_LOCK 账册行）
    assert ref["lock_pressed"] is True
    assert ref["lock_ledger_no"]


def test_m2_snapshot_exposes_split_moistcfg_read_ref(lab_db):
    snap = pile_gate.snapshot("PILE-景迈03")
    mc = snap["moistcfg"]
    assert mc["phase"] == "in_progress"
    assert mc["can_change"] is False
    # 联读快照其余主链字段不受闸口影响（五页巡回仍可读）
    assert snap["pile"]["pile_no"] == "PILE-景迈03"
    assert snap["turn"]["turn_no"] == "TR-02"
    assert snap["climate"]["patrol_no"] == "CL-03"
    assert snap["moisture"]["test_no"] == "MS-02"
