# -*- coding: utf-8 -*-
"""race_tp_moistcfg_03 · PILE-景迈03 目标含水工艺档双会话抢改争用脚本。

路线：两名工艺员（两个独立登录会话）对同一批 PILE-景迈03（正式渥堆，target=17.5）
用 Barrier 同时 POST /api/piles/<id>/target-moisture 抢改目标含水。

落定闸口的期望（tp-f03 正确工程形态）：
  - 两端都被 pile_svc 改档写口拒绝：HTTP 409 / code=MOISTCFG_LOCKED，拒因停在锁档策略；
  - target_moisture 仍是 17.5、status 仍是 正式渥堆；
  - pile_batch 中 PILE-景迈03 仍只有 1 份工艺档（无叠双份、无影子旁路轨）；
  - pile_flow_ledger 有 MOISTCFG_LOCK 锁指纹，且两端各留一条 MOISTCFG_WRITE_REFUSED。

用法：
  .venv/bin/python scripts/race_tp_moistcfg_03.py                # 自启隔离服务
  .venv/bin/python scripts/race_tp_moistcfg_03.py --base-url http://127.0.0.1:13502
"""
from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests  # noqa: E402

import tp_f03_harness as h  # noqa: E402

PILE_NO = "PILE-景迈03"
ORIGINAL_MOISTURE = 17.5
RACE_VALUES = [(16.10, "tp_worker_03a"), (19.90, "tp_worker_03b")]


