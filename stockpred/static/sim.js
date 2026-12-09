/* Simulation de trading — affichage du résumé produit par « python -m stockpred simulate ». */
(() => {
  "use strict";

  const LWC = window.LightweightCharts;
  const $ = (sel) => document.querySelector(sel);
  const STATIC = document.documentElement.dataset.mode === "static";

  // ---- formats -------------------------------------------------------------------
  const nfCache = new Map();
  function fmtNum(v, digits = 2) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (!nfCache.has(digits)) nfCache.set(digits, new Intl.NumberFormat("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits }));
    return nfCache.get(digits).format(v);
  }
  const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
  const fmtEur = (v, d = 2) => (v == null || !Number.isFinite(v) ? "—" : `${fmtNum(v, d)} €`);
  const fmtSignedEur = (v, d = 2) => (v == null || !Number.isFinite(v) ? "—" : `${sign(v)}${fmtNum(Math.abs(v), d)} €`);
  const fmtPct = (v, d = 2) => (v == null || !Number.isFinite(v) ? "—" : `${sign(v)}${fmtNum(Math.abs(v), d)} %`);
  const fmtShare = (v, d = 0) => (v == null || !Number.isFinite(v) ? "—" : `${fmtNum(v * 100, d)} %`);
  const dirClass = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
  const arrow = (v) => (v > 0 ? "▲" : v < 0 ? "▼" : "■");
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
      else node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children) if (c != null) node.append(c);
    return node;
  }
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  function dl(target, rows) {
    target.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
  }
  function emptyRow(tbody, cols, text) {
    tbody.replaceChildren(el("tr", {}, el("td", { colspan: String(cols), class: "empty", text })));
  }

  // ---- graphiques « IA vs référence » ---------------------------------------------------------
  function equityChart(containerSel, tipSel, legendSel, dateOnly) {
    const container = $(containerSel);
    const wrap = container.parentElement;
    const tip = $(tipSel);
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
      rightPriceScale: { scaleMargins: { top: 0.15, bottom: 0.1 } },
      timeScale: {
        timeVisible: !dateOnly, secondsVisible: false, fixLeftEdge: true, fixRightEdge: true,
        tickMarkFormatter: (t, type) => (type >= 3 ? F.time : F.dayMonth).format(new Date(t * 1000)),
      },
      crosshair: { mode: LWC.CrosshairMode.Normal, vertLine: { width: 1, style: LWC.LineStyle.Solid }, horzLine: { visible: false, labelVisible: false } },
      handleScroll: false, handleScale: false,
    });
    const common = {
      lineWidth: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerRadius: 4, crosshairMarkerBorderWidth: 2,
      priceFormat: { type: "custom", formatter: (p) => fmtEur(p), minMove: 0.01 },
    };
    const ia = chart.addSeries(LWC.LineSeries, common);
    const ref = chart.addSeries(LWC.LineSeries, common);
    let capitalLine = null, capital = null, iaData = [], refData = [];

    function theme() {
      const axis = css("--axis");
      chart.applyOptions({
        layout: { background: { type: "solid", color: css("--surface-1") }, textColor: css("--text-secondary"), fontFamily: css("--font"), fontSize: 12 },
        grid: { vertLines: { visible: false }, horzLines: { color: css("--grid") } },
        rightPriceScale: { borderColor: axis }, timeScale: { borderColor: axis },
        crosshair: { vertLine: { color: axis, labelBackgroundColor: css("--text-secondary") } },
      });
      const surface = css("--surface-1");
      ia.applyOptions({ color: css("--accent"), crosshairMarkerBackgroundColor: css("--accent"), crosshairMarkerBorderColor: surface });
      ref.applyOptions({ color: css("--text-secondary"), crosshairMarkerBackgroundColor: css("--text-secondary"), crosshairMarkerBorderColor: surface });
      if (capitalLine) capitalLine.applyOptions({ color: css("--axis") });
      legend();
    }

    function series(curve, idx) {
      const out = [];
      for (const p of curve) {
        const point = { time: p[0], value: p[idx] };
        if (out.length && out[out.length - 1].time >= point.time) out[out.length - 1] = point; else out.push(point);
      }
      return out;
    }

    function legend() {
      const box = $(legendSel);
      if (!box) return;
      const last = (d) => (d.length ? d[d.length - 1].value : null);
      box.replaceChildren(
        el("span", { class: "chip", role: "listitem" }, el("span", { class: "line-key", style: `background:${css("--accent")}`, "aria-hidden": "true" }),
          el("span", { text: "IA" }), el("span", { class: "chip-val", text: fmtEur(last(iaData)) })),
        el("span", { class: "chip", role: "listitem" }, el("span", { class: "line-key", style: `background:${css("--text-secondary")}`, "aria-hidden": "true" }),
          el("span", { text: "Référence" }), el("span", { class: "chip-val", text: fmtEur(last(refData)) })),
      );
    }

    function setData(curve, cap) {
      iaData = series(curve, 1);
      refData = series(curve, 2);
      const plot = iaData.length > 1;  // un point seul ne fait pas une courbe
      ia.setData(plot ? iaData : []);
      ref.setData(plot ? refData : []);
      if (cap !== capital) {
        if (capitalLine) ia.removePriceLine(capitalLine);
        capital = cap;
        capitalLine = ia.createPriceLine({ price: cap, color: css("--axis"), lineWidth: 1, lineStyle: LWC.LineStyle.Dashed, axisLabelVisible: false, title: "Mise de départ" });
      }
      requestAnimationFrame(() => chart.timeScale().fitContent());
      legend();
    }

    chart.timeScale().subscribeSizeChange(() => chart.timeScale().fitContent());
    chart.subscribeCrosshairMove((param) => {
      if (!param.point || param.time == null || param.point.x < 0) { tip.hidden = true; return; }
      const a = param.seriesData.get(ia), b = param.seriesData.get(ref);
      if (!a && !b) { tip.hidden = true; return; }
      const row = (color, value, name) => el("div", { class: "tt-row" },
        el("span", { class: "line-key", style: `background:${color}`, "aria-hidden": "true" }),
        el("span", { class: "tt-value", text: fmtEur(value) }),
        el("span", { class: "tt-name", text: name + (capital ? ` (${fmtPct((value / capital - 1) * 100)})` : "") }));
      tip.replaceChildren(el("div", { class: "tt-date", text: fmtTime(param.time) }));
      if (a) tip.append(row(css("--accent"), a.value, "IA"));
      if (b) tip.append(row(css("--text-secondary"), b.value, "Référence"));
      tip.hidden = false;
      const w = tip.offsetWidth, W = wrap.clientWidth;
      let x = param.point.x + 16;
      if (x + w > W - 70) x = param.point.x - w - 16;
      tip.style.left = `${Math.max(0, x)}px`;
    });
    wrap.addEventListener("mouseleave", () => { tip.hidden = true; });
    theme();
    return { setData, theme };
  }

  const curveChart = equityChart("#curve", "#curveTip", "#curveLegend", false);
  const btChart = equityChart("#btChart", "#btTip", "#btLegend", true);

  // ---- rendu ----------------------------------------------------------------------------------
  function renderStatus(s) {
    const box = $("#simStatus"), label = box.querySelector(".conn-label");
    const now = Date.now() / 1000;
    const day = Math.min(Math.floor((now - s.start) / 86400) + 1, Math.ceil(s.duration_days));
    let state = "poll", text;
    if (s.status === "finished") { state = "closed"; text = `Terminée le ${at(s.end, F.date)}`; }
    else if (now - s.generated_at < 45 * 60) { state = "live"; text = `En cours · jour ${day} sur ${s.duration_days}`; }
    else text = `En cours · mise à jour le ${at(s.generated_at)}`;
    box.dataset.state = state;
    label.textContent = text;
    box.title = `Dernière mise à jour : ${at(s.generated_at)}`;
    $("#subtitle").textContent = `Mise de départ ${fmtEur(s.capital, 0)} le ${at(s.start, F.day)} à ${at(s.start, F.time)} · `
      + (s.status === "finished" ? "simulation terminée" : `fin prévue le ${at(s.end, F.day)}`);
  }

  function tile(label, value, sub, cls) {
    return el("div", { class: "tile" },
      el("p", { class: "tile-label", text: label }),
      el("p", { class: `tile-value ${cls || ""}`, text: value }),
      sub ? el("p", { class: "tile-sub", text: sub }) : null);
  }

  function renderHero(s) {
    $("#equity").textContent = fmtEur(s.equity);
    const gain = s.equity - s.capital;
    const delta = $("#equityDelta");
    delta.className = `delta ${dirClass(gain)}`;
    delta.textContent = `${arrow(gain)} ${fmtSignedEur(gain)} (${fmtPct(s.return_pct)})`;
    const gap = s.return_pct - s.bench_return_pct;
    const vs = $("#vsBench");
    vs.replaceChildren(
      el("span", { class: dirClass(gap), text: `${arrow(gap)} ${sign(gap)}${fmtNum(Math.abs(gap), 2)} point${Math.abs(gap) >= 2 ? "s" : ""}` }),
      document.createTextNode(` ${gap >= 0 ? "devant" : "derrière"} la référence « acheter et conserver » (${fmtEur(s.benchmark_equity)}, ${fmtPct(s.bench_return_pct)})`),
    );
    const acc = s.accuracy || {};
    const invested = s.equity ? 1 - s.cash / s.equity : 0;
    $("#tiles").replaceChildren(
      tile("Référence", fmtEur(s.benchmark_equity), `${fmtPct(s.bench_return_pct)} · tout acheter au départ, à parts égales`),
      tile("Liquidités", fmtEur(s.cash), `${fmtShare(invested)} du portefeuille investi`),
      tile("Ordres passés", String(s.trades_count), `frais payés ${fmtEur(s.fees_paid)}`),
      tile("Prédictions justes", acc.rate == null ? "—" : fmtShare(acc.rate),
        acc.resolved ? `${acc.correct} sur ${acc.resolved} vérifiées · ${acc.pending} en attente` : `${acc.pending || 0} en attente de vérification`),
      tile("Décisions", String(s.decisions), s.status === "finished" ? "simulation terminée"
        : s.next_decision ? `prochaine vers ${at(s.next_decision, F.time)} (si un marché est ouvert)` : "à l'ouverture d'un marché"),
    );
  }

  function renderPositions(s) {
    const body = $("#positions");
    if (!s.positions.length) { emptyRow(body, 5, "Aucune position : tout le capital est en liquidités."); return; }
    body.replaceChildren(...s.positions.map((p) => el("tr", {},
      el("td", {}, el("span", { class: "cell-name", text: p.name }), el("span", { class: "cell-sub", text: `${p.symbol}${p.market_open ? "" : " · marché fermé"}` })),
      el("td", { text: fmtEur(p.value_eur) }),
      el("td", { class: dirClass(p.pnl_eur), text: `${fmtSignedEur(p.pnl_eur)} (${fmtPct(p.pnl_pct)})` }),
      el("td", { text: fmtShare(p.weight, 1) }),
      el("td", { text: `${fmtNum(p.price)} ${p.currency || ""}` }),
    )));
  }

  const SIGNAL = { achat: ["▲ Achat", "up"], vente: ["▼ Vente", "down"], neutre: ["■ Neutre", ""] };
  function renderPredictions(s) {
    const body = $("#predictions");
    const pr = s.predictions;
    if (!pr) {
      $("#predMeta").textContent = "";
      emptyRow(body, 4, "Pas encore de prédiction : la première sera faite à l'ouverture d'un marché.");
      return;
    }
    $("#predMeta").textContent = `Calculées le ${at(pr.t)} · probabilité que le cours soit plus haut dans ${pr.horizon_bars} heures de cotation (≈ une séance).`;
    const items = [...pr.items].sort((a, b) => (b.p_up ?? -1) - (a.p_up ?? -1));
    body.replaceChildren(...items.map((i) => {
      const [label, cls] = SIGNAL[i.signal] || ["—", ""];
      return el("tr", {},
        el("td", {}, el("span", { class: "cell-name", text: i.name }), el("span", { class: "cell-sub", text: i.symbol })),
        el("td", { text: i.p_up == null ? "—" : fmtShare(i.p_up, 1) }),
        el("td", { class: cls, text: label }),
        el("td", { class: "muted", text: i.market_open ? "ouvert" : "fermé" }));
    }));
  }

  function renderTrades(s) {
    const body = $("#trades");
    if (!s.trades.length) { emptyRow(body, 7, "Aucun ordre pour l'instant."); return; }
    body.replaceChildren(...s.trades.map((t) => el("tr", {},
      el("td", { text: at(t.t) }),
      el("td", { class: t.side === "buy" ? "up" : "down", text: t.side === "buy" ? "▲ Achat" : "▼ Vente" }),
      el("td", {}, el("span", { class: "cell-name", text: t.name }), el("span", { class: "cell-sub", text: t.symbol })),
      el("td", { text: fmtEur(t.value_eur) }),
      el("td", { text: `${fmtNum(t.price)} ${t.currency || ""}` }),
      el("td", { text: fmtEur(t.fee_eur) }),
      el("td", { class: "reason", text: t.reason }),
    )));
  }

  function renderModel(s) {
    const m = s.model, st = s.strategy;
    const test = m && m.test;
    dl($("#modelInfo"), m ? [
      ["Modèle", "Gradient boosting (scikit-learn)"],
      ["Ré-entraîné", `${at(m.trained_at)}, à chaque décision`],
      ["Exemples d'entraînement", `${fmtNum(m.rows, 0)} (${m.symbols} actifs, bougies horaires)`],
      ["Historique", `du ${at(m.first_bar, F.date)} au ${at(m.last_bar, F.date)}`],
      ["Indicateurs", `${m.features.length} : rendements passés, volatilité, RSI, moyennes mobiles, heure, jour`],
      ["Justesse hors échantillon", test ? `${fmtShare(test.accuracy, 1)} (« ça monte toujours » : ${fmtShare(test.up_rate, 1)})` : "—"],
      ["AUC hors échantillon", test && test.auc != null ? `${fmtNum(test.auc, 3)} (0,5 = hasard)` : "—"],
    ] : [["Modèle", "pas encore entraîné"]]);
    $("#rules").replaceChildren(
      el("li", { text: `Décision toutes les ${s.decision_minutes} min, uniquement sur les marchés ouverts.` }),
      el("li", { text: `Achat si la probabilité de hausse atteint ${fmtShare(st.enter)} : poids visé = (probabilité − 50 %) × ${fmtNum(st.scale, 0)}, au plus ${fmtShare(st.max_weight)} par actif.` }),
      el("li", { text: `Vente de toute la ligne si la probabilité passe sous ${fmtShare(st.exit)}, après au moins ${fmtNum(st.min_hold_hours, 0)} h de détention.` }),
      el("li", { text: `Pas d'ordre pour un écart inférieur à ${fmtShare(st.min_trade_pct)} du portefeuille ; frais de ${fmtShare(st.fee_rate, 1)} par ordre.` }),
      el("li", { text: "Ni vente à découvert ni effet de levier ; actifs hors euro convertis au taux du moment." }),
    );
  }

  function renderBacktest(s) {
    const bt = s.backtest;
    if (!bt) {
      $("#btMeta").textContent = "Le backtest sera calculé lors de la première décision.";
      dl($("#btInfo"), []);
      return;
    }
    $("#btMeta").textContent = `Du ${at(bt.period_start, F.date)} au ${at(bt.period_end, F.date)} : le modèle, entraîné uniquement sur les données antérieures `
      + `(${fmtNum(bt.train_rows, 0)} exemples), applique les mêmes règles et les mêmes frais. Taux de change figés. Recalculé chaque jour.`;
    btChart.setData(bt.curve, bt.capital);
    dl($("#btInfo"), [
      ["IA", `${fmtEur(bt.equity_final)} (${fmtPct(bt.return_pct)})`],
      ["Référence", `${fmtEur(bt.bench_final)} (${fmtPct(bt.bench_return_pct)})`],
      ["Pire baisse depuis un sommet", `IA ${fmtPct(bt.max_drawdown_pct, 1)} · référence ${fmtPct(bt.bench_max_drawdown_pct, 1)}`],
      ["Ordres", `${fmtNum(bt.trades, 0)} · frais ${fmtEur(bt.fees_eur)}`],
    ]);
  }

  function render(s) {
    $("#simMsg").hidden = true;
    $("#simBody").hidden = false;
    renderStatus(s);
    renderHero(s);
    $("#curveMsg").hidden = s.equity_curve.length > 1;
    $("#curveMsg").textContent = "La courbe apparaîtra après quelques mises à jour.";
    curveChart.setData(s.equity_curve, s.capital);
    renderPositions(s);
    renderPredictions(s);
    renderTrades(s);
    renderModel(s);
    renderBacktest(s);
    document.title = `IA ${fmtEur(s.equity)} (${fmtPct(s.return_pct)}) · Simulation de trading`;
  }

  function showMessage(text) {
    const box = $("#simStatus");
    box.dataset.state = "offline";
    box.querySelector(".conn-label").textContent = "Aucune donnée";
    $("#simMsg").textContent = text;
    $("#simMsg").hidden = false;
    $("#simBody").hidden = true;
  }

  let last = null;
  async function load() {
    try {
      const res = await fetch(`data/sim/summary.json?t=${Date.now()}`, { cache: "no-store" });
      if (res.status === 404) {
        showMessage(STATIC
          ? "La simulation n'a pas encore démarré : elle commencera au prochain passage du workflow GitHub Actions."
          : "Aucune simulation locale. Lancez « python -m stockpred simulate » pour exécuter une étape.");
        return;
      }
      if (!res.ok) throw new Error(`Erreur ${res.status}`);
      const s = await res.json();
      if (!last || s.generated_at !== last.generated_at) render(s);
      else renderStatus(s);
      last = s;
    } catch (_) {
      if (!last) showMessage("Impossible de charger la simulation.");
    }
  }

  // ---- thème --------------------------------------------------------------------------------
  const darkMQ = window.matchMedia("(prefers-color-scheme: dark)");
  const effectiveTheme = () => document.documentElement.dataset.theme || (darkMQ.matches ? "dark" : "light");
  const retheme = () => { curveChart.theme(); btChart.theme(); };
  $("#themeBtn").addEventListener("click", () => {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    retheme();
  });
  darkMQ.addEventListener("change", () => { if (!document.documentElement.dataset.theme) retheme(); });

  load();
  setInterval(() => { if (!document.hidden) load(); }, 60000);
})();
