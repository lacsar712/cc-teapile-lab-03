# -*- coding: utf-8 -*-
"""page_tour_tp_f03 · 五道页巡回并盯 PILE-景迈03。

路线（任务指定）：渥堆批 piles → 翻堆记录 turns → 温湿巡检 climates
                  → 水分抽检 moistures → 出堆干仓 drystores。

每页核对：HTML 200 且标题在；对应列表 API 中 PILE-景迈03 的链路行可读；
渥堆批页额外核对账灯/详情工艺档字段，并按页面真实动作尝试改含水（须 409 拒因），
随后验拒因停在 /api/gate/snapshot 的渥堆详情。另核 observer 只读账号写口 403。

用法：
  .venv/bin/python scripts/page_tour_tp_f03.py
  .venv/bin/python scripts/page_tour_tp_f03.py --base-url http://127.0.0.1:13502
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import requests  # noqa: E402

import tp_f03_harness as h  # noqa: E402

PILE_NO = "PILE-景迈03"

PAGES = [
    # slug, 页标题片段, 列表 API, 该页盯的景迈行断言函数返回 (ok, detail)
    ("piles", "渥堆发酵仓 · 渥堆批", "/api/piles"),
    ("turns", "渥堆发酵仓 · 翻堆记录", "/api/turns"),
    ("climates", "渥堆发酵仓 · 温湿巡检", "/api/climates"),
    ("moistures", "渥堆发酵仓 · 水分抽检", "/api/moistures"),
    ("drystores", "渥堆发酵仓 · 出堆干仓", "/api/drystores"),
]


def find_row(items, **kw):
    for r in items:
        if all(str(r.get(k)) == str(v) for k, v in kw.items()):
            return r
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="")
    ap.add_argument("--port", type=int, default=13511)
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--report", default="artifacts/page_tour_tp_f03.report.json")
    args = ap.parse_args()

    if args.base_url:
        base = args.base_url.rstrip("/")
        data_dir = None
    else:
        base, data_dir = h.start_server(port=args.port, data_dir=args.data_dir or None,
                                        prefix="page_tour_tp_f03_")

    me, _ = h.login_session(base, "dispatcher", "teapile")
    obs, _ = h.login_session(base, "observer", "teapile")
    print(f"[tour] base={base} data={data_dir or '(external)'}")

    checks = []
    page_timings = {}

    def chk(page: str, name: str, ok: bool, detail: str = ""):
        checks.append({"page": page, "name": name, "ok": bool(ok), "detail": detail})
        print(("  PASS " if ok else "  FAIL ") + f"[{page}] {name}" + (f" — {detail}" if detail else ""))

    # 渥堆联读快照：五页共用的跨表详情，先取一次全链
    t0 = time.perf_counter()
    snap = me.get(f"{base}/api/gate/snapshot?pile_no=" + requests.utils.quote(PILE_NO), timeout=10).json()
    page_timings["gate_snapshot_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    chk("gate", "联读快照含 PILE-景迈03 全链", snap.get("pile", {}).get("pile_no") == PILE_NO,
        f"turn={snap.get('turn',{}).get('turn_no')} climate={snap.get('climate',{}).get('patrol_no')} "
        f"moisture={snap.get('moisture',{}).get('test_no')} store={snap.get('store',{}).get('store_no')}")

    for slug, title_marker, list_api in PAGES:
        t0 = time.perf_counter()
        html = me.get(f"{base}/{slug}.html", timeout=10)
        html_ms = round((time.perf_counter() - t0) * 1000, 1)
        page_timings[slug + "_html_ms"] = html_ms
        chk(slug, f"页面 {slug}.html 可访问且标题正确", html.status_code == 200 and title_marker in html.text,
            f"http={html.status_code} {html_ms}ms")

        t0 = time.perf_counter()
        data = me.get(base + list_api, timeout=10).json()
        api_ms = round((time.perf_counter() - t0) * 1000, 1)
        page_timings[slug + "_api_ms"] = api_ms
        items = data.get("items", [])
        jm_rows = [r for r in items if r.get("pile_no") == PILE_NO]
        chk(slug, f"列表 API {list_api} 读到 {PILE_NO}", len(jm_rows) >= 1, f"{len(jm_rows)} 行")

        if slug == "piles":
            jm = find_row(items, pile_no=PILE_NO)
            chk(slug, "详情对工艺档字段：target_moisture=17.5",
                jm is not None and abs(float(jm["target_moisture"]) - 17.5) < 1e-9,
                f"target={jm and jm.get('target_moisture')}")
            chk(slug, "状态确认正式渥堆", jm is not None and jm["status"] == "正式渥堆", jm and jm["status"])
            rec = me.get(f"{base}/api/piles/moistcfg/reconcile", timeout=10).json()
            ref = next(i for i in rec["items"] if i["pile_no"] == PILE_NO)
            chk(slug, "对账灯把正式渥堆涂成红灯（非可改绿）",
                ref["light"] == "red" and ref["can_change"] is False, f"light={ref['light']}")
            chk(slug, "进行中已剔出可改集合",
                PILE_NO not in {r["pile_no"] for r in rec["changeable"]}
                and PILE_NO in {r["pile_no"] for r in rec["in_progress"]})
            # 页面真实动作：在渥堆批页对景迈03尝试改含水 17.5 -> 16.2
            pile_id = jm["id"]
            rr = me.post(f"{base}/api/piles/{pile_id}/target-moisture",
                         json={"target_moisture": 16.2, "fingerprint": ref["fingerprint"]}, timeout=10)
            body = rr.json()
            chk(slug, "页面试图改含水被闸口拒回刷(409)", rr.status_code == 409
                and body.get("code") == "MOISTCFG_LOCKED" and "正式渥堆" in body.get("error", ""),
                f"http={rr.status_code} err={body.get('error')}")
            # 只读账号在同口必须 403
            ro = obs.post(f"{base}/api/piles/{pile_id}/target-moisture",
                          json={"target_moisture": 16.2}, timeout=10)
            chk(slug, "observer 只读账号改档被 403", ro.status_code == 403, f"http={ro.status_code}")
            # 列表读拒因 + 拒因停在渥堆详情
            rec2 = me.get(f"{base}/api/piles/moistcfg/reconcile", timeout=10).json()
            ref2 = next(i for i in rec2["items"] if i["pile_no"] == PILE_NO)
            chk(slug, "列表读到拒因（reconcile.last_refuse_reason）",
                bool(ref2.get("last_refuse_reason")) and "正式渥堆" in ref2["last_refuse_reason"],
                ref2.get("last_refuse_reason") or "")
            snap2 = me.get(f"{base}/api/gate/snapshot?pile_no=" + requests.utils.quote(PILE_NO), timeout=10).json()
            mc = snap2["moistcfg"]
            chk(slug, "拒因停在渥堆详情（snapshot.moistcfg）",
                bool(mc.get("last_refuse_reason")) and "正式渥堆" in mc["last_refuse_reason"],
                mc.get("last_refuse_reason") or "")
            chk(slug, "拒后工艺档字段仍 17.5、状态仍正式渥堆",
                abs(float(snap2["pile"]["target_moisture"]) - 17.5) < 1e-9
                and snap2["pile"]["status"] == "正式渥堆")
            # 前端脚本确实带新闸口接线
            js = me.get(f"{base}/static/js/pages/piles.js", timeout=10).text
            chk(slug, "piles.js 含对账灯与过闸改档接线",
                "moistcfg/reconcile" in js and "target-moisture" in js and "moistcfg-detail" in js)

        elif slug == "turns":
            tr = find_row(items, pile_no=PILE_NO, turn_no="TR-02")
            chk(slug, "翻堆记录 TR-02（景迈03 已翻 48h）可读",
                tr is not None and tr["status"] == "已翻" and abs(float(tr["gap_hours"]) - 48.0) < 1e-9,
                str(tr and {k: tr.get(k) for k in ("turn_no", "gap_hours", "status")}))

        elif slug == "climates":
            cl = find_row(items, pile_no=PILE_NO, patrol_no="CL-03")
            chk(slug, "温湿巡检 CL-03（景迈03 55℃/80% 已巡）可读",
                cl is not None and cl["status"] == "已巡" and float(cl["temp_c"]) == 55.0
                and float(cl["rh_pct"]) == 80.0,
                str(cl and {k: cl.get(k) for k in ("patrol_no", "temp_c", "rh_pct", "status")}))

        elif slug == "moistures":
            ms = find_row(items, pile_no=PILE_NO, test_no="MS-02")
            chk(slug, "水分抽检 MS-02（景迈03 未测样）可读",
                ms is not None and ms["status"] == "未测",
                str(ms and {k: ms.get(k) for k in ("test_no", "moisture_pct", "status")}))
            chk(slug, "区分抽检实测值与工艺档目标含水（两字段不混轨）",
                ms is not None and abs(float(ms["moisture_pct"]) - 0.0) < 1e-9
                and abs(float(snap["pile"]["target_moisture"]) - 17.5) < 1e-9,
                f"实测 moisture_test.moisture_pct={ms and ms['moisture_pct']}；"
                f"工艺档 pile_batch.target_moisture={snap['pile']['target_moisture']}")

        elif slug == "drystores":
            ds = find_row(items, pile_no=PILE_NO, store_no="DS-02")
            chk(slug, "出堆干仓 DS-02（景迈03 待干仓旁路样例）可读",
                ds is not None and ds["status"] == "待干仓",
                str(ds and {k: ds.get(k) for k in ("store_no", "days", "status", "note")}))
            chk(slug, "闸口未误写干仓旁路表（DS-02 仍待干仓、note 原样）",
                ds is not None and ds["status"] == "待干仓" and "退堆旁路样例" in (ds.get("note") or ""))

    total_ms = round(sum(v for k, v in page_timings.items() if k.endswith("_html_ms") or k.endswith("_api_ms")), 1)
    timing_ok = all(v < 5000 for k, v in page_timings.items())
    chk("tour", "耗时自检：各页 HTML/API 均 <5s", timing_ok, str(page_timings))
    print(f"[tour] 五页巡回接口耗时合计约 {total_ms}ms；耗时自检：{'通过' if timing_ok else '未过'}")

    ok_all = all(c["ok"] for c in checks)
    report = {
        "script": "page_tour_tp_f03", "pile_no": PILE_NO, "base_url": base,
        "data_dir": str(data_dir) if data_dir else None,
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "timings_ms": page_timings, "checks": checks, "passed": ok_all,
    }
    report_path = h.write_report(Path(args.report) if Path(args.report).is_absolute()
                                 else h.ROOT / args.report, report)
    print(f"[tour] 报告已写 {report_path}")
    print("[tour] 结论：", "PASS —— 五页巡回正常，景迈03 闸口拒因/字段/状态全部符合" if ok_all
          else "FAIL —— 见上方 FAIL 项")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
