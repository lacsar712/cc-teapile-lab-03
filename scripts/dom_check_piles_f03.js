/* dom_check_piles_f03.js —— 渥堆批页 DOM 级闸口演练（jsdom）。
 * 真实加载 /piles.html 及其 common.js / pages/piles.js，注入 dispatcher 会话，
 * 模拟页面动作：对账灯渲染 → 选中 PILE-景迈03 → 提交改目标含水 → 读拒因框 →
 * 点「联读」→ 渥堆详情渲染工艺档字段与停留拒因。
 *
 * 运行：NODE_PATH=/tmp/tp-jsdom/node_modules node scripts/dom_check_piles_f03.js [baseUrl]
 */
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const BASE = process.argv[2] || process.env.TP_BASE_URL || "http://127.0.0.1:13502";
const PILE = "PILE-景迈03";
const checks = [];
const vc = new VirtualConsole();
vc.on("error", (...a) => console.log("[dom:console-error]", a.map(String).join(" ").slice(0, 300)));
vc.on("jsdomError", (e) => console.log("[dom:jsdomError]", String((e && e.message) || e).slice(0, 300)));
function chk(name, ok, detail) {
  checks.push({ name, ok: !!ok, detail: detail || "" });
  console.log((ok ? "  PASS " : "  FAIL ") + "[dom] " + name + (detail ? " — " + detail : ""));
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, timeout = 8000, label = "condition") {
  const t0 = Date.now();
  let last = null;
  while (Date.now() - t0 < timeout) {
    try { last = fn(); if (last) return last; } catch (e) { last = e.message; }
    await sleep(120);
  }
  throw new Error("等待超时: " + label + " last=" + JSON.stringify(last));
}

