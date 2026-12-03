/* 渥堆发酵仓 · 渥堆批
 * tp-f03：目标含水工艺档闸口。
 *  - 对账灯读 /api/piles/moistcfg/reconcile：进行中(正式渥堆)红灯锁档，可改集合只含试堆；
 *  - 改档走 POST /api/piles/<id>/target-moisture，正式渥堆由服务端拒回刷(409)，
 *    拒因同时回到对账列表与渥堆联读详情（拒因停在渥堆详情）。
 */
(function () {
  const api = "/api/piles";
  const title = "渥堆批";
  let cfgById = new Map();

  function lightDot(light) {
    const map = {
      green: ["#3d6b4f", "可改绿"],
      red: ["#a33b2b", "锁定红"],
      grey: ["#7a6a58", "归档灰"],
    };
    const pair = map[light] || map.grey;
    return '<span title="' + pair[1] + '" style="display:inline-block;width:10px;height:10px;border-radius:50%;background:' +
      pair[0] + ';margin-right:6px;vertical-align:middle"></span>';
  }

  function lightChip(r) {
    if (r.light === "green") return lightDot("green") + '<span class="chip ok">可改绿</span>';
    if (r.light === "red") return lightDot("red") + '<span class="chip warn">锁定红</span>';
    return lightDot("grey") + '<span class="chip">归档灰</span>';
  }

  async function refresh() {
    const rows = await TP.get(api);
    TP.renderTable(document.getElementById("data-table"), rows.items || [], ["id", "status", "target_moisture", "note"]);
    const sum = await TP.get(api + "/summary");
    document.getElementById("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function refreshMoistCfg() {
    const rec = await TP.get(api + "/moistcfg/reconcile");
    cfgById = new Map((rec.items || []).map((r) => [r.pile_id, r]));
    const box = document.getElementById("moistcfg-lights");
    if (box) {
      box.innerHTML =
        '<table><thead><tr><th>对账灯</th><th>渥堆批号</th><th>状态</th><th>工艺档字段<br/>目标含水</th><th>列表读拒因 / 锁指纹</th></tr></thead><tbody>' +
        (rec.items || []).map((r) => {
          const refuse = r.last_refuse_reason
            ? '<div style="color:var(--danger);margin-top:4px">最近拒回刷：' + r.last_refuse_reason +
              "（" + (r.last_refused_at || "") + "；尝试值 " + (r.last_attempted_value == null ? "—" : r.last_attempted_value) + "%）</div>"
            : "";
          return "<tr>" +
            "<td>" + lightChip(r) + "</td>" +
            "<td><b>" + r.pile_no + "</b></td>" +
            "<td>" + r.status + "</td>" +
            '<td>' + r.target_moisture + "%</td>" +
            '<td style="text-align:left">' +
              (r.can_change ? '<span class="chip ok">可改档集合</span> ' + r.reason
                            : '<span class="chip warn">剔出可改集合</span> ' + r.reason) +
              refuse +
              '<div class="muted" style="font-size:.76rem;margin-top:2px">锁指纹 ' +
                String(r.fingerprint || "—").slice(0, 16) + "… · 账册 " + (r.lock_ledger_no || "未压") +
                (r.locked_at ? " · 锁压 " + r.locked_at : "") + "</div>" +
            "</td>" +
          "</tr>";
        }).join("") +
        "</tbody></table>" +
        '<p class="muted" style="margin-top:6px">读引用拆开：进行中 ' + rec.in_progress.length +
          " 批（" + rec.in_progress.map((r) => r.pile_no).join("、") +
          "）｜可改档 " + rec.changeable.length + " 批（" +
          rec.changeable.map((r) => r.pile_no).join("、") + "）｜归档 " + rec.closed.length + " 批</p>";
    }
    const sel = document.getElementById("moistcfg-pile");
    if (sel) {
      const prev = sel.value;
      sel.innerHTML = (rec.items || []).map((r) => {
        const tag = r.can_change ? "可改" : (r.light === "red" ? "正式渥堆锁定" : "已归档");
        return '<option value="' + r.pile_id + '">' + r.pile_no + "｜" + r.status +
          "｜目标 " + r.target_moisture + "%｜" + tag + "</option>";
      }).join("");
      if (prev && Array.from(sel.options).some((o) => o.value === prev)) sel.value = prev;
      syncSelectedCfg();
    }
  }

  function syncSelectedCfg() {
    const sel = document.getElementById("moistcfg-pile");
    const fp = document.getElementById("moistcfg-fp");
    const cur = document.getElementById("moistcfg-current");
    if (!sel) return;
    const r = cfgById.get(Number(sel.value));
    if (!r) return;
    if (fp) fp.value = r.fingerprint || "";
    if (cur) {
      cur.innerHTML = "当前选中工艺档字段：<b>" + r.pile_no + "</b> · " + r.status +
        " · target_moisture=<b>" + r.target_moisture + "%</b> · 灯色 " + r.light +
        " · 锁指纹 " + String(r.fingerprint || "—").slice(0, 24);
    }
  }

  async function showPileDetail(pileNo) {
    const out = await TP.get("/api/gate/snapshot?pile_no=" + encodeURIComponent(pileNo));
    document.getElementById("cross-out").textContent = JSON.stringify(out, null, 2);
    TP.renderReadiness(document.getElementById("readiness-box"), out.readiness);
    const box = document.getElementById("moistcfg-detail");
    const mc = out.moistcfg;
    if (box && mc) {
      const refuseBlock = mc.last_refuse_reason
        ? '<div style="color:var(--danger);margin-top:6px"><b>拒因停在渥堆详情：</b>' + mc.last_refuse_reason +
          "（" + (mc.last_refused_at || "") + "；尝试值 " + (mc.last_attempted_value == null ? "—" : mc.last_attempted_value) + "%）</div>"
        : '<div class="muted" style="margin-top:6px">该批暂无拒回刷记录。</div>';
      box.innerHTML =
        '<div class="readiness-card ' + (mc.can_change ? "" : "blocked") + '">' +
          '<div class="status-pill">渥堆详情 · 目标含水工艺档字段</div>' +
          '<p style="margin:6px 0">' + lightChip(mc) +
          " <b>" + (mc.pile_no || pileNo) + "</b> · 状态 " + (mc.status || "—") +
          " · target_moisture=<b>" + (mc.target_moisture == null ? "—" : mc.target_moisture + "%") + "</p>" +
          '<p class="muted" style="margin:4px 0">策略：' + (mc.reason || "") + "</p>" +
          '<p class="muted" style="margin:4px 0">锁指纹 <code>' + (mc.fingerprint || "—") + "</code>" +
          " · 切流账册 " + (mc.lock_ledger_no || "未压") + " · 锁压时间 " + (mc.locked_at || "—") + "</p>" +
          refuseBlock +
        "</div>";
    }
    return out;
  }

  function bind() {
    TP.wireChrome();
    document.getElementById("btn-refresh").onclick = () => refresh().catch((e) => TP.flash(e, true));
    document.getElementById("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        await TP.post(api, body);
        TP.flash(title + "已写入", false);
        e.target.reset();
        await refresh();
        await refreshMoistCfg();
      } catch (ex) {
        TP.flash(ex, true);
      }
    };
    document.getElementById("btn-cross").onclick = async () => {
      try {
        const pile = document.getElementById("cross-pile").value.trim();
        await showPileDetail(pile);
      } catch (ex) {
        TP.flash(ex, true);
      }
    };

    const pileSel = document.getElementById("moistcfg-pile");
    if (pileSel) pileSel.onchange = syncSelectedCfg;

    document.getElementById("moistcfg-form").onsubmit = async (e) => {
      e.preventDefault();
      const sel = document.getElementById("moistcfg-pile");
      const valueInput = document.getElementById("moistcfg-value");
      const fpInput = document.getElementById("moistcfg-fp");
      const resultBox = document.getElementById("moistcfg-result");
      const id = Number(sel.value);
      const value = Number(valueInput.value);
      const picked = cfgById.get(id);
      resultBox.classList.remove("hidden");
      resultBox.style.background = "";
      resultBox.style.color = "";
      try {
        const out = await TP.post(api + "/" + id + "/target-moisture", {
          target_moisture: value,
          fingerprint: fpInput.value || "",
        });
        resultBox.classList.add("ok");
        resultBox.textContent = "改档过关：" + out.item.pile_no + " 目标含水已改写为 " + out.item.target_moisture + "%";
        TP.flash("目标含水工艺档已改：" + out.item.pile_no, false);
        valueInput.value = "";
        await refresh();
        await refreshMoistCfg();
        if (out.item && out.item.pile_no) await showPileDetail(out.item.pile_no);
      } catch (ex) {
        const msg = ex && ex.message ? ex.message : String(ex);
        resultBox.classList.remove("ok");
        resultBox.style.background = "#f8e4e0";
        resultBox.style.color = "var(--danger)";
        resultBox.textContent = "闸口拒回刷：" + msg;
        TP.flash(ex, true);
        // 列表读拒因：刷新对账灯（账册已记 REFUSED）；拒因停在渥堆详情：联动联读。
        await refreshMoistCfg().catch(() => {});
        if (picked) {
          document.getElementById("cross-pile").value = picked.pile_no;
          await showPileDetail(picked.pile_no).catch(() => {});
        }
      }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await TP.boot(title);
        await refresh();
        await refreshMoistCfg();
      } catch (e) {
        TP.flash(e, true);
      }
    }, 50);
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
