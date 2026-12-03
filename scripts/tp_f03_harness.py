# -*- coding: utf-8 -*-
"""tp-f03 脚本共享夹具：在隔离数据目录里以真实 waitress + 真 HTTP 启动渥堆仓。

供 race_tp_moistcfg_03.py（双会话抢改）与 page_tour_tp_f03.py（五页巡回）复用。
注意：本夹具启动的服务与调用方同进程，线程内 serve，退出脚本即收。
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
RUNTIME = ROOT / ".runtime"
ARTIFACTS = ROOT / "artifacts"

if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def prepare_data_dir(path: str | Path | None = None, prefix: str = "tp-f03-") -> Path:
    if path:
        d = Path(path)
        d.mkdir(parents=True, exist_ok=True)
    else:
        RUNTIME.mkdir(parents=True, exist_ok=True)
        d = Path(tempfile.mkdtemp(prefix=prefix, dir=str(RUNTIME)))
    # 必须在 import db 之前设定：db.DATA/DB_PATH 在导入时定型。
    os.environ["TEAPILE_DATA"] = str(d)
    return d


def start_server(port: int = 13510, data_dir: str | Path | None = None, prefix: str = "tp-f03-"):
    """启动隔离服务，返回 (base_url, data_dir)。"""
    d = prepare_data_dir(data_dir, prefix=prefix)
    import logging
    logging.getLogger("waitress").setLevel(logging.ERROR)
    from waitress import serve
    from app_factory import create_app

    app = create_app()

    def _run():
        try:
            serve(app, host="127.0.0.1", port=port, threads=8)
        except Exception as exc:  # noqa: BLE001
            print("[harness] waitress 退出：", exc)

    t = threading.Thread(target=_run, name=f"waitress-{port}", daemon=True)
    t.start()

    import requests
    base = f"http://127.0.0.1:{port}"
    last = None
    for _ in range(80):
        try:
            r = requests.get(base + "/login", timeout=1.5)
            if r.status_code == 200:
                return base, d
            last = f"status={r.status_code}"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(0.25)
    raise RuntimeError(f"服务在 {base} 未就绪：{last}")


def add_worker_users(data_dir: Path, names=("tp_worker_03a", "tp_worker_03b")) -> list[str]:
    """在隔离库中追加两名 dispatcher 工艺员（双会话=两个独立登录身份）。"""
    import auth
    db_path = Path(data_dir) / "teapile.sqlite3"
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for name in names:
            conn.execute(
                "INSERT OR IGNORE INTO users(username, password, role) VALUES (?,?,?)",
                (name, auth._hash("teapile"), "dispatcher"),
            )
        conn.commit()
    finally:
        conn.close()
    return list(names)


def login_session(base: str, username: str, password: str = "teapile"):
    """登录并返回带 X-Teapile-Token 的 requests.Session（等价浏览器会话）。"""
    import requests
    s = requests.Session()
    r = s.post(base + "/api/login", json={"username": username, "password": password}, timeout=10)
    r.raise_for_status()
    token = r.json()["token"]
    s.headers["X-Teapile-Token"] = token
    return s, token


def db_connect(data_dir: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(Path(data_dir) / "teapile.sqlite3"), timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def write_report(name: str, payload: dict) -> Path:
    import json
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    p = ARTIFACTS / name
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