(async () => {
  // 1) 登录拿 token（与浏览器 /api/login 同口径）
  const loginResp = await fetch(BASE + "/api/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username: "dispatcher", password: "teapile" }),
  });
  const loginBody = await loginResp.json();
  if (!loginBody.token) throw new Error("登录失败: " + JSON.stringify(loginBody));
  const token = loginBody.token;
  console.log("[dom] login ok as", loginBody.user.username, loginBody.user.role);

  // 2) 带会话头拉取 piles.html（页面路由同样认 X-Teapile-Token），再交给 jsdom 执行真实脚本
  const pageResp = await fetch(BASE + "/piles.html", { headers: { "X-Teapile-Token": token } });
  const htmlText = await pageResp.text();
  if (pageResp.status !== 200 || !htmlText.includes("moistcfg-form")) {
    throw new Error("piles.html 拉取异常 status=" + pageResp.status + " head=" + htmlText.slice(0, 120));
  }
  const dom = new JSDOM(htmlText, {
    url: BASE + "/piles.html",
    runScripts: "dangerously",
    resources: "usable",
    pretendToBeVisual: true,
    virtualConsole: vc,
    beforeParse(window) {
      window.sessionStorage.setItem("teapile_token", token);
      window.matchMedia = window.matchMedia || (() => ({ matches: false, addListener() {}, removeListener() {} }));
    },
  });
  const { window } = dom;
  const doc = window.document;
  // 诊断：脚本是否装载
  await sleep(1200);
  console.log("[dom] 装载诊断 title=", doc.title, " TP=", typeof window.TP,
    " piles handler=", typeof doc.getElementById("moistcfg-form").onsubmit,
    " lightsLen=", (doc.getElementById("moistcfg-lights") || {}).textContent?.length);

  // 3) 等对账灯渲染出景迈03 红灯
  await waitFor(() => {
    const box = doc.getElementById("moistcfg-lights");
    return box && box.textContent.includes(PILE) && box.textContent.includes("锁定红") ? box : null;
  }, 10000, "对账灯渲染景迈红灯");
  const lightsText = doc.getElementById("moistcfg-lights").textContent;
  chk("对账灯列表渲染 PILE-景迈03 且为锁定红（非可改绿）",
    lightsText.includes(PILE) && lightsText.includes("锁定红") && lightsText.includes("剔出可改集合"),
    lightsText.replace(/\s+/g, " ").slice(0, 220));
  chk("对账灯同时给出 policy 拒因文案", lightsText.includes("正式渥堆中目标含水工艺档已锁定"));

  // 4) 改档下拉含景迈03 且 value 为其 pile id
  const sel = doc.getElementById("moistcfg-pile");
  const opt = Array.from(sel.options).find((o) => o.textContent.includes(PILE));
  chk("改档批次下拉列出 PILE-景迈03（可被选中尝试）", !!opt, opt ? opt.textContent.trim() : "无选项");
  const jmId = opt ? opt.value : null;
  sel.value = jmId;
  sel.dispatchEvent(new window.Event("change", { bubbles: true }));
  await sleep(150);
  const currentText = doc.getElementById("moistcfg-current").textContent;
  chk("选中后当前工艺档字段回显 target_moisture=17.5", currentText.includes("17.5"), currentText.trim());
  chk("隐藏锁指纹已带入", /^[0-9a-f]{32}$/.test(doc.getElementById("moistcfg-fp").value),
    doc.getElementById("moistcfg-fp").value);

  // 5) 页面动作：填新含水 16.2 并提交过闸表单
  doc.getElementById("moistcfg-value").value = "16.2";
  const form = doc.getElementById("moistcfg-form");
  form.dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true }));

  // 6) 等拒因框出现（服务端 409 → catch 分支渲染）
  await waitFor(() => {
    const box = doc.getElementById("moistcfg-result");
    return box && !box.classList.contains("hidden") && box.textContent.includes("闸口拒回刷") ? box : null;
  }, 10000, "改档拒因框");
  const resultText = doc.getElementById("moistcfg-result").textContent;
  chk("提交改含水后页面显示闸口拒回刷 + 正式渥堆拒因",
    resultText.includes("正式渥堆") && resultText.includes("目标含水"), resultText.trim());

  // 7) 失败后页面自动联动联读：渥堆详情渲染工艺档字段 + 停留拒因
  await waitFor(() => {
    const box = doc.getElementById("moistcfg-detail");
    return box && box.textContent.includes("拒因停在渥堆详情") ? box : null;
  }, 10000, "渥堆详情拒因锚点");
  const detailText = doc.getElementById("moistcfg-detail").textContent.replace(/\s+/g, " ");
  chk("渥堆详情对工艺档字段 target_moisture=17.5（未被改写）", detailText.includes("17.5%"), detailText.slice(0, 260));
  chk("拒因停在渥堆详情", detailText.includes("正式渥堆中目标含水工艺档已锁定"));
  chk("详情展示锁指纹与切流账册号", /锁指纹\s*[0-9a-f]{16}/.test(detailText) && detailText.includes("PFL-"),
    detailText.match(/账册\s*PFL-\w+/)?.[0] || "缺账册号");

  // 8) 手动点「联读」按钮（五页共用的 gate snapshot 入口，中文批号 UTF-8 解码修复后可用）
  doc.getElementById("cross-pile").value = PILE;
  doc.getElementById("btn-cross").click();
  await waitFor(() => {
    const pre = doc.getElementById("cross-out").textContent;
    return pre.includes('"pile_no": "PILE-景迈03"') && pre.includes("moistcfg") ? pre : null;
  }, 10000, "联读 JSON 含景迈");
  const crossJson = JSON.parse(doc.getElementById("cross-out").textContent);
  chk("联读 JSON：pile.target_moisture 仍 17.5、status 正式渥堆",
    crossJson.pile.target_moisture === 17.5 && crossJson.pile.status === "正式渥堆",
    `target=${crossJson.pile.target_moisture} status=${crossJson.pile.status}`);
  chk("联读 JSON：moistcfg.last_refuse_reason 已停留",
    !!(crossJson.moistcfg && crossJson.moistcfg.last_refuse_reason),
    crossJson.moistcfg && crossJson.moistcfg.last_refuse_reason);

  // 9) 在仓数据表仍渲染且景迈行目标含水为 17.5（列表字段不脏）
  const tableText = doc.getElementById("data-table").textContent.replace(/\s+/g, " ");
  chk("在仓数据表可见 PILE-景迈03 行且工艺档字段 17.5", tableText.includes(PILE) && tableText.includes("17.5"),
    tableText.slice(0, 200));

  // 10) 刷新对账灯后最近拒回刷带尝试值 16.2（列表读拒因闭环）
  await waitFor(() => lightsTextUpdated(), 6000, "灯表刷新最近拒因");
  const lightsAfter = doc.getElementById("moistcfg-lights").textContent.replace(/\s+/g, " ");
  chk("对账列表刷新出最近拒回刷记录（含尝试值 16.2）",
    lightsAfter.includes("最近拒回刷") && lightsAfter.includes("16.2"),
    lightsAfter.match(/最近拒回刷[^｜]*/)?.[0]?.slice(0, 160) || "未找到");

  function lightsTextUpdated() {
    const t = doc.getElementById("moistcfg-lights").textContent;
    return t.includes("最近拒回刷") && t.includes("16.2") ? true : null;
  }

  const failed = checks.filter((c) => !c.ok);
  const report = {
    script: "dom_check_piles_f03.js", base_url: BASE, ran_at: new Date().toISOString(),
    checks, passed: failed.length === 0,
  };
  const outPath = path.join(__dirname, "..", "artifacts", "dom_check_piles_f03.json");
  fs.writeFileSync(outPath, JSON.stringify(report, null, 2), "utf-8");
  console.log("[dom] 报告:", outPath);
  console.log("[dom] 结论:", failed.length === 0 ? "PASS —— 渥堆批页 DOM 闸口演练全部符合" : `FAIL ${failed.length} 项`);
  window.close();
  process.exit(failed.length === 0 ? 0 : 1);
})().catch((e) => {
  console.error("[dom] 脚本异常:", e && e.stack || e);
  process.exit(2);
});
