/* Compétition de modèles : affichage du résumé produit par « python -m stockpred simulate ». */
(() => {
  "use strict";

  const LWC = window.LightweightCharts;
  const $ = (sel) => document.querySelector(sel);
  const STATIC = document.documentElement.dataset.mode === "static";
  const REF = "benchmark";
  const SUMMARY_VERSION = 2;  // format de summary.json lu par ce script

  // ---- formats -------------------------------------------------------------------
  const nfCache = new Map();
  function fmtNum(v, digits = 2) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (!nfCache.has(digits)) nfCache.set(digits, new Intl.NumberFormat("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits }));
    return nfCache.get(digits).format(v);
  }
  const ok = (v) => v != null && Number.isFinite(v);
  const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
  const fmtEur = (v, d = 2) => (ok(v) ? `${fmtNum(v, d)} €` : "—");
  const fmtSignedEur = (v, d = 2) => (ok(v) ? `${sign(v)}${fmtNum(Math.abs(v), d)} €` : "—");
  const fmtPct = (v, d = 2) => (ok(v) ? `${sign(v)}${fmtNum(Math.abs(v), d)} %` : "—");
  const fmtPts = (v, d = 2) => (ok(v) ? `${sign(v)}${fmtNum(Math.abs(v), d)} pt${Math.abs(v) >= 2 ? "s" : ""}` : "—");
  const fmtShare = (v, d = 0) => (ok(v) ? `${fmtNum(v * 100, d)} %` : "—");
  const dirClass = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
  const dtf = (o) => new Intl.DateTimeFormat("fr-FR", o);
  const F = {
    time: dtf({ hour: "2-digit", minute: "2-digit" }),
    dateTime: dtf({ day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }),
    fullTime: dtf({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
    day: dtf({ weekday: "long", day: "numeric", month: "long" }),
    date: dtf({ day: "2-digit", month: "2-digit", year: "numeric" }),
    dayMonth: dtf({ day: "numeric", month: "short" }),
  };
  const at = (t, f = F.dateTime) => (t ? f.format(new Date(t * 1000)) : "—");

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  }
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const text = (t) => document.createTextNode(t);
  function dl(target, rows) {
    target.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
  }
  function emptyRow(tbody, cols, msg) {
    tbody.replaceChildren(el("tr", {}, el("td", { colspan: String(cols), class: "empty", text: msg })));
  }

  // ---- couleurs : chaque modèle garde la sienne (ordre de la configuration), la référence est grise ----
  let slots = new Map();
  const colorOf = (id) => css(id === REF ? "--text-secondary" : `--series-${((slots.get(id) ?? 0) % 8) + 1}`);
  const key = (id) => el("span", { class: "line-key", style: `background:${colorOf(id)}`, "aria-hidden": "true" });

  // ---- graphique multi-courbes ------------------------------------------------------------
  function lineChart(containerSel, tipSel, legendSel, msgSel, { dateOnly, emptyText }) {
    const container = $(containerSel);
    const wrap = container.parentElement;
    const tip = $(tipSel), msg = $(msgSel);
    const fmtTime = (t) => (dateOnly ? F.date : F.fullTime).format(new Date(t * 1000));
    const chart = LWC.createChart(container, {
      autoSize: true,
      localization: {
        locale: "fr-FR",
        timeFormatter: fmtTime,
        tickmarksPriceFormatter: (prices) => {
          const step = prices.length > 1 ? Math.abs(prices[1] - prices[0]) : 1;
          const digits = step >= 1 ? 0 : step >= 0.1 ? 1 : 2;
          return prices.map((p) => fmtNum(p, digits));
        },
      },
      rightPriceScale: { scaleMargins: { top: 0.12, bottom: 0.08 } },
      timeScale: {
        timeVisible: !dateOnly, secondsVisible: false, fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: (t, type) => (type >= 3 ? F.time : F.dayMonth).format(new Date(t * 1000)),
      },
      crosshair: { mode: LWC.CrosshairMode.Normal, vertLine: { width: 1, style: LWC.LineStyle.Solid }, horzLine: { visible: false, labelVisible: false } },
      handleScroll: false, handleScale: false,
    });
    const options = {
      lineWidth: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerRadius: 4, crosshairMarkerBorderWidth: 2,
      priceFormat: { type: "custom", formatter: (p) => fmtEur(p), minMove: 0.01 },
    };
    const series = new Map();
    let lines = [], capital = null, capitalLine = null, highlighted = null;

    function styleLine(id) {
      const color = colorOf(id);
      series.get(id).applyOptions({
        color, lineWidth: id === highlighted ? 3 : 2,
        crosshairMarkerBackgroundColor: color, crosshairMarkerBorderColor: css("--surface-1"),
      });
    }

    function legend() {
      $(legendSel).replaceChildren(...lines.map((l) => el("span", { class: "chip", role: "listitem" }, key(l.id),
        el("span", { text: l.name }), el("span", { class: "chip-val", text: fmtEur(l.data.length ? l.data[l.data.length - 1].value : null) }))));
    }

    function theme() {
      const axis = css("--axis");
      chart.applyOptions({
        layout: { background: { type: "solid", color: css("--surface-1") }, textColor: css("--text-secondary"), fontFamily: css("--font"), fontSize: 12 },
        grid: { vertLines: { visible: false }, horzLines: { color: css("--grid") } },
        rightPriceScale: { borderColor: axis }, timeScale: { borderColor: axis },
        crosshair: { vertLine: { color: axis, labelBackgroundColor: css("--text-secondary") } },
      });
      for (const l of lines) styleLine(l.id);
      if (capitalLine) capitalLine.applyOptions({ color: axis });
      legend();
    }

    /** lines : [{id, name, data: [{time, value}]}] ; la référence (REF) porte la ligne de la mise de départ. */
    function setData(newLines, cap) {
      const ids = new Set(newLines.map((l) => l.id));
      for (const [id, s] of series) {
        if (ids.has(id)) continue;
        chart.removeSeries(s);
        series.delete(id);
        if (id === REF) { capitalLine = null; capital = null; }
      }
      lines = newLines;
      const plot = lines.some((l) => l.data.length > 1);  // un point seul ne fait pas une courbe
      for (const l of lines) {
        if (!series.has(l.id)) series.set(l.id, chart.addSeries(LWC.LineSeries, options));
        series.get(l.id).setData(plot ? l.data : []);
        styleLine(l.id);
      }
      const host = series.get(REF);
      if (host && cap !== capital) {
        if (capitalLine) host.removePriceLine(capitalLine);
        capital = cap;
        capitalLine = host.createPriceLine({ price: cap, color: css("--axis"), lineWidth: 1, lineStyle: LWC.LineStyle.Dashed, axisLabelVisible: false, title: "" });
      }
      msg.textContent = emptyText;
      msg.hidden = plot;
      requestAnimationFrame(() => chart.timeScale().fitContent());
      legend();
    }

    function highlight(id) {
      highlighted = id;
      for (const l of lines) styleLine(l.id);
    }

    chart.timeScale().subscribeSizeChange(() => chart.timeScale().fitContent());
    chart.subscribeCrosshairMove((param) => {
      if (!param.point || param.time == null || param.point.x < 0) { tip.hidden = true; return; }
      const rows = lines.map((l) => ({ l, d: param.seriesData.get(series.get(l.id)) }))
        .filter((r) => r.d && ok(r.d.value)).sort((a, b) => b.d.value - a.d.value);
      if (!rows.length) { tip.hidden = true; return; }
      tip.replaceChildren(el("div", { class: "tt-date", text: fmtTime(param.time) }), ...rows.map(({ l, d }) =>
        el("div", { class: "tt-row" }, key(l.id), el("span", { class: "tt-value", text: fmtEur(d.value) }),
          el("span", { class: "tt-name", text: l.name + (capital ? ` (${fmtPct((d.value / capital - 1) * 100)})` : "") }))));
      tip.hidden = false;
      const w = tip.offsetWidth, W = wrap.clientWidth;
      let x = param.point.x + 16;
      if (x + w > W - 70) x = param.point.x - w - 16;
      tip.style.left = `${Math.max(0, x)}px`;
    });
    wrap.addEventListener("mouseleave", () => { tip.hidden = true; });
    theme();
    return { setData, theme, highlight };
  }

  const curveChart = lineChart("#curve", "#curveTip", "#curveLegend", "#curveMsg",
    { dateOnly: false, emptyText: "Les courbes apparaîtront après quelques mises à jour." });
  const btChart = lineChart("#btChart", "#btTip", "#btLegend", "#btMsg",
    { dateOnly: true, emptyText: "Le backtest sera calculé lors de la première décision." });

  function toPoints(rows, idx) {
    const out = [];
    for (const r of rows) {
      if (!ok(r[idx])) continue;
      const point = { time: r[0], value: r[idx] };
      if (out.length && out[out.length - 1].time >= point.time) out[out.length - 1] = point; else out.push(point);
    }
    return out;
  }

  // ---- état de la page ---------------------------------------------------------------------------
  let last = null, renderedAt = null, selected = null;
  const byId = (s, id) => s.agents.find((a) => a.id === id);
  const ranked = (s) => [...s.agents].sort((a, b) => a.rank - b.rank);
  const invested = (equity, positions) => (equity ? positions.reduce((sum, p) => sum + p.value_eur, 0) / equity : null);

  function select(id, { scroll = false } = {}) {
    if (!last || !byId(last, id)) return;
    selected = id;
    if (location.hash.slice(1) !== id) history.replaceState(null, "", `#${id}`);
    renderDetail(last);
    renderBoardSelection();
    curveChart.highlight(id);
    btChart.highlight(id);
    if (scroll) $("#detail").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  // ---- rendu ----------------------------------------------------------------------------------
  function renderStatus(s) {
    const box = $("#simStatus"), label = box.querySelector(".conn-label");
    const now = Date.now() / 1000;
    const day = Math.max(1, Math.min(Math.floor((now - s.start) / 86400) + 1, Math.ceil(s.duration_days)));
    let state = "poll", msg;
    if (s.status === "finished") { state = "closed"; msg = `Terminée le ${at(s.end, F.date)}`; }
    else if (now - s.generated_at < 45 * 60) { state = "live"; msg = `En cours · jour ${day} sur ${s.duration_days}`; }
    else msg = `En cours · mise à jour le ${at(s.generated_at)}`;
    box.dataset.state = state;
    label.textContent = msg;
    box.title = `Dernière mise à jour : ${at(s.generated_at)}`;
    $("#subtitle").textContent = `${s.agents.length} modèles, ${fmtEur(s.capital, 0)} fictifs chacun, depuis le ${at(s.start, F.day)} à ${at(s.start, F.time)} · `
      + (s.status === "finished" ? "compétition terminée" : `fin prévue le ${at(s.end, F.day)}`);
    $("#boardMeta").textContent = `Mis à jour le ${at(s.generated_at)} · ${s.decisions} décision${s.decisions > 1 ? "s" : ""}`
      + (s.status !== "finished" && s.next_decision ? ` · prochaine vers ${at(s.next_decision, F.time)} si un marché est ouvert` : "");
  }

  function renderHeadline(s) {
    const box = $("#headline");
    const b = s.benchmark;
    if (!s.decisions) {
      box.textContent = `La compétition commence : premières décisions à l'ouverture d'un marché. Référence : ${fmtEur(b.equity)} (${fmtPct(b.return_pct)}).`;
      return;
    }
    const leader = ranked(s)[0];
    const ahead = s.agents.filter((a) => a.equity > b.equity).length;
    const who = ahead === 0 ? "Aucun modèle ne fait" : `${ahead} modèle${ahead > 1 ? "s" : ""} sur ${s.agents.length} ${ahead > 1 ? "font" : "fait"}`;
    box.replaceChildren(
      text(s.status === "finished" ? "Vainqueur : " : "En tête : "), key(leader.id), text(" "),
      el("strong", { text: leader.name }), text(`, ${fmtEur(leader.equity)} `),
      el("span", { class: dirClass(leader.return_pct), text: `(${fmtPct(leader.return_pct)})` }),
      text(`. ${who} mieux que la référence « acheter et conserver » (${fmtEur(b.equity)}, ${fmtPct(b.return_pct)}).`),
    );
  }

  function modelCell(id, name, sub) {
    return [key(id), el("span", {}, el("span", { class: "cell-name", text: name }), sub ? el("span", { class: "cell-sub", text: sub }) : null)];
  }

  function renderBoard(s) {
    const b = s.benchmark;
    const rows = [...s.agents, { id: REF, equity: b.equity }].sort((x, y) => y.equity - x.equity);
    $("#board").replaceChildren(...rows.map((r) => {
      if (r.id === REF) {
        return el("tr", { class: "ref-row" },
          el("td", { class: "muted", text: "—" }),
          el("td", {}, el("span", { class: "cell-model" }, ...modelCell(REF, "Référence", "tout acheter au départ, à parts égales"))),
          el("td", { text: fmtEur(b.equity) }),
          el("td", { class: dirClass(b.return_pct), text: fmtPct(b.return_pct) }),
          el("td", { class: "muted", text: "—" }),
          el("td", { text: fmtShare(invested(b.equity, b.positions)) }),
          el("td", { class: "muted", text: "—" }),
          el("td", { text: fmtEur(b.fees_paid) }),
          el("td", { class: "muted", text: "—" }));
      }
      const acc = r.accuracy || {};
      return el("tr", { "data-id": r.id },
        el("td", { class: "rank", text: String(r.rank) }),
        el("td", {}, el("button", { class: "cell-model link-btn", type: "button", title: "Voir le détail de ce modèle",
          onclick: () => select(r.id, { scroll: true }) }, ...modelCell(r.id, r.name, r.description))),
        el("td", { text: fmtEur(r.equity) }),
        el("td", { class: dirClass(r.return_pct), text: fmtPct(r.return_pct) }),
        el("td", { class: dirClass(r.vs_bench_pts), text: fmtPts(r.vs_bench_pts) }),
        el("td", { text: fmtShare(invested(r.equity, r.positions)) }),
        el("td", { text: String(r.trades_count) }),
        el("td", { text: fmtEur(r.fees_paid) }),
        el("td", { text: acc.rate == null ? (acc.pending ? "en attente" : "—") : `${fmtShare(acc.rate)} sur ${acc.resolved}` }));
    }));
    renderBoardSelection();
  }

  function renderBoardSelection() {
    for (const tr of document.querySelectorAll("#board tr[data-id]")) tr.classList.toggle("selected", tr.dataset.id === selected);
  }

  function renderCurve(s) {
    const name = (id) => (id === REF ? "Référence" : byId(s, id)?.name || id);
    const lines = s.curve_columns.slice(1).map((id, j) => ({ id, name: name(id), data: toPoints(s.equity_curve, j + 1) }));
    lines.push(lines.shift());  // la référence en fin de légende
    curveChart.setData(lines, s.capital);
  }

  // ---- détail d'un modèle ----------------------------------------------------------------------------
  function tile(label, value, sub, cls) {
    return el("div", { class: "tile" },
      el("p", { class: "tile-label", text: label }),
      el("p", { class: `tile-value ${cls || ""}`, text: value }),
      sub ? el("p", { class: "tile-sub", text: sub }) : null);
  }

  function renderTabs(s) {
    $("#agentTabs").replaceChildren(...s.agents.map((a) => el("button", {
      type: "button", role: "tab", "aria-selected": String(a.id === selected), onclick: () => select(a.id),
    }, key(a.id), el("span", { text: a.name }))));
  }

  function renderDetail(s) {
    const a = byId(s, selected);
    renderTabs(s);
    $("#agentDesc").textContent = `${a.description} Ré-entraîné à chaque décision${a.trained_at ? `, la dernière fois le ${at(a.trained_at)}` : ""}.`;
    const acc = a.accuracy || {};
    const bt = a.backtest;
    $("#agentTiles").replaceChildren(
      tile("Valeur", fmtEur(a.equity), `${fmtPct(a.return_pct)} · rang ${a.rank} sur ${s.agents.length}`),
      tile("Écart à la référence", fmtPts(a.vs_bench_pts), `référence ${fmtPct(s.benchmark.return_pct)}`, dirClass(a.vs_bench_pts)),
      tile("Liquidités", fmtEur(a.cash), `${fmtShare(invested(a.equity, a.positions))} du portefeuille investi`),
      tile("Ordres passés", String(a.trades_count), `frais payés ${fmtEur(a.fees_paid)}`),
      tile("Prédictions justes", acc.rate == null ? "—" : fmtShare(acc.rate),
        acc.resolved ? `${acc.correct} sur ${acc.resolved} vérifiées · ${acc.pending} en attente` : `${acc.pending || 0} en attente de vérification`),
      tile("Sur l'historique", bt ? fmtPct(bt.return_pct) : "—", bt ? `référence ${fmtPct(bt.bench_return_pct)}` : "backtest à venir",
        bt ? dirClass(bt.return_pct - bt.bench_return_pct) : ""),
    );
    renderPositions(a);
    renderPredictions(a);
    renderTrades(a);
  }

  function renderPositions(a) {
    const body = $("#positions");
    if (!a.positions.length) { emptyRow(body, 5, "Aucune position : tout le capital est en liquidités."); return; }
    body.replaceChildren(...a.positions.map((p) => el("tr", {},
      el("td", {}, el("span", { class: "cell-name", text: p.name }), el("span", { class: "cell-sub", text: `${p.symbol}${p.market_open ? "" : " · marché fermé"}` })),
      el("td", { text: fmtEur(p.value_eur) }),
      el("td", { class: dirClass(p.pnl_eur), text: `${fmtSignedEur(p.pnl_eur)} (${fmtPct(p.pnl_pct)})` }),
      el("td", { text: fmtShare(p.weight, 1) }),
      el("td", { text: `${fmtNum(p.price)} ${p.currency || ""}` }),
    )));
  }

  const SIGNAL = { achat: ["▲ Achat", "up"], vente: ["▼ Vente", "down"], neutre: ["■ Neutre", ""] };
  function renderPredictions(a) {
    const body = $("#predictions");
    const pr = a.predictions;
    if (!pr) {
      $("#predMeta").textContent = "";
      emptyRow(body, 4, "Pas encore de prédiction : la première sera faite à l'ouverture d'un marché.");
      return;
    }
    $("#predMeta").textContent = `Le ${at(pr.t)} : probabilité que le cours soit plus haut dans ${pr.horizon_bars} heures de cotation (≈ une séance).`;
    const items = [...pr.items].sort((x, y) => (y.p_up ?? -1) - (x.p_up ?? -1));
    body.replaceChildren(...items.map((i) => {
      const [label, cls] = SIGNAL[i.signal] || ["—", ""];
      return el("tr", {},
        el("td", {}, el("span", { class: "cell-name", text: i.name }), el("span", { class: "cell-sub", text: i.symbol })),
        el("td", { text: i.p_up == null ? "—" : fmtShare(i.p_up, 1) }),
        el("td", { class: cls, text: label }),
        el("td", { class: "muted", text: i.market_open ? "ouvert" : "fermé" }));
    }));
  }

  function renderTrades(a) {
    const body = $("#trades");
    if (!a.trades.length) { emptyRow(body, 7, "Aucun ordre pour l'instant."); return; }
    body.replaceChildren(...a.trades.map((t) => el("tr", {},
      el("td", { text: at(t.t) }),
      el("td", { class: t.side === "buy" ? "up" : "down", text: t.side === "buy" ? "▲ Achat" : "▼ Vente" }),
      el("td", {}, el("span", { class: "cell-name", text: t.name }), el("span", { class: "cell-sub", text: t.symbol })),
      el("td", { text: fmtEur(t.value_eur) }),
      el("td", { text: `${fmtNum(t.price)} ${t.currency || ""}` }),
      el("td", { text: fmtEur(t.fee_eur) }),
      el("td", { class: "reason", text: t.reason }),
    )));
  }

  // ---- backtest comparé ------------------------------------------------------------------------------
  function renderBacktest(s) {
    const withBt = s.agents.filter((a) => a.backtest);
    if (!withBt.length) {
      $("#btMeta").textContent = "";
      btChart.setData([{ id: REF, name: "Référence", data: [] }], s.capital);
      emptyRow($("#btTable"), 9, "Le backtest sera calculé lors de la première décision.");
      return;
    }
    const ref = withBt[0].backtest;
    $("#btMeta").textContent = `Du ${at(ref.period_start, F.date)} au ${at(ref.period_end, F.date)}, chaque modèle, entraîné uniquement sur les données `
      + `antérieures (${fmtNum(ref.train_rows, 0)} exemples), applique les mêmes règles et les mêmes frais. Taux de change figés ; recalculé chaque jour. `
      + `Parier toujours sur la hausse aurait donné ${fmtShare(ref.metrics.up_rate, 1)} de prédictions justes.`;
    const lines = withBt.map((a) => ({ id: a.id, name: a.name, data: toPoints(a.backtest.curve, 1) }));
    lines.push({ id: REF, name: "Référence", data: toPoints(ref.curve, 2) });
    btChart.setData(lines, ref.capital);

    const final = (r) => (r.a ? r.bt.equity_final : r.bt.bench_final);
    const rows = [...withBt.map((a) => ({ a, bt: a.backtest })), { a: null, bt: ref }].sort((x, y) => final(y) - final(x));
    const dash = () => el("td", { class: "muted", text: "—" });
    $("#btTable").replaceChildren(...rows.map(({ a, bt }) => {
      if (!a) {
        return el("tr", { class: "ref-row" },
          el("td", {}, el("span", { class: "cell-model" }, ...modelCell(REF, "Référence"))),
          el("td", { text: fmtEur(bt.bench_final) }),
          el("td", { class: dirClass(bt.bench_return_pct), text: fmtPct(bt.bench_return_pct) }),
          dash(), el("td", { text: fmtPct(bt.bench_max_drawdown_pct, 1) }), dash(), dash(), dash(), dash());
      }
      const m = bt.metrics;
      const gap = bt.return_pct - bt.bench_return_pct;
      return el("tr", {},
        el("td", {}, el("span", { class: "cell-model" }, ...modelCell(a.id, a.name))),
        el("td", { text: fmtEur(bt.equity_final) }),
        el("td", { class: dirClass(bt.return_pct), text: fmtPct(bt.return_pct) }),
        el("td", { class: dirClass(gap), text: fmtPts(gap) }),
        el("td", { text: fmtPct(bt.max_drawdown_pct, 1) }),
        el("td", { text: fmtNum(bt.trades, 0) }),
        el("td", { text: fmtEur(bt.fees_eur, 0) }),
        el("td", { text: fmtShare(m.accuracy, 1) }),
        el("td", { text: fmtNum(m.auc, 3) }));
    }));
  }

  function renderRules(s) {
    const st = s.strategy, d = s.data;
    $("#rules").replaceChildren(
      el("li", { text: `Chaque modèle reçoit ${fmtEur(s.capital, 0)} fictifs et gère son propre portefeuille. Tous voient les mêmes données et suivent les mêmes règles : seule la prédiction change.` }),
      el("li", { text: `Décision toutes les ${s.decision_minutes} min, uniquement sur les marchés ouverts.` }),
      el("li", { text: `Achat si la probabilité de hausse atteint ${fmtShare(st.enter)} : poids visé = (probabilité − 50 %) × ${fmtNum(st.scale, 0)}, au plus ${fmtShare(st.max_weight)} par actif.` }),
      el("li", { text: `Vente de toute la ligne si la probabilité passe sous ${fmtShare(st.exit)}, après au moins ${fmtNum(st.min_hold_hours, 0)} h de détention.` }),
      el("li", { text: `Pas d'ordre pour un écart inférieur à ${fmtShare(st.min_trade_pct)} du portefeuille ; frais de ${fmtShare(st.fee_rate, 1)} par ordre.` }),
      el("li", { text: "Ni vente à découvert ni effet de levier ; actifs hors euro convertis au taux du moment." }),
      el("li", { text: "La référence achète tous les actifs à parts égales au départ et n'y touche plus." }),
    );
    dl($("#dataInfo"), d ? [
      ["Question posée", `Le cours sera-t-il plus haut dans ${d.horizon_bars} heures de cotation ?`],
      ["Exemples d'entraînement", `${fmtNum(d.rows, 0)} (${d.symbols} actifs, bougies horaires)`],
      ["Historique", `du ${at(d.first_bar, F.date)} au ${at(d.last_bar, F.date)}`],
      ["Indicateurs", `${d.features.length} : rendements passés, volatilité, RSI, moyennes mobiles, heure, jour`],
      ["Actifs", s.universe.map((u) => u.name).join(", ")],
    ] : [["Données", "chargées à la première décision"]]);
  }

  function render(s) {
    slots = new Map(s.agents.map((a) => [a.id, a.slot]));
    if (!selected || !byId(s, selected)) {
      const fromHash = location.hash.slice(1);
      selected = byId(s, fromHash) ? fromHash : ranked(s)[0].id;
    }
    $("#simMsg").hidden = true;
    $("#simBody").hidden = false;
    renderStatus(s);
    renderHeadline(s);
    renderBoard(s);
    renderCurve(s);
    renderDetail(s);
    renderBacktest(s);
    renderRules(s);
    curveChart.highlight(selected);
    btChart.highlight(selected);
    const leader = ranked(s)[0];
    document.title = s.decisions ? `${leader.name} en tête (${fmtPct(leader.return_pct)}) · Compétition IA` : "Compétition de modèles d'IA";
  }

  function showMessage(msg) {
    const box = $("#simStatus");
    box.dataset.state = "offline";
    box.querySelector(".conn-label").textContent = "Aucune donnée";
    $("#simMsg").textContent = msg;
    $("#simMsg").hidden = false;
    $("#simBody").hidden = true;
  }

  async function load() {
    try {
      const res = await fetch(`data/sim/summary.json?t=${Date.now()}`, { cache: "no-store" });
      if (res.status === 404) {
        showMessage(STATIC
          ? "La compétition n'a pas encore démarré : elle commencera au prochain passage du workflow GitHub Actions."
          : "Aucune compétition locale. Lancez « python -m stockpred simulate » pour exécuter une étape.");
        return;
      }
      if (!res.ok) throw new Error(`Erreur ${res.status}`);
      const s = await res.json();
      if ((s.version || 0) > SUMMARY_VERSION) {  // la page en cache est plus ancienne que les données
        const flag = `sim-reload-${s.version}`;
        if (!sessionStorage.getItem(flag)) {
          sessionStorage.setItem(flag, "1");
          location.reload();
        } else {
          showMessage("Une nouvelle version de la page est en ligne : rechargez-la (Ctrl+F5).");
        }
        return;
      }
      if (s.version !== SUMMARY_VERSION || !Array.isArray(s.agents)) {  // résumé d'une version précédente
        showMessage("Nouvelle compétition en préparation : elle démarrera au prochain passage du workflow.");
        return;
      }
      last = s;
      if (s.generated_at !== renderedAt) { render(s); renderedAt = s.generated_at; } else renderStatus(s);
    } catch (_) {
      if (!last) showMessage("Impossible de charger la compétition.");
    }
  }

  // ---- thème --------------------------------------------------------------------------------
  const darkMQ = window.matchMedia("(prefers-color-scheme: dark)");
  const effectiveTheme = () => document.documentElement.dataset.theme || (darkMQ.matches ? "dark" : "light");
  const retheme = () => { curveChart.theme(); btChart.theme(); if (last) render(last); };  // les pastilles aussi
  $("#themeBtn").addEventListener("click", () => {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    retheme();
  });
  darkMQ.addEventListener("change", () => { if (!document.documentElement.dataset.theme) retheme(); });
  window.addEventListener("hashchange", () => select(location.hash.slice(1)));

  load();
  setInterval(() => { if (!document.hidden) load(); }, 60000);
})();
