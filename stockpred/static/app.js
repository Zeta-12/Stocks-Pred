/* Marchés en direct — interface (sans framework). */
(() => {
  "use strict";

  const LWC = window.LightweightCharts;
  const $ = (sel, el = document) => el.querySelector(sel);
  const MAX_COMPARE = 8;
  const DEFAULT_COMPARE = ["^FCHI", "^GDAXI", "^GSPC", "^N225"];
  const RANGE_LABEL = {
    "1d": "la séance", "5d": "5 jours", "1mo": "1 mois", "6mo": "6 mois",
    ytd: "depuis le 1er janvier", "1y": "1 an", "5y": "5 ans", max: "tout l'historique",
  };
  const INTERVAL_LABEL = { "1m": "1 min", "15m": "15 min", "60m": "1 h", "1d": "quotidien", "1wk": "hebdomadaire", "1mo": "mensuel" };
  const INTRADAY_SECS = { "1m": 60, "2m": 120, "5m": 300, "15m": 900, "30m": 1800, "60m": 3600, "90m": 5400, "1h": 3600 };
  const isIntraday = (iv) => iv in INTRADAY_SECS;

  // ---- état ------------------------------------------------------------------
  const state = {
    watchlist: [],
    quotes: {},
    status: {},
    selected: localStorage.getItem("sel"),
    range: localStorage.getItem("range") || "1d",
    view: localStorage.getItem("view") || "price",
    compare: readCompare(),
    hist: null,
    compareHist: new Map(),
    lastLoad: 0,
    wsOpen: false,
  };
  if (!(state.range in RANGE_LABEL)) state.range = "1d";
  if (!["price", "compare", "table"].includes(state.view)) state.view = "price";

  function readCompare() {
    try {
      const v = JSON.parse(localStorage.getItem("compare"));
      if (Array.isArray(v)) return v.filter((c) => c && typeof c.symbol === "string" && Number.isInteger(c.slot)).slice(0, MAX_COMPARE);
    } catch (_) { /* valeur absente ou invalide */ }
    return null;
  }
  const saveCompare = () => localStorage.setItem("compare", JSON.stringify(state.compare));

  // ---- formats ----------------------------------------------------------------
  const nfCache = new Map();
  function fmtNum(v, digits = 2) {
    if (v == null || !Number.isFinite(v)) return "—";
    if (!nfCache.has(digits)) nfCache.set(digits, new Intl.NumberFormat("fr-FR", { minimumFractionDigits: digits, maximumFractionDigits: digits }));
    return nfCache.get(digits).format(v);
  }
  const nfCompact = new Intl.NumberFormat("fr-FR", { notation: "compact", maximumFractionDigits: 1 });
  const fmtCompact = (v) => (v == null || !Number.isFinite(v) || v === 0 ? "—" : nfCompact.format(v));
  const sign = (v) => (v > 0 ? "+" : v < 0 ? "−" : "");
  const fmtSigned = (v, d = 2) => (v == null || !Number.isFinite(v) ? "—" : sign(v) + fmtNum(Math.abs(v), d));
  const fmtPct = (v, d = 2) => (v == null || !Number.isFinite(v) ? "—" : fmtSigned(v, d) + " %");
  const hintOf = (...objs) => {
    for (const o of objs) if (o && Number.isInteger(o.price_hint)) return Math.min(Math.max(o.price_hint, 0), 6);
    return 2;
  };
  const unitOf = (q) => (!q ? "" : q.type === "INDEX" ? "pts" : q.currency || "");
  const dirClass = (v) => (v > 0 ? "up" : v < 0 ? "down" : "");
  const arrow = (v) => (v > 0 ? "▲" : v < 0 ? "▼" : "■");

  const dtf = (opts) => new Intl.DateTimeFormat("fr-FR", opts);
  const F = {
    time: dtf({ hour: "2-digit", minute: "2-digit" }),
    timeSec: dtf({ hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    dayMonth: dtf({ day: "numeric", month: "short" }),
    fullTime: dtf({ weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }),
    dateTime: dtf({ day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }),
  };
  // Les bougies quotidiennes sont positionnées à minuit UTC de leur date de cotation.
  const U = {
    year: dtf({ year: "numeric", timeZone: "UTC" }),
    month: dtf({ month: "short", timeZone: "UTC" }),
    dayMonth: dtf({ day: "numeric", month: "short", timeZone: "UTC" }),
    full: dtf({ weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }),
    monthYear: dtf({ month: "long", year: "numeric", timeZone: "UTC" }),
    date: dtf({ day: "2-digit", month: "2-digit", year: "numeric", timeZone: "UTC" }),
  };
  let chartInterval = "1m";

  function fmtBarDate(t, iv = chartInterval) {
    const d = new Date(t * 1000);
    if (isIntraday(iv)) return F.fullTime.format(d);
    if (iv === "1wk") return "Semaine du " + U.full.format(d);
    if (iv === "1mo") return U.monthYear.format(d);
    return U.full.format(d);
  }
  function fmtTableDate(t, iv) {
    const d = new Date(t * 1000);
    if (isIntraday(iv)) return F.dateTime.format(d);
    if (iv === "1mo") return U.monthYear.format(d);
    return U.date.format(d);
  }
  function tickMark(t, type) {
    const d = new Date(t * 1000);
    const daily = !isIntraday(chartInterval);
    switch (type) {
      case 0: return U.year.format(d);
      case 1: return U.month.format(d);
      case 2: return (daily ? U : F).dayMonth.format(d);
      case 3: return F.time.format(d);
      default: return F.timeSec.format(d);
    }
  }
  function barTime(b, iv) {
    if (!isIntraday(iv) && b.d) {
      const [y, m, d] = b.d.split("-").map(Number);
      return Date.UTC(y, m - 1, d) / 1000;
    }
    return b.t;
  }
  function toSeriesData(bars, iv, map = (c) => c) {
    const out = [];
    for (const b of bars) {
      const time = barTime(b, iv);
      const value = map(b.c);
      if (!Number.isFinite(value)) continue;
      if (out.length && out[out.length - 1].time >= time) { out[out.length - 1] = { time, value }; continue; }
      out.push({ time, value });
    }
    return out;
  }
  function exchangeDateTs(epochSec, tz) {
    try {
      const s = new Intl.DateTimeFormat("en-CA", { timeZone: tz || "UTC", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(epochSec * 1000));
      const [y, m, d] = s.split("-").map(Number);
      return Date.UTC(y, m - 1, d) / 1000;
    } catch (_) { return null; }
  }

  // ---- utilitaires DOM / réseau -----------------------------------------------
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
  const svgEl = (tag, attrs = {}) => {
    const n = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    return n;
  };
  const enc = encodeURIComponent;
  // Version statique (GitHub Pages) : fichiers JSON générés par GitHub Actions à la place de l'API.
  const STATIC = document.documentElement.dataset.mode === "static";
  const safeName = (s) => s.replace(/[^A-Za-z0-9.\-]/g, "_"); // même règle que static_site.safe_name
  let generatedAt = null;
  const historyUrl = (sym, range) => (STATIC
    ? `data/history/${enc(safeName(sym))}/${range}.json?v=${Math.round(generatedAt || 0)}`
    : `/api/history/${enc(sym)}?range=${range}`);

  async function api(path, opts) {
    const res = await fetch(path, opts);
    let body = null;
    try { body = await res.json(); } catch (_) { /* corps vide ou page HTML */ }
    if (!res.ok) {
      const fallback = STATIC && res.status === 404 ? "pas encore de données publiées" : `Erreur ${res.status}`;
      throw new Error((body && body.detail) || fallback);
    }
    return body;
  }
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  function alpha(hex, a) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    if (!m) return hex;
    const n = parseInt(m[1], 16);
    return `rgba(${n >> 16}, ${(n >> 8) & 255}, ${n & 255}, ${a})`;
  }
  function flash(node, oldV, newV) {
    if (oldV == null || newV == null || oldV === newV) return;
    node.classList.remove("flash-up", "flash-down");
    void node.offsetWidth; // relance l'animation
    node.classList.add(newV > oldV ? "flash-up" : "flash-down");
  }

  // ---- graphique ----------------------------------------------------------------
  const chartWrap = $("#chartWrap");
  const tooltip = $("#tooltip");
  let chart = null;
  let chartMode = null;
  let mainSeries = null, padSeries = null, prevLine = null, refPrice = null, mainLast = null;
  let zeroSeries = null;
  let axisPct = false;
  const cmpSeries = new Map(); // symbole -> { series, base, data, interval }

  function chartTheme() {
    const axis = css("--axis");
    return {
      layout: { background: { type: "solid", color: css("--surface-1") }, textColor: css("--text-secondary"), fontFamily: css("--font"), fontSize: 12 },
      grid: { vertLines: { visible: false }, horzLines: { color: css("--grid") } },
      rightPriceScale: { borderColor: axis },
      timeScale: { borderColor: axis },
      crosshair: { vertLine: { color: axis, labelBackgroundColor: css("--text-secondary") } },
    };
  }

  // Graduations de l'axe : seulement les décimales utiles (8 800 plutôt que 8 800,00).
  function tickFormatter(prices) {
    let d = 0;
    const off = (p) => { const x = p * 10 ** d; return Math.abs(x - Math.round(x)) > 1e-6 * Math.max(1, Math.abs(x)); };
    while (d < 6 && prices.some(off)) d++;
    return prices.map((p) => (axisPct ? fmtPct(p, d) : fmtNum(p, d)));
  }

  // Cadrage : si le graphique n'a pas encore sa taille définitive au moment du rendu
  // (données arrivées très vite), on le recadre au redimensionnement qui suit.
  let lastFit = null, fitUntil = 0;
  function fitChart(fn) {
    lastFit = fn;
    fitUntil = Date.now() + 2000;
    fn();
  }

  function initChart() {
    chart = LWC.createChart($("#chart"), {
      autoSize: true,
      localization: { locale: "fr-FR", timeFormatter: (t) => fmtBarDate(t), tickmarksPriceFormatter: tickFormatter },
      rightPriceScale: { scaleMargins: { top: 0.12, bottom: 0.08 } },
      timeScale: { timeVisible: true, secondsVisible: false, tickMarkFormatter: tickMark, fixLeftEdge: true, fixRightEdge: true, lockVisibleTimeRangeOnResize: true },
      crosshair: {
        mode: LWC.CrosshairMode.Normal,
        vertLine: { width: 1, style: LWC.LineStyle.Solid },
        horzLine: { visible: false, labelVisible: false },
      },
    });
    chart.applyOptions(chartTheme());
    chart.subscribeCrosshairMove(onCrosshair);
    chart.timeScale().subscribeSizeChange(() => { if (lastFit && Date.now() < fitUntil) lastFit(); });
    chartWrap.addEventListener("mouseleave", () => { tooltip.hidden = true; });
  }

  function clearSeries() {
    for (const s of [mainSeries, padSeries, zeroSeries]) if (s) chart.removeSeries(s);
    for (const { series } of cmpSeries.values()) chart.removeSeries(series);
    cmpSeries.clear();
    mainSeries = padSeries = zeroSeries = prevLine = null;
    mainLast = null;
  }

  function mainColors() {
    const c = css("--series-1");
    return {
      lineColor: c, topColor: alpha(c, 0.14), bottomColor: alpha(c, 0.0),
      crosshairMarkerBackgroundColor: c, crosshairMarkerBorderColor: css("--surface-1"),
    };
  }

  function ensurePriceMode() {
    if (chartMode === "price") return;
    clearSeries();
    mainSeries = chart.addSeries(LWC.AreaSeries, {
      lineWidth: 2, priceLineVisible: false, lastValueVisible: true,
      crosshairMarkerRadius: 4, crosshairMarkerBorderWidth: 2,
      autoscaleInfoProvider: (original) => {
        const r = original();
        if (r && r.priceRange && refPrice != null) {
          r.priceRange.minValue = Math.min(r.priceRange.minValue, refPrice);
          r.priceRange.maxValue = Math.max(r.priceRange.maxValue, refPrice);
        }
        return r;
      },
      ...mainColors(),
    });
    // Série vide qui réserve l'espace jusqu'à la clôture de la séance (vue 1 J).
    padSeries = chart.addSeries(LWC.LineSeries, { color: "rgba(0,0,0,0)", lineVisible: false, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false });
    chartMode = "price";
    axisPct = false;
  }

  function ensureCompareMode() {
    if (chartMode === "compare") return;
    clearSeries();
    zeroSeries = chart.addSeries(LWC.LineSeries, {
      color: css("--axis"), lineWidth: 1, lastValueVisible: false, priceLineVisible: false, crosshairMarkerVisible: false,
      priceFormat: { type: "custom", formatter: (p) => fmtPct(p, 1), minMove: 0.01 },
    });
    chartMode = "compare";
    axisPct = true;
  }

  function applyChartTheme() {
    if (!chart) return;
    chart.applyOptions(chartTheme());
    if (mainSeries) mainSeries.applyOptions(mainColors());
    if (prevLine) prevLine.applyOptions({ color: css("--text-secondary") });
    if (zeroSeries) zeroSeries.applyOptions({ color: css("--axis") });
    for (const c of state.compare) {
      const e = cmpSeries.get(c.symbol);
      if (e) e.series.applyOptions(compareColors(c.slot));
    }
    renderLegend();
  }

  const slotColor = (slot) => css(`--series-${(slot % MAX_COMPARE) + 1}`);
  const compareColors = (slot) => ({ color: slotColor(slot), crosshairMarkerBackgroundColor: slotColor(slot), crosshairMarkerBorderColor: css("--surface-1") });

  function showMsg(text) { const m = $("#chartMsg"); m.textContent = text; m.hidden = !text; }

  // ---- vue « Cours » -------------------------------------------------------------
  let loadToken = 0;
  async function loadSelected() {
    const sym = state.selected;
    if (!sym) return;
    const token = ++loadToken;
    chartWrap.classList.add("loading");
    try {
      const h = await api(historyUrl(sym, state.range));
      if (token !== loadToken) return;
      state.hist = h;
      state.lastLoad = Date.now();
      showMsg("");
      if (state.view === "price") renderPrice();
      renderTable();
    } catch (err) {
      if (token !== loadToken) return;
      state.hist = null;
      if (state.view === "price") { ensurePriceMode(); mainSeries.setData([]); padSeries.setData([]); }
      renderTable();
      showMsg(`Historique indisponible pour ${sym} : ${err.message}`);
    } finally {
      if (token === loadToken) chartWrap.classList.remove("loading");
      renderRangePerf();
      renderDataInfo();
    }
  }

  function renderPrice() {
    const h = state.hist;
    if (!h || h.symbol !== state.selected) return;
    ensurePriceMode();
    const q = state.quotes[h.symbol];
    chartInterval = h.interval;
    chart.applyOptions({ timeScale: { timeVisible: isIntraday(h.interval) } });
    const digits = hintOf(h.meta, q);
    mainSeries.applyOptions({ priceFormat: { type: "custom", formatter: (p) => fmtNum(p, digits), minMove: Math.pow(10, -digits) } });
    const data = toSeriesData(h.bars, h.interval);
    mainSeries.setData(data);
    mainLast = data.length ? data[data.length - 1].time : null;

    if (prevLine) { mainSeries.removePriceLine(prevLine); prevLine = null; }
    refPrice = state.range === "1d" ? (h.meta.prev_close ?? (q && q.prev_close) ?? null) : null;
    if (refPrice != null) {
      prevLine = mainSeries.createPriceLine({
        price: refPrice, color: css("--text-secondary"), lineWidth: 1, lineStyle: LWC.LineStyle.Dashed,
        axisLabelVisible: true, title: "Clôture veille",
      });
    }
    const pad = [];
    if (state.range === "1d" && q && q.market_open && q.market_close && mainLast &&
        mainLast >= q.market_open && mainLast < q.market_close) {
      for (let t = mainLast + 60; t <= q.market_close; t += 60) pad.push({ time: t });
    }
    padSeries.setData(pad);
    // fitContent() ignore les points vides en fin d'axe : on fixe la plage logique explicitement.
    chart.timeScale().applyOptions({ fixRightEdge: pad.length === 0 });
    const total = data.length + pad.length;
    fitChart(() => {
      if (pad.length) chart.timeScale().setVisibleLogicalRange({ from: 0, to: total - 1 });
      else chart.timeScale().fitContent();
    });
    liveChartUpdate(h.symbol); // l'historique en cache peut retarder sur la dernière cotation
  }

  // ---- vue « Comparaison » -------------------------------------------------------
  async function loadCompare(only) {
    ensureCompareMode();
    const token = ++loadToken;
    const targets = only ? state.compare.filter((c) => c.symbol === only) : state.compare;
    chartWrap.classList.add("loading");
    const results = await Promise.allSettled(targets.map((c) => api(historyUrl(c.symbol, state.range))));
    if (token !== loadToken) return;
    chartWrap.classList.remove("loading");
    if (state.view !== "compare") return;
    if (!only) state.compareHist.clear();
    results.forEach((r, i) => {
      if (r.status === "fulfilled") state.compareHist.set(targets[i].symbol, r.value);
      else state.compareHist.delete(targets[i].symbol);
    });
    state.lastLoad = Date.now();
    renderCompare();
    renderDataInfo();
  }

  function compareBase(h) {
    if (state.range === "1d" && h.meta && h.meta.prev_close) return h.meta.prev_close;
    return h.bars.length ? h.bars[0].c : null;
  }

  function renderCompare() {
    ensureCompareMode();
    const wanted = new Set(state.compare.map((c) => c.symbol));
    for (const [sym, e] of cmpSeries) if (!wanted.has(sym)) { chart.removeSeries(e.series); cmpSeries.delete(sym); }
    let interval = null, tMin = Infinity, tMax = -Infinity;
    for (const c of state.compare) {
      let e = cmpSeries.get(c.symbol);
      if (!e) {
        e = {
          series: chart.addSeries(LWC.LineSeries, {
            lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
            crosshairMarkerRadius: 4, crosshairMarkerBorderWidth: 2,
            priceFormat: { type: "custom", formatter: (p) => fmtPct(p, 1), minMove: 0.01 },
          }),
          base: null, data: [], interval: null,
        };
        cmpSeries.set(c.symbol, e);
      }
      e.series.applyOptions(compareColors(c.slot));
      const h = state.compareHist.get(c.symbol);
      const base = h ? compareBase(h) : null;
      if (!h || !base) { e.series.setData([]); e.data = []; e.base = null; continue; }
      e.base = base;
      e.interval = h.interval;
      interval = interval || h.interval;
      e.data = toSeriesData(h.bars, h.interval, (c2) => (c2 / base - 1) * 100);
      e.series.setData(e.data);
      if (e.data.length) { tMin = Math.min(tMin, e.data[0].time); tMax = Math.max(tMax, e.data[e.data.length - 1].time); }
    }
    chartInterval = interval || chartInterval;
    chart.applyOptions({ timeScale: { timeVisible: isIntraday(chartInterval) } });
    zeroSeries.setData(Number.isFinite(tMin) && tMax > tMin ? [{ time: tMin, value: 0 }, { time: tMax, value: 0 }] : []);
    const anyData = [...cmpSeries.values()].some((e) => e.data.length);
    showMsg(state.compare.length === 0 ? "Ajoutez des symboles à comparer." : anyData ? "" : "Aucune donnée pour cette période.");
    chart.timeScale().applyOptions({ fixRightEdge: true });
    fitChart(() => chart.timeScale().fitContent());
    for (const c of state.compare) liveChartUpdate(c.symbol);
    renderLegend();
  }

  function lastValue(e) { return e && e.data.length ? e.data[e.data.length - 1].value : null; }

  function nameOf(sym) {
    const q = state.quotes[sym];
    const w = state.watchlist.find((x) => x.symbol === sym);
    return (w && w.name) || (q && (q.short_name || q.name)) || sym;
  }

  function renderLegend() {
    const legend = $("#legend");
    legend.replaceChildren();
    for (const c of state.compare) {
      const e = cmpSeries.get(c.symbol);
      legend.append(el("span", { class: "chip", role: "listitem" },
        el("span", { class: "line-key", style: `background:${slotColor(c.slot)}`, "aria-hidden": "true" }),
        el("span", { text: nameOf(c.symbol) }),
        el("span", { class: "chip-val", text: fmtPct(lastValue(e)) }),
        el("button", { type: "button", "aria-label": `Retirer ${nameOf(c.symbol)} de la comparaison`, text: "✕", onclick: () => removeCompare(c.symbol) }),
      ));
    }
    const sel = $("#compareAdd");
    sel.replaceChildren();
    const full = state.compare.length >= MAX_COMPARE;
    sel.append(el("option", { value: "", text: full ? `${MAX_COMPARE} séries au maximum` : "+ Ajouter…" }));
    const inSet = new Set(state.compare.map((c) => c.symbol));
    for (const w of state.watchlist) if (!inSet.has(w.symbol)) sel.append(el("option", { value: w.symbol, text: `${nameOf(w.symbol)} (${w.symbol})` }));
    sel.disabled = full || sel.options.length <= 1;
  }

  function addCompare(sym) {
    if (!sym || state.compare.length >= MAX_COMPARE || state.compare.some((c) => c.symbol === sym)) return;
    const used = new Set(state.compare.map((c) => c.slot));
    let slot = 0;
    while (used.has(slot)) slot++;
    state.compare.push({ symbol: sym, slot });
    saveCompare();
    loadCompare(sym);
  }
  function removeCompare(sym) {
    state.compare = state.compare.filter((c) => c.symbol !== sym);
    state.compareHist.delete(sym);
    saveCompare();
    renderCompare();
  }

  // ---- infobulle ------------------------------------------------------------------
  function asOf(data, t) {
    let lo = 0, hi = data.length - 1, ans = null;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (data[mid].time <= t) { ans = data[mid]; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
  }

  function onCrosshair(param) {
    if (!param.point || param.time == null || param.point.x < 0 || param.point.y < 0) { tooltip.hidden = true; return; }
    tooltip.replaceChildren(el("div", { class: "tt-date", text: fmtBarDate(param.time) }));
    if (chartMode === "price") {
      const d = mainSeries && param.seriesData.get(mainSeries);
      if (!d || d.value == null || !state.hist) { tooltip.hidden = true; return; }
      const q = state.quotes[state.hist.symbol];
      const digits = hintOf(state.hist.meta, q);
      const ref = refPrice ?? (state.hist.bars.length ? state.hist.bars[0].c : null);
      tooltip.append(el("div", { class: "tt-value", text: `${fmtNum(d.value, digits)} ${unitOf(q || state.hist.meta)}` }));
      if (ref) {
        const pct = (d.value / ref - 1) * 100;
        tooltip.append(el("div", { class: "tt-sub", text: `${arrow(pct)} ${fmtPct(pct)} ${refPrice != null ? "vs clôture veille" : "depuis le début"}` }));
      }
    } else {
      let rows = 0;
      for (const c of state.compare) {
        const e = cmpSeries.get(c.symbol);
        if (!e || !e.data.length) continue;
        const p = asOf(e.data, param.time);
        tooltip.append(el("div", { class: "tt-row" },
          el("span", { class: "line-key", style: `background:${slotColor(c.slot)}`, "aria-hidden": "true" }),
          el("span", { class: "tt-value", text: p ? fmtPct(p.value) : "—" }),
          el("span", { class: "tt-name", text: nameOf(c.symbol) }),
        ));
        rows++;
      }
      if (!rows) { tooltip.hidden = true; return; }
    }
    tooltip.hidden = false;
    const w = tooltip.offsetWidth, W = chartWrap.clientWidth;
    let x = param.point.x + 16;
    if (x + w > W - 60) x = param.point.x - w - 16;
    tooltip.style.left = `${Math.max(0, x)}px`;
  }

  // ---- mises à jour en direct du graphique ---------------------------------------
  function liveTime(q, iv) {
    if (!q.market_time) return null;
    if (isIntraday(iv)) { const s = INTRADAY_SECS[iv]; return Math.floor(q.market_time / s) * s; }
    if (iv === "1d") return exchangeDateTs(q.market_time, q.timezone);
    return null; // bougies hebdo / mensuelles : rafraîchies par rechargement
  }

  function liveChartUpdate(sym) {
    const q = state.quotes[sym];
    if (!q || q.price == null) return;
    if (chartMode === "price" && state.view === "price" && state.hist && state.hist.symbol === sym && mainLast != null) {
      const t = liveTime(q, state.hist.interval);
      if (t != null && t >= mainLast && (state.range === "1d" || t - mainLast < 7 * 86400)) {
        try { mainSeries.update({ time: t, value: q.price }); mainLast = t; } catch (_) { /* point plus ancien */ }
      }
    }
    if (chartMode === "compare") {
      const e = cmpSeries.get(sym);
      if (e && e.base && e.data.length) {
        const t = liveTime(q, e.interval);
        const last = e.data[e.data.length - 1].time;
        if (t != null && t >= last) {
          const point = { time: t, value: (q.price / e.base - 1) * 100 };
          try {
            e.series.update(point);
            if (t === last) e.data[e.data.length - 1] = point; else e.data.push(point);
            renderLegend();
          } catch (_) { /* point plus ancien */ }
        }
      }
    }
  }

  // ---- cartes de la liste de suivi --------------------------------------------------
  const cardEls = new Map();

  function renderCards() {
    const box = $("#cards");
    box.replaceChildren();
    cardEls.clear();
    for (const w of state.watchlist) {
      const els = {
        name: el("span", { class: "card-name" }),
        sym: el("span", { class: "card-sym" }),
        price: el("span", { class: "card-price" }),
        delta: el("span", { class: "card-delta" }),
        spark: svgEl("svg", { class: "card-spark", viewBox: "0 0 100 28", preserveAspectRatio: "none", "aria-hidden": "true" }),
      };
      const main = el("button", { type: "button", class: "card-main", onclick: () => select(w.symbol) },
        els.name, els.sym, els.price, els.delta, els.spark);
      const remove = el("button", {
        type: "button", class: "card-remove", "aria-label": `Retirer ${w.name || w.symbol} de la liste`, title: "Retirer",
        text: "✕", onclick: () => removeSymbol(w.symbol),
      });
      els.root = el("div", { class: "card", "aria-current": String(w.symbol === state.selected) }, main, remove);
      els.main = main;
      cardEls.set(w.symbol, els);
      box.append(els.root);
      updateCard(w.symbol);
    }
    box.append(el("button", { type: "button", class: "card-add", onclick: openAddDialog, text: "+ Ajouter un symbole" }));
  }

  function updateCard(sym, oldPrice) {
    const els = cardEls.get(sym);
    if (!els) return;
    const q = state.quotes[sym];
    const w = state.watchlist.find((x) => x.symbol === sym) || {};
    els.name.textContent = w.name || (q && q.short_name) || sym;
    els.sym.textContent = [sym, q && q.exchange].filter(Boolean).join(" · ");
    if (!q) { els.price.textContent = "…"; els.delta.textContent = ""; return; }
    els.price.textContent = fmtNum(q.price, hintOf(q));
    els.delta.className = `card-delta ${dirClass(q.change_pct)}`;
    els.delta.textContent = `${arrow(q.change_pct)} ${fmtPct(q.change_pct)}`;
    els.main.setAttribute("aria-label", `${els.name.textContent}, ${fmtNum(q.price, hintOf(q))} ${unitOf(q)}, ${fmtPct(q.change_pct)} sur la séance`);
    flash(els.price, oldPrice, q.price);
    drawSpark(els.spark, q);
  }

  function drawSpark(svg, q) {
    svg.replaceChildren();
    const pts = (q.spark || []).filter((p) => Number.isFinite(p[1]));
    if (pts.length < 2) return;
    const vals = pts.map((p) => p[1]);
    if (q.prev_close) vals.push(q.prev_close);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    if (hi === lo) { hi += 1; lo -= 1; }
    const t0 = pts[0][0], tLast = pts[pts.length - 1][0];
    // En séance, l'axe va jusqu'à la clôture : la courbe progresse au fil de la journée.
    const inSession = q.market_open && q.market_close && tLast >= q.market_open && tLast < q.market_close;
    const t1 = inSession ? q.market_close : tLast;
    const x = (t) => ((t - t0) / (t1 - t0 || 1)) * 100;
    const y = (v) => 26 - ((v - lo) / (hi - lo)) * 24;
    if (q.prev_close) {
      const yy = y(q.prev_close).toFixed(2);
      svg.append(svgEl("line", { x1: 0, x2: 100, y1: yy, y2: yy, class: "spark-ref", "vector-effect": "non-scaling-stroke" }));
    }
    svg.append(svgEl("polyline", {
      points: pts.map((p) => `${x(p[0]).toFixed(2)},${y(p[1]).toFixed(2)}`).join(" "),
      class: "spark-line", "vector-effect": "non-scaling-stroke",
    }));
  }

  // ---- en-tête du symbole sélectionné + panneau latéral -----------------------------
  function marketStateText(q) {
    if (!q) return { state: "unknown", text: "" };
    const now = Date.now() / 1000;
    const open = q.market_open && q.market_close && now >= q.market_open && now < q.market_close;
    if (!open) return { state: "closed", text: "Marché fermé" };
    const lagMin = q.market_time ? Math.round((now - q.market_time) / 60) : 0;
    return { state: "open", text: lagMin >= 5 && lagMin < 60 ? `Marché ouvert · différé ~${lagMin} min` : "Marché ouvert" };
  }

  function renderHeader(oldPrice) {
    const sym = state.selected;
    const q = state.quotes[sym];
    $("#selName").textContent = sym ? (q && q.name) || nameOf(sym) : "—";
    $("#selMeta").textContent = sym ? [sym, q && q.exchange, q && q.type === "INDEX" ? "Indice" : null].filter(Boolean).join(" · ") : "";
    const price = $("#selPrice");
    price.textContent = q ? fmtNum(q.price, hintOf(q)) : "—";
    flash(price, oldPrice, q && q.price);
    $("#selUnit").textContent = unitOf(q);
    const delta = $("#selDelta");
    delta.className = `delta ${q ? dirClass(q.change) : ""}`;
    delta.textContent = q && q.change != null ? `${arrow(q.change)} ${fmtSigned(q.change, hintOf(q))} (${fmtPct(q.change_pct)})` : "";
    const st = marketStateText(q);
    const stEl = $("#selState");
    stEl.dataset.state = st.state;
    stEl.replaceChildren(el("span", { class: "state-dot", "aria-hidden": "true" }), el("span", { text: st.text }));
    document.title = q ? `${nameOf(sym)} ${fmtNum(q.price, hintOf(q))} (${fmtPct(q.change_pct)}) · Marchés en direct` : "Marchés en direct · Stocks Pred";
    $("#csvLink").href = sym && !STATIC ? `/api/export/${enc(sym)}?range=${state.range}` : "#";
  }

  function renderRangePerf() {
    const p = $("#rangePerf");
    const h = state.hist, q = state.quotes[state.selected];
    if (state.view === "compare") { p.textContent = ""; return; }
    if (!h || h.symbol !== state.selected || !h.bars.length) { p.textContent = ""; return; }
    const digits = hintOf(h.meta, q);
    if (state.range === "1d") {
      const lo = q && q.day_low, hi = q && q.day_high;
      p.textContent = lo != null && hi != null ? `Amplitude de la séance : ${fmtNum(lo, digits)} – ${fmtNum(hi, digits)}` : "";
      return;
    }
    const first = h.bars[0].c;
    const last = q && q.price != null ? q.price : h.bars[h.bars.length - 1].c;
    const pct = (last / first - 1) * 100;
    p.textContent = `Sur ${RANGE_LABEL[state.range]} : ${arrow(pct)} ${fmtPct(pct)} (${fmtNum(first, digits)} → ${fmtNum(last, digits)})`;
  }

  function dl(target, rows) {
    target.replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
  }

  function renderStats() {
    const q = state.quotes[state.selected];
    const d = hintOf(q);
    if (!q) { dl($("#stats"), [["Cotation", "en attente…"]]); return; }
    const isIndex = q.type === "INDEX";
    dl($("#stats"), [
      ["Ouverture", fmtNum(q.open, d)],
      ["Plus haut", fmtNum(q.day_high, d)],
      ["Plus bas", fmtNum(q.day_low, d)],
      ["Clôture veille", fmtNum(q.prev_close, d)],
      ["Plus haut 52 sem.", fmtNum(q.year_high, d)],
      ["Plus bas 52 sem.", fmtNum(q.year_low, d)],
      ["Volume", isIndex ? "—" : fmtCompact(q.volume)],
      ["Place", q.exchange || "—"],
      ["Devise", q.currency || "—"],
      ["Dernier cours", q.market_time ? F.dateTime.format(new Date(q.market_time * 1000)) : "—"],
      ["Mise à jour", q.source === "stream" ? "flux temps réel" : "polling"],
    ]);
  }

  function renderDataInfo() {
    const rows = [["Période", `${RANGE_LABEL[state.range]}`]];
    if (state.view === "compare") {
      rows.push(["Séries comparées", String(state.compare.length)]);
      const iv = [...cmpSeries.values()].find((e) => e.interval);
      if (iv) rows.push(["Granularité", INTERVAL_LABEL[iv.interval] || iv.interval]);
    } else if (state.hist && state.hist.symbol === state.selected) {
      const h = state.hist;
      rows.push(["Granularité", INTERVAL_LABEL[h.interval] || h.interval]);
      rows.push(["Points", fmtNum(h.bars.length, 0)]);
      rows.push(["Source", h.stale ? "cache (Yahoo injoignable)" : STATIC ? "Yahoo Finance via GitHub Actions" : h.source === "cache" ? "cache local" : "Yahoo Finance"]);
      if (h.fetched_at) rows.push(["Téléchargé à", F.timeSec.format(new Date(h.fetched_at * 1000))]);
    }
    const s = state.status;
    if (s.last_poll) rows.push(STATIC ? ["Page générée", F.dateTime.format(new Date(s.last_poll * 1000))] : ["Dernier polling", F.timeSec.format(new Date(s.last_poll * 1000))]);
    const errs = s.errors ? Object.keys(s.errors) : [];
    if (errs.length) rows.push(["Indisponibles", errs.join(", ")]);
    dl($("#dataInfo"), rows);
  }

  // ---- vue « Tableau » ---------------------------------------------------------------
  function renderTable() {
    const body = $("#tableBody");
    const h = state.hist;
    if (!h || h.symbol !== state.selected) { body.replaceChildren(); return; }
    const q = state.quotes[h.symbol];
    const d = hintOf(h.meta, q);
    const isIndex = (h.meta.type || (q && q.type)) === "INDEX";
    $("#tableCaption").textContent = `Historique ${h.symbol}, ${RANGE_LABEL[state.range]}, ${INTERVAL_LABEL[h.interval] || h.interval}`;
    const frag = document.createDocumentFragment();
    for (let i = h.bars.length - 1; i >= 0; i--) {
      const b = h.bars[i];
      const prev = i > 0 ? h.bars[i - 1].c : null;
      const pct = prev ? (b.c / prev - 1) * 100 : null;
      frag.append(el("tr", {},
        el("td", { text: fmtTableDate(barTime(b, h.interval), h.interval) }),
        el("td", { text: fmtNum(b.o, d) }),
        el("td", { text: fmtNum(b.h, d) }),
        el("td", { text: fmtNum(b.l, d) }),
        el("td", { text: fmtNum(b.c, d) }),
        el("td", { class: dirClass(pct), text: pct == null ? "—" : fmtPct(pct) }),
        el("td", { text: isIndex ? "—" : fmtCompact(b.v) }),
      ));
    }
    body.replaceChildren(frag);
  }

  // ---- navigation -------------------------------------------------------------------------
  function select(sym) {
    if (!sym) return;
    const changed = sym !== state.selected;
    state.selected = sym;
    localStorage.setItem("sel", sym);
    for (const [s, els] of cardEls) els.root.setAttribute("aria-current", String(s === sym));
    renderHeader();
    renderStats();
    if (changed || !state.hist) {
      if (state.view === "compare") { renderRangePerf(); renderDataInfo(); }
      else loadSelected();
    }
  }

  function setView(view) {
    state.view = view;
    localStorage.setItem("view", view);
    for (const b of document.querySelectorAll("#views button")) b.setAttribute("aria-selected", String(b.dataset.view === view));
    $("#compareBar").hidden = view !== "compare";
    chartWrap.hidden = view === "table";
    $("#tableWrap").hidden = view !== "table";
    tooltip.hidden = true;
    reload();
  }

  function setRange(range) {
    state.range = range;
    localStorage.setItem("range", range);
    for (const b of document.querySelectorAll("#ranges button")) b.setAttribute("aria-checked", String(b.dataset.range === range));
    renderHeader();
    reload();
  }

  function reload() {
    if (state.view === "compare") { renderRangePerf(); loadCompare(); }
    else {
      const fresh = state.hist && state.hist.symbol === state.selected && state.hist.range === state.range;
      if (fresh) {
        chartWrap.classList.remove("loading");
        if (state.view === "price") renderPrice();
        renderTable(); renderRangePerf(); renderDataInfo();
        if (Date.now() - state.lastLoad > 60000) loadSelected();
      } else loadSelected();
    }
  }

  // ---- liste de suivi : ajout / retrait ---------------------------------------------------
  async function removeSymbol(sym) {
    try {
      await api(`/api/watchlist/${enc(sym)}`, { method: "DELETE" });
    } catch (err) { alert(err.message); return; }
    applyWatchlist(state.watchlist.filter((w) => w.symbol !== sym));
  }

  function applyWatchlist(list) {
    state.watchlist = list;
    const symbols = new Set(list.map((w) => w.symbol));
    const before = state.compare.length;
    state.compare = state.compare.filter((c) => symbols.has(c.symbol));
    if (state.compare.length !== before) { saveCompare(); if (state.view === "compare") renderCompare(); }
    renderCards();
    renderLegend();
    if (!state.selected || !symbols.has(state.selected)) select(list.length ? list[0].symbol : null);
  }

  const dialog = $("#addDialog");
  const searchInput = $("#searchInput");
  const searchMsg = $("#searchMsg");
  const searchResults = $("#searchResults");
  let searchTimer = null, searchToken = 0;

  function openAddDialog() {
    searchInput.value = "";
    searchMsg.textContent = "";
    searchResults.replaceChildren();
    dialog.showModal();
    searchInput.focus();
  }

  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = searchInput.value.trim();
    if (!q) { searchResults.replaceChildren(); searchMsg.textContent = ""; return; }
    searchTimer = setTimeout(() => runSearch(q), 250);
  });
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      const first = searchResults.querySelector("button");
      if (first) first.click(); else if (searchInput.value.trim()) addSymbol(searchInput.value.trim());
    }
  });

  async function runSearch(q) {
    const token = ++searchToken;
    searchMsg.textContent = "Recherche…";
    try {
      const { results } = await api(`/api/search?q=${enc(q)}`);
      if (token !== searchToken) return;
      searchResults.replaceChildren(...results.map((r) => el("li", {},
        el("button", { type: "button", onclick: () => addSymbol(r.symbol) },
          el("span", { class: "sr-sym", text: r.symbol }),
          el("span", { class: "sr-name", text: r.name }),
          el("span", { class: "sr-meta", text: [r.exchange, r.type].filter(Boolean).join(" · ") }),
        ))));
      searchMsg.textContent = results.length ? `${results.length} résultat(s) — Entrée pour ajouter le premier.` : "Aucun résultat. Entrée pour essayer le symbole tel quel.";
    } catch (err) {
      if (token === searchToken) searchMsg.textContent = err.message;
    }
  }

  async function addSymbol(sym) {
    searchMsg.textContent = `Ajout de ${sym}…`;
    try {
      const res = await api("/api/watchlist", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ symbol: sym }) });
      if (res.quote) state.quotes[res.symbol] = res.quote;
      if (!state.watchlist.some((w) => w.symbol === res.symbol)) {
        applyWatchlist([...state.watchlist, { symbol: res.symbol, name: res.quote && res.quote.short_name, position: state.watchlist.length }]);
      }
      dialog.close();
      select(res.symbol);
    } catch (err) {
      searchMsg.textContent = err.message;
    }
  }

  // ---- temps réel (WebSocket) -------------------------------------------------------------
  let ws = null, wsDelay = 1000;

  function renderConn() {
    const box = $("#conn"), label = $(".conn-label", box);
    if (STATIC) {
      const gen = state.status.last_poll;
      const sameDay = gen && new Date(gen * 1000).toDateString() === new Date().toDateString();
      box.dataset.state = state.wsOpen ? "poll" : "offline";
      label.textContent = !state.wsOpen ? "Données injoignables"
        : !gen ? "Chargement…"
        : `Mis à jour ${sameDay ? "à " + F.time.format(new Date(gen * 1000)) : "le " + F.dateTime.format(new Date(gen * 1000))}`;
      box.title = gen ? `Page générée par GitHub Actions, rafraîchie toutes les ~${Math.round((state.status.poll_interval || 900) / 60)} min pendant les séances` : "";
      return;
    }
    let st = "offline", text = "Hors ligne — reconnexion…";
    if (state.wsOpen) {
      if (state.status.stream === "connected") { st = "live"; text = "Temps réel"; }
      else { st = "poll"; text = `Actualisation toutes les ${Math.round(state.status.poll_interval || 30)} s`; }
    }
    box.dataset.state = st;
    label.textContent = text;
    box.title = state.status.last_poll ? `Dernier polling : ${F.timeSec.format(new Date(state.status.last_poll * 1000))}` : "";
  }

  function connect() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/ws`);
    ws.onopen = () => { state.wsOpen = true; wsDelay = 1000; renderConn(); };
    ws.onclose = () => {
      state.wsOpen = false;
      renderConn();
      setTimeout(connect, wsDelay);
      wsDelay = Math.min(wsDelay * 2, 30000);
    };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch (_) { return; }
      handleMessage(msg);
    };
  }

  function handleMessage(msg) {
    switch (msg.type) {
      case "snapshot":
        state.status = msg.status || {};
        applySnapshot(msg.watchlist, msg.quotes);
        renderConn();
        break;
      case "watchlist":
        state.quotes = { ...state.quotes, ...(msg.quotes || {}) };
        applyWatchlist(msg.watchlist || []);
        break;
      case "quote": onQuote(msg.data); break;
      case "tick": onTick(msg.data); break;
      case "status":
        state.status = msg.data || {};
        renderConn();
        renderDataInfo();
        break;
    }
  }

  let booted = false;
  function applySnapshot(watchlist, quotes) {
    state.quotes = quotes || {};
    if (state.compare === null) {
      const syms = new Set(watchlist.map((w) => w.symbol));
      let pick = DEFAULT_COMPARE.filter((s) => syms.has(s));
      if (!pick.length) pick = watchlist.slice(0, 4).map((w) => w.symbol);
      state.compare = pick.map((symbol, slot) => ({ symbol, slot }));
      saveCompare();
    }
    if (!booted) {
      booted = true;
      for (const b of document.querySelectorAll("#ranges button")) b.setAttribute("aria-checked", String(b.dataset.range === state.range));
      for (const b of document.querySelectorAll("#views button")) b.setAttribute("aria-selected", String(b.dataset.view === state.view));
      $("#compareBar").hidden = state.view !== "compare";
      chartWrap.hidden = state.view === "table";
      $("#tableWrap").hidden = state.view !== "table";
      const before = loadToken;
      applyWatchlist(watchlist);       // peut sélectionner un symbole et lancer un chargement
      renderHeader();
      renderStats();
      if (loadToken === before) reload();
    } else {
      applyWatchlist(watchlist);
      renderHeader();
      renderStats();
    }
  }

  function onQuote(q) {
    if (!q || !q.symbol) return;
    const old = state.quotes[q.symbol];
    state.quotes[q.symbol] = q;
    afterQuoteChange(q.symbol, old && old.price);
  }

  function onTick(d) {
    const q = state.quotes[d && d.symbol];
    if (!q) return;
    const oldPrice = q.price;
    Object.assign(q, d);
    if (Array.isArray(q.spark) && q.spark.length && d.market_time) {
      const last = q.spark[q.spark.length - 1];
      if (d.market_time - last[0] < 300) last[1] = d.price;
      else if (d.market_time > last[0]) q.spark.push([d.market_time, d.price]);
    }
    afterQuoteChange(d.symbol, oldPrice);
  }

  function afterQuoteChange(sym, oldPrice) {
    updateCard(sym, oldPrice);
    if (sym === state.selected) {
      renderHeader(oldPrice);
      renderStats();
      if (state.range === "1d") renderRangePerf();
    }
    liveChartUpdate(sym);
  }

  // ---- thème --------------------------------------------------------------------------------
  const darkMQ = window.matchMedia("(prefers-color-scheme: dark)");
  const effectiveTheme = () => document.documentElement.dataset.theme || (darkMQ.matches ? "dark" : "light");
  $("#themeBtn").addEventListener("click", () => {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("theme", next);
    applyChartTheme();
  });
  darkMQ.addEventListener("change", () => { if (!document.documentElement.dataset.theme) applyChartTheme(); });

  // ---- démarrage ------------------------------------------------------------------------------
  for (const b of document.querySelectorAll("#ranges button")) b.addEventListener("click", () => setRange(b.dataset.range));
  for (const b of document.querySelectorAll("#views button")) b.addEventListener("click", () => setView(b.dataset.view));
  $("#compareAdd").addEventListener("change", (e) => { addCompare(e.target.value); e.target.value = ""; });

  initChart();
  renderConn();

  const clock = $("#clock");
  setInterval(() => { clock.textContent = F.timeSec.format(new Date()); }, 1000);
  clock.textContent = F.timeSec.format(new Date());

  // Rafraîchissements périodiques : état des marchés, historique (le cache serveur évite les requêtes inutiles).
  setInterval(() => {
    if (document.hidden || !booted) return;
    renderHeader();
    const ttl = state.range === "1d" ? 120000 : 600000;
    if (!STATIC && Date.now() - state.lastLoad > ttl) {
      if (state.view === "compare") loadCompare(); else loadSelected();
    }
  }, 30000);

  // ---- version statique : relecture périodique des fichiers publiés ---------------------------
  async function pollStatic() {
    let r;
    try {
      r = await api(`data/watchlist.json?t=${Date.now()}`, { cache: "no-store" });
    } catch (_) {
      state.wsOpen = false;
      renderConn();
      if (!booted) showMsg("Données publiées introuvables : le workflow GitHub Actions a-t-il tourné ?");
      return;
    }
    state.wsOpen = true;
    if (r.generated_at !== generatedAt) {
      const first = generatedAt === null;
      generatedAt = r.generated_at;
      state.status = r.status || {};
      if (first) {
        applySnapshot(r.watchlist || [], r.quotes || {});
      } else {
        const symbols = (list) => list.map((w) => w.symbol).join(",");
        if (symbols(r.watchlist || []) !== symbols(state.watchlist)) {
          state.quotes = r.quotes || {};
          applyWatchlist(r.watchlist || []);
        }
        for (const q of Object.values(r.quotes || {})) onQuote(q);
        if (state.view === "compare") loadCompare(); else loadSelected();
      }
      renderDataInfo();
    }
    renderConn();
  }

  async function downloadCsv(e) {
    if (!STATIC) return; // en mode serveur, le lien pointe vers /api/export
    e.preventDefault();
    const sym = state.selected;
    if (!sym) return;
    let h = state.hist;
    if (!h || h.symbol !== sym || h.range !== state.range) {
      try { h = await api(historyUrl(sym, state.range)); } catch (err) { alert(err.message); return; }
    }
    const lines = ["timestamp_utc;date;open;high;low;close;volume"];
    for (const b of h.bars) {
      const date = b.d || new Date(b.t * 1000).toISOString().slice(0, 16).replace("T", " ");
      lines.push([b.t, date, b.o, b.h, b.l, b.c, b.v].map((v) => (v == null ? "" : v)).join(";"));
    }
    const EOL = String.fromCharCode(13, 10);
    const url = URL.createObjectURL(new Blob([lines.join(EOL) + EOL], { type: "text/csv;charset=utf-8" }));
    const a = el("a", { href: url, download: `${sym.replace(/[\^=]/g, "")}_${state.range}.csv` });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  $("#csvLink").addEventListener("click", downloadCsv);

  if (STATIC) {
    $("#staticNote").hidden = false;
    pollStatic();
    setInterval(() => { if (!document.hidden) pollStatic(); }, 60000);
  } else {
    // Premier affichage par l'API REST (le WebSocket prend ensuite le relais).
    api("/api/watchlist")
      .then((r) => { if (!booted) { state.status = r.status || {}; applySnapshot(r.watchlist, r.quotes); } })
      .catch(() => showMsg("Serveur injoignable."))
      .finally(connect);
  }
})();
