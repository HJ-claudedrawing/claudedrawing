// Injected by app.py only when CD_SELFTEST=1 (tests/webui_test.py). Clicks through the settings page in a
// throw-away home and writes the results into <pre id="selftest"> for headless Edge's --dump-dom.
(async () => {
  if (!new URLSearchParams(location.search).has("selftest")) return;   // screenshots load the page without it
  const out = [];
  const errs = [];
  if (typeof api !== "function" || typeof showTab !== "function") {     // the page's own script did not run (syntax error)
    const pre = document.createElement("pre"); pre.id = "selftest";
    pre.textContent = "FAIL page script did not run (syntax error? run: node --check on the <script> of webui.html)\nSELFTEST-DONE";
    document.body.append(pre);
    return;
  }
  window.addEventListener("error", e => errs.push(String(e.message)));
  window.addEventListener("unhandledrejection", e => errs.push(String(e.reason)));
  const wait = ms => new Promise(r => setTimeout(r, ms));
  // headless --virtual-time-budget fast-forwards timers, so wait on real round trips to the server instead of the clock
  async function until(f, ms = 15000) { for (let i = 0; i < ms / 10; i++) { try { if (await f()) return true; } catch (e) {}
    await fetch("/api/ping", {headers: {"X-CD-Token": TOKEN}}).catch(() => {}); await new Promise(r => setTimeout(r, 0)); } return false; }
  const ok = (name, cond, info) => out.push((cond ? "ok   " : "FAIL ") + name + (cond || info === undefined ? "" : "  " + info));
  const q = s => document.querySelector(s);
  const fire = (e, type) => e.dispatchEvent(new Event(type, {bubbles: true}));
  const state = () => api("state");
  try {
    ok("page loaded", await until(() => q('.row[data-key="max_stack"]')));
    ok("three style cards", document.querySelectorAll(".style").length === 3);
    ok("sample callout", q("#sample").textContent.includes("8x Ø4.5 관통"), q("#sample").textContent);
    // style card -> dirty bar
    [...document.querySelectorAll(".style")].find(b => b.textContent.includes("chain")).click();
    ok("style click marks dirty", q("#savebar").classList.contains("show") && q("#saveTxt").textContent.includes("치수 방식"), q("#saveTxt").textContent);
    // stepper +
    q('.row[data-key="max_stack"] .stepper button:last-child').click();
    ok("stepper", q('.row[data-key="max_stack"] .stepper span').textContent === "4");
    // switch
    const sw = q('.row[data-key="datum_symbols"] input'); sw.click();
    ok("switch", draft.datum_symbols === false);
    // scales text
    const sc = q('.row[data-key="scales"] input'); sc.value = "1:1, 1:2, 5:1"; fire(sc, "input");
    ok("scales parse", JSON.stringify(draft.scales) === "[1,0.5,5]", JSON.stringify(draft.scales));
    // template picker: the keyword and sheet-size rows are folded into it
    ok("keyword/sheet rows hidden", !q('.row[data-key="sheet_order"]') && !q('.row[data-key="template_keyword"]'));
    const tiles = [...document.querySelectorAll('.row[data-key="template"] .tpl')];
    ok("auto tile", tiles.some(b => b.dataset.path === "auto" && b.classList.contains("on")));
    const pick = tiles.find(b => b.dataset.path !== "auto");
    if (pick) {
      pick.click();
      const on = q('.row[data-key="template"] .tpl.on');
      ok("template tile picks the file", draft.template === pick.dataset.path && on && on.dataset.path === pick.dataset.path, draft.template);
    }
    // qty format updates the sample live
    const qf = q('.row[data-key="qty_format"] input'); qf.value = "{n}-"; fire(qf, "input");
    ok("sample follows qty_format", q("#sample").textContent.includes("8-Ø4.5"), q("#sample").textContent);
    // bad value -> server error shown, nothing written
    const th = q('.row[data-key="text_height_mm"] input'); th.value = "99"; fire(th, "input");
    q("#saveBtn").click();
    ok("server error shown on the row", await until(() => q('.row[data-key="text_height_mm"] .err')));
    let st = await state();
    ok("nothing written on error", st.rows.find(r => r.key === "max_stack").value === 3);
    th.value = "3.2"; fire(th, "input");
    // save
    q("#saveBtn").click();
    ok("saved", await until(() => q("#toast").textContent.includes("저장했습니다")), q("#toast").textContent);
    st = await state();
    const v = k => st.rows.find(r => r.key === k).value;
    ok("saved values", v("dim_style") === "chain" && v("max_stack") === 4 && v("datum_symbols") === false && JSON.stringify(v("scales")) === "[1,0.5,5]" && v("qty_format") === "{n}-"
       && (!pick || v("template") === pick.dataset.path),
       JSON.stringify([v("dim_style"), v("max_stack"), v("datum_symbols"), v("scales"), v("qty_format"), v("template")]));
    ok("bar hidden after save", await until(() => !q("#savebar").classList.contains("show")));
    // reset one row to default
    q('.row[data-key="max_stack"] .iconbtn').click();
    ok("row reset marks dirty", q('.row[data-key="max_stack"]').classList.contains("dirty"));
    q("#revertBtn").click();
    ok("revert", !q("#savebar").classList.contains("show") && draft.max_stack === 4);
    // rules tab
    showTab("rules");
    ok("outline", document.querySelectorAll("#outline button").length >= 3);
    const ta = q("#body"); ta.value += "\n- 자가 시험 규칙\n"; fire(ta, "input");
    ok("rules dirty", q("#saveTxt").textContent.includes("문장 규칙"));
    q("#saveBtn").click();
    ok("rules saved", await until(async () => (await state()).body.includes("자가 시험 규칙")));
    // jobs
    showTab("jobs");
    ok("jobs table", await until(() => q("#jobsCard table") || q("#jobsCard .empty:not(:has(.spin))")));
    // doctor
    showTab("doctor");
    ok("doctor rows", await until(() => document.querySelectorAll(".check").length >= 8, 40000), document.querySelectorAll(".check").length);
    // share: import preview + apply
    showTab("share");
    const exp = (await api("export")).text.replace("max_stack: 4", "max_stack: 2");
    await previewImport(new File([exp], "x.md"));
    ok("import preview", await until(() => q("#importBox .chg")));
    [...q("#importBox").querySelectorAll("button")].find(b => b.textContent.includes("적용")).click();
    ok("import applied", await until(async () => (await state()).rows.find(r => r.key === "max_stack").value === 2));
    // backups: two-step restore
    await until(() => q("#backupBox table"));
    const rb = q("#backupBox tbody tr:nth-child(2) button");
    rb.click();
    ok("restore asks twice", rb.textContent.includes("한 번 더"));
    rb.click();
    ok("restored", await until(() => q("#toast").textContent.includes("되돌렸습니다")));
    // draw tab (fake claude): login shown, work folder, guard on paths, queue -> questions -> answer -> done
    showTab("draw");
    ok("draw tab: claude logged in", await until(() => q("#agents") && q("#agents").textContent.includes("로그인됨")), q("#agents") && q("#agents").textContent);
    ok("draw tab: GPT row", !!q('#agents [data-agent="gpt"] .nm'));
    const swBtn = () => [...q('#agents [data-agent="claude"]').querySelectorAll("button")].find(b => b.textContent === "다른 계정");
    ok("switch account: button", !!swBtn());
    swBtn().click();
    ok("switch account: panel with email", !!q('#agents [data-switch="claude"] input[type=email]'));
    let swErr = null; try { await api("agent/login", {agent: "claude", switch: true, email: "not-an-email"}); } catch (e) { swErr = e.message; }
    ok("switch account: bad email refused", swErr && swErr.includes("이메일"), swErr);
    [...q('#agents [data-switch="claude"]').querySelectorAll("button")].find(b => b.textContent === "취소").click();
    ok("switch account: cancel closes", !q('#agents [data-switch="claude"]'));
    const home = (await api("workspace")).default.replace(/[\\/]claudedrawing$/, "");
    const bad = await api("workspace/check", {path: home});
    ok("work folder: home refused", !bad.ok && bad.suggest, JSON.stringify(bad));
    const wsr = await api("workspace/set", {path: bad.suggest});
    ok("work folder set", wsr.ok && wsr.info.path, JSON.stringify(wsr));
    await loadDraw();
    ok("work folder shown", q("#wsBox code") && q("#wsBox code").textContent === wsr.info.path);
    let err = null; try { await api("runs/new", {parts: [home + "\\parts\\nope.txt"]}); } catch (e) { err = e.message; }
    ok("non-part refused", err && err.includes("SLDPRT"), err);
    PARTS = [home + "\\parts\\Fake_Part.SLDPRT"]; renderNew();
    const go = [...q("#newBox").querySelectorAll("button.primary")].find(b => b.textContent.includes("그리기 시작"));
    ok("start button enabled", go && !go.disabled);
    go.click();
    ok("run appears as running", await until(async () => (await api("runs")).runs.some(r => r.status === "running"), 20000));
    ok("progress card", await until(() => !q("#curCard").hidden && q("#curBox .steps")));
    const r1 = await (async () => { let r; await until(async () => { r = (await api("runs")).runs[0]; return r.status === "questions"; }, 40000); return r; })();
    ok("run ends with a question", r1 && r1.status === "questions" && r1.questions === 1, JSON.stringify(r1));
    ok("usage recorded", r1 && r1.usage && r1.usage.output_tokens === 500 && r1.rate && r1.rate.windows.five_hour.used === 0.12);
    await refreshRuns();
    const ans = [...q("#histBox").querySelectorAll("button")].find(b => b.textContent.includes("답하기"));
    ok("answer button", !!ans);
    ans.click();
    ok("question form", await until(() => q("#histBox .q input[type=radio]")));
    q("#histBox .q input[type=radio]").click();
    const det = q("#histBox details[data-keep]"); if (det) det.open = true;
    await refreshRuns(); await refreshRuns();
    ok("poll leaves the table alone", q("#histBox .q input[type=radio]").checked && (!det || q("#histBox details[data-keep]") === det));
    histSig = null; renderRuns();                                   // forced redraw: state must come back
    ok("redraw keeps the picked answer", q("#histBox .q input[type=radio]").checked);
    ok("redraw keeps details open", !det || q("#histBox details[data-keep]").open);
    const box = el("div", {}); document.body.append(box);
    const tall = () => el("pre", {"data-keep": "t", style: "height:50px;overflow:auto"}, Array.from({length: 60}, (_, i) => "line " + i).join("\n"));
    put(box, tall()); box.firstChild.scrollTop = 300;
    keepState(box, () => put(box, tall()));
    ok("redraw keeps the scroll position", Math.abs(box.firstChild.scrollTop - 300) < 2, box.firstChild.scrollTop);
    box.remove();
    [...q("#histBox").querySelectorAll("button")].find(b => b.textContent.includes("답 보내고")).click();
    ok("answer run queued", await until(async () => (await api("runs")).runs.some(r => r.kind === "answer"), 20000));
    ok("answer run done", await until(async () => { const r = (await api("runs")).runs.find(x => x.kind === "answer"); return r && r.status === "done"; }, 40000));
    const all = (await api("runs")).runs;
    const parent = all.find(r => r.id === r1.id), child = all.find(r => r.kind === "answer");
    ok("parent marked answered", parent.answered_by === child.id && parent.status === "questions");
    const dd = await api("run?id=" + encodeURIComponent(child.id));
    ok("answer carried", dd.answers.length === 1 && dd.answers[0].answer.includes("의도한 형상"), JSON.stringify(dd.answers));
    // GPT (fake codex): login shown, AI switch, the guard hook really runs, refused tool counted, plan usage, answer resumes the thread
    await loadDraw(true);
    ok("gpt: logged in", q('#agents [data-agent="gpt"]') && q('#agents [data-agent="gpt"]').textContent.includes("ChatGPT"), q("#agents").textContent);
    q('#newBox .seg button[data-agent="gpt"]').click();
    ok("gpt: model list", [...q("#runModel").options].map(o => o.textContent).join() === "GPT-Test", [...q("#runModel").options].map(o => o.textContent).join());
    ok("gpt: effort medium/high/extra high, extra high picked", [...q("#newBox").querySelectorAll("button[data-effort]")].map(b => b.textContent + (b.classList.contains("on") ? "*" : "")).join() === "medium,high,extra high*", [...q("#newBox").querySelectorAll("button[data-effort]")].map(b => b.textContent + (b.classList.contains("on") ? "*" : "")).join());
    q('#newBox .seg button[data-agent="claude"]').click();
    ok("claude: effort high/xhigh/max", [...q("#newBox").querySelectorAll("button[data-effort]")].map(b => b.textContent + (b.classList.contains("on") ? "*" : "")).join() === "high,xhigh*,max", [...q("#newBox").querySelectorAll("button[data-effort]")].map(b => b.textContent + (b.classList.contains("on") ? "*" : "")).join());
    q('#newBox .seg button[data-agent="gpt"]').click();
    PARTS = [home + "\\parts\\Fake_Part.SLDPRT"]; renderNew();
    [...q("#newBox").querySelectorAll("button.primary")].find(b => b.textContent.includes("그리기 시작")).click();
    let g1 = null;
    await until(async () => { g1 = (await api("runs")).runs.find(r => r.agent === "gpt"); return g1 && g1.status === "questions"; }, 40000);
    ok("gpt: run ends with a question", g1 && g1.status === "questions" && g1.questions === 1 && g1.model_label === "GPT-Test", JSON.stringify(g1));
    ok("gpt: guard ran (1 refused, nothing stopped)", g1 && g1.denied === 1 && !g1.error, g1 && (g1.denied + " " + g1.error));
    ok("gpt: usage + weekly limit", g1 && g1.usage && g1.usage.output_tokens === 700 && g1.usage.cache_read_input_tokens === 8000
       && g1.rate && g1.rate.windows.seven_day && g1.rate.windows.seven_day.used === 0.25, g1 && JSON.stringify([g1.usage, g1.rate]));
    const gd = await api("run?id=" + encodeURIComponent(g1.id));
    ok("gpt: steps and file edits seen", gd.steps.some(s => s.s === "조사") && gd.steps.some(s => s.s === "검사") && gd.activity.some(a => a.k === "file")
       && gd.checks && gd.checks.includes("MISMATCH 0"), JSON.stringify(gd.steps));
    await api("runs/answer", {id: g1.id, answers: [{id: "Q1", answer: "비워 둔다"}]});
    let g2 = null;
    await until(async () => { g2 = (await api("runs")).runs.find(r => r.agent === "gpt" && r.kind === "answer"); return g2 && g2.status === "done"; }, 40000);
    const g2d = g2 && await api("run?id=" + encodeURIComponent(g2.id));
    ok("gpt: answer run done in the same thread", g2 && g2.status === "done" && g2d.result_text.includes("가짜 GPT") && gd.session_id && g2d.session_id === gd.session_id,
       JSON.stringify([g2, gd.session_id, g2d && g2d.session_id]));
    // a hook that never runs must stop the run (Codex lets tools through when the hook fails)
    await api("runs/new", {parts: [home + "\\parts\\Fake_Part.SLDPRT"], agent: "gpt", note: "NOHOOK"});
    let g3 = null;
    await until(async () => { g3 = (await api("runs")).runs.find(r => r.agent === "gpt" && r.note === "NOHOOK"); return g3 && !["queued", "running"].includes(g3.status); }, 40000);
    ok("gpt: unguarded tool stops the run", g3 && g3.status === "failed" && String(g3.error).includes("안전"), JSON.stringify(g3));
    // a run that ends "successfully" without making a drawing (e.g. the model declines the part) must not show as done
    await api("runs/new", {parts: [home + "\\parts\\Fake_Part.SLDPRT"], agent: "gpt", note: "NODRAW"});
    let g4 = null;
    await until(async () => { g4 = (await api("runs")).runs.find(r => r.note === "NODRAW"); return g4 && !["queued", "running"].includes(g4.status); }, 40000);
    ok("no drawing is not 'done'", g4 && g4.status === "nodraw", JSON.stringify(g4));
    await refreshRuns();
    ok("no drawing shown with its pill", [...q("#histBox").querySelectorAll(".pill")].some(p => p.textContent.includes("도면 없이")));
    // the agent says it is done, but the drawing was never checked (no report.json): not 'done'
    await api("runs/new", {parts: [home + "\\parts\\Fake_Part.SLDPRT"], agent: "claude", note: "NOCHECK"});
    let g5 = null;
    await until(async () => { g5 = (await api("runs")).runs.find(r => r.note === "NOCHECK"); return g5 && !["queued", "running"].includes(g5.status); }, 40000);
    ok("unchecked drawing is not 'done'", g5 && g5.status === "issues" && String(g5.error).includes("검사"), JSON.stringify(g5));
    const d5 = await api("run?id=" + encodeURIComponent(g5.id));
    ok("run detail has step timing", Array.isArray(d5.timing) && d5.timing.length > 0 && d5.timing.every(t => t.sec >= 0), JSON.stringify(d5.timing));
    await refreshRuns();
    ok("unchecked shown with its pill and can be continued", [...q("#histBox").querySelectorAll(".pill")].some(p => p.textContent.includes("검사 미통과"))
       && [...q("#histBox").querySelectorAll("button")].some(b => b.textContent.includes("이어서")));
    // profile dialog
    q("#profileBtn").click();
    q("#pName").value = "시험 사용자"; q("#pDept").value = "시험팀";
    q("#pSave").click();
    ok("profile", await until(() => q("#profileTxt").textContent.includes("시험 사용자")));
  } catch (e) {
    errs.push("selftest: " + e);
  }
  ok("no page errors", !errs.length, errs.join(" | "));
  const pre = document.createElement("pre"); pre.id = "selftest"; pre.textContent = out.join("\n") + "\nSELFTEST-DONE";
  document.body.append(pre);
})();