def run_race(base: str, sessions, pile_id: int, fingerprint: str, use_db: Path | None):
    barrier = threading.Barrier(2)
    outcomes: list[dict] = []
    olock = threading.Lock()

    def fire(session, value: float, actor: str):
        barrier.wait(timeout=15)
        t0 = time.perf_counter()
        try:
            r = session.post(
                f"{base}/api/piles/{pile_id}/target-moisture",
                json={"target_moisture": value, "fingerprint": fingerprint},
                timeout=20,
            )
            ms = round((time.perf_counter() - t0) * 1000, 1)
            try:
                body = r.json()
            except Exception:  # noqa: BLE001
                body = {"raw": r.text[:300]}
            with olock:
                outcomes.append({
                    "actor": actor, "attempt_value": value, "http_status": r.status_code,
                    "elapsed_ms": ms, "body": body,
                })
        except Exception as exc:  # noqa: BLE001
            ms = round((time.perf_counter() - t0) * 1000, 1)
            with olock:
                outcomes.append({
                    "actor": actor, "attempt_value": value, "http_status": "EXC",
                    "elapsed_ms": ms, "body": {"error": repr(exc)},
                })

    threads = [
        threading.Thread(target=fire, args=(sessions[i], RACE_VALUES[i][0], RACE_VALUES[i][1]),
                          name=f"race-{RACE_VALUES[i][1]}")
        for i in range(2)
    ]
    wall0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
        assert not t.is_alive(), "抢改线程卡死"
    wall_ms = round((time.perf_counter() - wall0) * 1000, 1)
    outcomes.sort(key=lambda o: o["actor"])
    return outcomes, wall_ms


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="")
    ap.add_argument("--port", type=int, default=13510)
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--report", default="artifacts/race_tp_moistcfg_03.report.json")
    args = ap.parse_args()

    started_here = False
    data_dir = None
    if args.base_url:
        base = args.base_url.rstrip("/")
        # 外部服务：用两个 dispatcher 会话（双会话=两个独立登录 token）
        s_a, _ = h.login_session(base, "dispatcher", "teapile")
        s_b, _ = h.login_session(base, "dispatcher", "teapile")
        actors = ["dispatcher-会话A", "dispatcher-会话B"]
        use_db = Path(args.data_dir) if args.data_dir else None
    else:
        base, data_dir = h.start_server(port=args.port, data_dir=args.data_dir or None,
                                        prefix="race_tp_moistcfg_03_")
        started_here = True
        names = h.add_worker_users(data_dir)
        s_a, _ = h.login_session(base, names[0])
        s_b, _ = h.login_session(base, names[1])
        actors = names
        use_db = data_dir

    print(f"[race] base={base} data={data_dir or '(external)'}")

    # 定位批次 + 取锁指纹（页面对账灯同源数据）
    r = s_a.get(f"{base}/api/piles", timeout=10)
    r.raise_for_status()
    piles = r.json()["items"]
    jm = next((p for p in piles if p["pile_no"] == PILE_NO), None)
    if not jm:
        print("[race] FAIL：种子中找不到", PILE_NO)
        return 2
    pile_id = jm["id"]
    print(f"[race] 夹具 {PILE_NO} id={pile_id} status={jm['status']} target_moisture={jm['target_moisture']}")
    rec = s_a.get(f"{base}/api/piles/moistcfg/reconcile", timeout=10).json()
    ref = next(i for i in rec["items"] if i["pile_no"] == PILE_NO)
    fingerprint = ref["fingerprint"] or ""
    print(f"[race] 对账灯 light={ref['light']} can_change={ref['can_change']} fp={fingerprint[:16]}…")

    outcomes, wall_ms = run_race(base, [s_a, s_b], pile_id, fingerprint, use_db)
    for o in outcomes:
        print(f"[race] {o['actor']} 抢改 {o['attempt_value']} -> HTTP {o['http_status']} "
              f"({o['elapsed_ms']}ms) code={o['body'].get('code')} err={o['body'].get('error')}")

    checks = []

    def chk(name: str, ok: bool, detail: str = ""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})
        print(("  PASS " if ok else "  FAIL ") + name + (f" — {detail}" if detail else ""))

    # 1) 两端都必须被闸口拒绝（不得有任何一端 200 成功）
    locked_both = all(o["http_status"] == 409 and o["body"].get("code") == "MOISTCFG_LOCKED" for o in outcomes)
    chk("双会话抢改两端均被拒(409/MOISTCFG_LOCKED)", locked_both,
        "; ".join(f"{o['actor']}:{o['http_status']}" for o in outcomes))
    any_success = any(o["http_status"] == 200 for o in outcomes)
    chk("无任何一端改写成功", not any_success)

    # 2) HTTP 读回：字段不脏、状态不变
    after = s_a.get(f"{base}/api/piles", timeout=10).json()["items"]
    jm_after = next(p for p in after if p["id"] == pile_id)
    chk("目标含水仍为 17.5（字段不脏）", abs(float(jm_after["target_moisture"]) - ORIGINAL_MOISTURE) < 1e-9,
        f"target={jm_after['target_moisture']}")
    chk("状态仍正式渥堆", jm_after["status"] == "正式渥堆", jm_after["status"])

    snap = s_a.get(f"{base}/api/gate/snapshot?pile_no=" + requests.utils.quote(PILE_NO), timeout=10).json()
    mc = snap["moistcfg"]
    chk("拒因停在渥堆详情(snapshot.moistcfg)", bool(mc.get("last_refuse_reason")) and "正式渥堆" in mc["last_refuse_reason"],
        mc.get("last_refuse_reason") or "")
    chk("详情工艺档字段对得上 17.5", abs(float(snap["pile"]["target_moisture"]) - 17.5) < 1e-9)

    rec2 = s_a.get(f"{base}/api/piles/moistcfg/reconcile", timeout=10).json()
    ref2 = next(i for i in rec2["items"] if i["pile_no"] == PILE_NO)
    chk("对账灯仍红、仍剔出可改集合", ref2["light"] == "red" and ref2["can_change"] is False
        and PILE_NO not in {x["pile_no"] for x in rec2["changeable"]})
    chk("列表读到最近拒因", bool(ref2.get("last_refuse_reason")))

    # 3) 落库核对：一份工艺档 + 账册锁指纹 + 两条拒账
    db_detail = {}
    if use_db is not None and Path(use_db).exists() and (Path(use_db) / "teapile.sqlite3").exists():
        conn = h.db_connect(use_db)
        try:
            cfg_n = conn.execute("SELECT COUNT(*) c FROM pile_batch WHERE pile_no=?", (PILE_NO,)).fetchone()["c"]
            cfg_val = conn.execute("SELECT target_moisture,status FROM pile_batch WHERE pile_no=? ORDER BY id",
                                    (PILE_NO,)).fetchall()
            lock_n = conn.execute("SELECT COUNT(*) c FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_LOCK'",
                                  (PILE_NO,)).fetchone()["c"]
            ref_n = conn.execute("SELECT COUNT(*) c FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_WRITE_REFUSED'",
                                  (PILE_NO,)).fetchone()["c"]
            ref_actors = [r["actor"] for r in conn.execute(
                "SELECT actor FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_WRITE_REFUSED' ORDER BY id",
                (PILE_NO,)).fetchall()]
            ref_vals = [r["attempted_value"] for r in conn.execute(
                "SELECT attempted_value FROM pile_flow_ledger WHERE pile_no=? AND event_kind='MOISTCFG_WRITE_REFUSED' ORDER BY id",
                (PILE_NO,)).fetchall()]
            db_detail = {"cfg_count": cfg_n, "cfg_rows": [dict(r) for r in cfg_val],
                         "lock_ledger_count": lock_n, "refused_count": ref_n,
                         "refused_actors": ref_actors, "refused_values": ref_vals}
            chk("同批工艺档仅一份（不并双份）", cfg_n == 1, f"cfg_count={cfg_n}")
            chk("库内目标含水未变 17.5", all(abs(r["target_moisture"] - 17.5) < 1e-9 for r in cfg_val))
            chk("锁指纹账册至少一条", lock_n >= 1)
            chk("双会话各留一条拒回刷账", ref_n >= 2 and set(ref_vals) == {16.10, 19.90},
                f"ref_n={ref_n} actors={ref_actors} vals={ref_vals}")
        finally:
            conn.close()
    else:
        chk("落库核对（提供 --data-dir 或自启服务时执行）", True, "跳过：无本地库路径")

    max_req_ms = max(o["elapsed_ms"] for o in outcomes)
    timing_ok = wall_ms < 30000 and max_req_ms < 10000
    chk("耗时自检：抢改墙钟 <30s 且单请求 <10s", timing_ok, f"wall={wall_ms}ms max_req={max_req_ms}ms")
    print(f"[race] 耗时自检：{'通过' if timing_ok else '未过'}（并发墙钟 {wall_ms}ms，最慢请求 {max_req_ms}ms）")

    ok_all = all(c["ok"] for c in checks)
    report = {
        "script": "race_tp_moistcfg_03", "pile_no": PILE_NO, "base_url": base,
        "data_dir": str(data_dir) if data_dir else None,
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "race_wall_ms": wall_ms, "max_request_ms": max_req_ms,
        "outcomes": outcomes, "db": db_detail, "checks": checks, "passed": ok_all,
    }
    report_path = h.write_report(Path(args.report) if Path(args.report).is_absolute()
                                 else h.ROOT / args.report, report)
    print(f"[race] 报告已写 {report_path}")
    print("[race] 结论：", "PASS —— 双会话抢改被闸口双双拒回刷，工艺档未脏、未并份" if ok_all
          else "FAIL —— 存在假绿/双写/并份")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
