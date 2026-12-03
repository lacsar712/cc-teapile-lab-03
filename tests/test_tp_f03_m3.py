# -*- coding: utf-8 -*-
"""争用失败测（test_tp_f03_m3）：同一批两端同时改目标含水都成功 → 叠双份。

闸口归属：pile_svc 改档写口的「检查 + 原位更新」原子性（BEGIN IMMEDIATE 单事务），
配合 policy 状态策略与 pile_gate 读模型。HTTP 双会话抢改另由
scripts/race_tp_moistcfg_03.py 对活服务验证（本文件在进程内用真线程 + 真 sqlite 争用）。

过关条款：
  1. 对正式渥堆 PILE-景迈03 两端用 Barrier 同时抢改，不得有任何一端成功；
     两端都须拿到 MOISTConfigLocked 拒因；
  2. 抢改后 target_moisture 仍 17.5、status 仍正式渥堆、pile_batch 该批仅 1 份；
  3. 账册留下两条 MOISTCFG_WRITE_REFUSED（两端各自留痕），锁指纹不变；
  4. 正控争用：对试堆 PILE-班章06 两端同时改（可改档），写口必须原位 UPDATE，
     结束后该批仍只有 1 份工艺档，最终值必为两端之一——绝不并出两份。
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "backend"))

import db  # noqa: E402
from seed import seed_data  # noqa: E402
from services import pile_svc  # noqa: E402


@pytest.fixture()
def lab_db(tmp_path, monkeypatch):
    data_dir = tmp_path / "teapile-data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA", data_dir)
    monkeypatch.setattr(db, "DB_PATH", data_dir / "teapile.sqlite3")
    seed_data()
    return data_dir


def _race(pile_id, values_actors, *, barrier_timeout=10):
    barrier = threading.Barrier(len(values_actors))
    outcomes: list[tuple] = []
    lock = threading.Lock()

    def worker(value, actor):
        barrier.wait(timeout=barrier_timeout)
        try:
            item = pile_svc.update_target_moisture(pile_id, value, actor=actor)
            with lock:
                outcomes.append(("ok", actor, float(item["target_moisture"])))
        except Exception as exc:  # noqa: BLE001 - 争用测要收齐两端结局
            with lock:
                outcomes.append(("refused", actor, type(exc).__name__, str(exc)))

    threads = [
        threading.Thread(target=worker, args=(value, actor), name=f"race-{actor}")
        for value, actor in values_actors
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "争用线程超时未结束（疑似写锁死锁）"
    return outcomes


def test_m3_two_ends_race_formal_jingmai_both_refused_no_duplicate_config(lab_db):
    jm = next(r for r in pile_svc.list_items() if r["pile_no"] == "PILE-景迈03")
    fp_before = None
    with db.connect() as conn:
        lock_row = conn.execute(
            "SELECT config_fingerprint FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK' ORDER BY id DESC LIMIT 1",
            ("PILE-景迈03",),
        ).fetchone()
        fp_before = lock_row["config_fingerprint"] if lock_row else None
    assert fp_before

    outcomes = _race(jm["id"], [(16.10, "tp_worker_03a"), (19.90, "tp_worker_03b")])

    # —— 失败测的红/绿分界：旧实现下两端会都成功并可能叠双份 ——
    ok = [o for o in outcomes if o[0] == "ok"]
    refused = [o for o in outcomes if o[0] == "refused"]
    assert len(outcomes) == 2
    assert ok == [], f"正式渥堆抢改不得有任一端成功，成功结局：{ok}"
    assert len(refused) == 2
    assert all(o[2] == "MoistConfigLocked" for o in refused), outcomes
    assert all("正式渥堆" in o[3] for o in refused), outcomes
    actors = {o[1] for o in refused}
    assert actors == {"tp_worker_03a", "tp_worker_03b"}

    after = pile_svc.get_item(jm["id"])
    assert float(after["target_moisture"]) == 17.5
    assert after["status"] == "正式渥堆"

    with db.connect() as conn:
        cfg_rows = conn.execute(
            "SELECT id, target_moisture, status FROM pile_batch WHERE pile_no=? ORDER BY id",
            ("PILE-景迈03",),
        ).fetchall()
        refused_rows = conn.execute(
            "SELECT actor, attempted_value FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_WRITE_REFUSED' ORDER BY id",
            ("PILE-景迈03",),
        ).fetchall()
        fp_after = conn.execute(
            "SELECT config_fingerprint FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK' ORDER BY id DESC LIMIT 1",
            ("PILE-景迈03",),
        ).fetchone()["config_fingerprint"]
    assert len(cfg_rows) == 1, f"同批工艺档并出 {len(cfg_rows)} 份：{[dict(r) for r in cfg_rows]}"
    assert float(cfg_rows[0]["target_moisture"]) == 17.5
    assert len(refused_rows) == 2, "双会话两端各须留一条拒回刷账"
    assert {r["actor"] for r in refused_rows} == {"tp_worker_03a", "tp_worker_03b"}
    assert {float(r["attempted_value"]) for r in refused_rows} == {16.10, 19.90}
    assert fp_after == fp_before, "锁指纹不得被抢改冲掉"


def test_m3_race_on_changeable_trial_pile_still_single_config_row(lab_db):
    """可改档并发：允许最后写入者胜，但永远原位更新，不得 INSERT 出第二份工艺档。"""
    bz = next(r for r in pile_svc.list_items() if r["pile_no"] == "PILE-班章06")
    outcomes = _race(bz["id"], [(18.10, "tp_worker_a"), (18.90, "tp_worker_b")])
    assert len(outcomes) == 2
    # 两端都走合法写口（试堆可改）；若因 SQLite 忙等出现瞬时锁错误，写口应可重试语义——
    # 本测试要求原子写口把争用串行化，故两端结局都应是 ok。
    ok = [o for o in outcomes if o[0] == "ok"]
    assert len(ok) == 2, f"试堆可改档并发应被串行化而非报错：{outcomes}"

    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, target_moisture FROM pile_batch WHERE pile_no=? ORDER BY id",
            ("PILE-班章06",),
        ).fetchall()
    assert len(rows) == 1, f"并发改档不得并出两份工艺档：{[dict(r) for r in rows]}"
    assert float(rows[0]["target_moisture"]) in (18.10, 18.90)
    final_item = pile_svc.get_item(bz["id"])
    assert float(final_item["target_moisture"]) in (18.10, 18.90)
