/* Sustainability Scorecard chart, shared by the dashboard panel and the pop-out window.
 *
 * One horizontal bar per dimension on a fixed 0-100 rubric. Bar colour = status band (with an icon and a
 * label, never colour alone). When a variant other than the baseline is shown, a neutral tick marks the
 * baseline's score so the improvement is visible. Hover a row for the rationale, evidence and fix.
 */
"use strict";

const SC = {
  DIMENSIONS: [
    ["energy", "Energy", "⚡"], ["water", "Water", "💧"], ["waste", "Waste", "🗑️"], ["carbon", "Carbon", "🏭"],
    ["materials", "Materials", "🧱"], ["end_of_life", "End of life", "♻️"], ["biodiversity", "Biodiversity", "🌿"],
  ],
  BANDS: [
    { status: "good", label: "Sustainable", range: "75–100", icon: "✓" },
    { status: "warning", label: "Needs work", range: "50–74", icon: "!" },
    { status: "serious", label: "Concern", range: "25–49", icon: "▲" },
    { status: "critical", label: "Not sustainable", range: "0–24", icon: "✕" },
  ],
};
SC.band = (status) => SC.BANDS.find((b) => b.status === status) || SC.BANDS[3];
SC.esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
SC.dimName = (d) => (SC.DIMENSIONS.find((x) => x[0] === d) || [d, d])[1];

/** Render the scorecard for `variantName` of dashboard model `m` into element `el`. */
SC.render = function (el, m, variantName) {
  const esc = SC.esc;
  const v = m?.variants?.[variantName];
  const card = v?.sustainability;
  if (!card || !card.dimensions?.length) {
    const others = Object.entries(m?.variants || {}).filter(([n, x]) => n !== variantName && x.sustainability?.dimensions?.length);
    el.innerHTML = `<div class="sc-empty"><div class="sc-empty-icon">🌍</div>
      ${v ? `The advisor rates <b>${esc(variantName)}</b> once its impact on nature is modelled.` :
        "Pitch your idea and the advisor rates how sustainable it is: energy, water, waste, carbon, materials, end of life and biodiversity."}
      ${others.length ? `<div class="note">Ratings exist for: ${others.map(([n]) => esc(n)).join(", ")}.</div>` : ""}</div>`;
    return;
  }
  const byDim = Object.fromEntries(card.dimensions.map((r) => [r.dimension, r]));
  const base = variantName !== "baseline" ? m.variants.baseline?.sustainability : null;
  const baseBy = base ? Object.fromEntries((base.dimensions || []).map((r) => [r.dimension, r])) : {};
  const ob = SC.band(card.overall_status);
  const overallDelta = base && typeof base.overall === "number" ? card.overall - base.overall : null;

  let html = `<div class="sc-head">
      <div class="sc-hero"><span class="sc-hero-num">${Math.round(card.overall)}</span><span class="sc-hero-of">/100</span></div>
      <div class="sc-hero-side">
        <span class="sc-pill" data-status="${ob.status}"><span class="sc-ico">${ob.icon}</span>${esc(card.overall_label)}</span>
        <div class="note">Overall score of <b>${esc(variantName)}</b>${overallDelta !== null && Math.round(overallDelta) !== 0
          ? ` · <span class="${overallDelta > 0 ? "sc-up" : "sc-down"}">${overallDelta > 0 ? "+" : "−"}${Math.abs(Math.round(overallDelta))} vs baseline</span>` : ""}</div>
      </div>
    </div>`;

  // legend: status bands (+ baseline marker key when comparing)
  html += `<div class="sc-legend">${SC.BANDS.map((b) =>
    `<span><i class="sc-swatch" data-status="${b.status}"></i>${b.label} <span class="sc-muted">${b.range}</span></span>`).join("")}
    ${base ? `<span><i class="sc-tick-key"></i>baseline</span>` : ""}</div>`;

  // bars
  html += `<div class="sc-chart" role="list" aria-label="Sustainability score by dimension, 0 to 100">
    <div class="sc-grid" aria-hidden="true"><span style="left:25%"></span><span style="left:50%"></span><span style="left:75%"></span></div>`;
  for (const [dim, name, icon] of SC.DIMENSIONS) {
    const r = byDim[dim];
    const b0 = baseBy[dim];
    if (!r) {
      html += `<div class="sc-row unrated" role="listitem"><div class="sc-label"><span class="sc-dico">${icon}</span>${name}</div>
        <div class="sc-track"></div><div class="sc-val sc-muted">not rated</div></div>`;
      continue;
    }
    const band = SC.band(r.status);
    const tip = [`${name}: ${Math.round(r.score)}/100 · ${r.label}`, r.rationale,
      r.improvement ? `Fix: ${r.improvement}` : "", `Evidence: ${(r.evidence || []).join(", ")}`,
      b0 ? `Baseline: ${Math.round(b0.score)}` : ""].filter(Boolean).join("\n");
    html += `<div class="sc-row" role="listitem" tabindex="0" data-dim="${dim}" data-tip="${esc(tip)}"
        aria-label="${esc(`${name} ${Math.round(r.score)} out of 100, ${r.label}`)}">
      <div class="sc-label"><span class="sc-dico">${icon}</span>${name}</div>
      <div class="sc-track">
        <div class="sc-bar" data-status="${band.status}" style="width:${Math.max(1.5, r.score)}%"></div>
        ${b0 ? `<div class="sc-tick" style="left:${b0.score}%" title="baseline ${Math.round(b0.score)}"></div>` : ""}
      </div>
      <div class="sc-val"><span class="sc-ico" data-status="${band.status}">${band.icon}</span>${Math.round(r.score)}</div>
    </div>`;
  }
  html += `<div class="sc-axis" aria-hidden="true"><span style="left:0">0</span><span style="left:25%">25</span>
    <span style="left:50%">50</span><span style="left:75%">75</span><span style="left:100%">100</span></div></div>`;

  // hotspots: the "where is it not sustainable" answer, in words
  const hot = card.dimensions.filter((r) => r.score < 50).sort((a, b) => a.score - b.score);
  if (hot.length) {
    html += `<div class="sc-sub">Where it is not sustainable</div>` + hot.map((r) => {
      const band = SC.band(r.status);
      return `<div class="sc-hot" data-status="${band.status}"><div class="sc-hot-head"><span class="sc-ico" data-status="${band.status}">${band.icon}</span>
        <b>${SC.dimName(r.dimension)}</b> <span class="sc-muted">${Math.round(r.score)}/100 · ${esc(r.label)}</span></div>
        <div>${esc(r.rationale)}</div>${r.improvement ? `<div class="sc-fix">Fix: ${esc(r.improvement)}</div>` : ""}</div>`;
    }).join("");
  } else {
    html += `<div class="sc-sub">No hotspots</div><div class="note">Every rated dimension scores 50 or more.</div>`;
  }

  // table view (accessibility + exact values)
  html += `<details class="sc-table"><summary>Show as table</summary><table><thead><tr><th>Dimension</th><th class="num">Score</th>
    ${base ? '<th class="num">Baseline</th>' : ""}<th>Status</th><th>Why</th></tr></thead><tbody>` +
    card.dimensions.map((r) => `<tr><td>${SC.dimName(r.dimension)}</td><td class="num">${Math.round(r.score)}</td>
      ${base ? `<td class="num">${baseBy[r.dimension] ? Math.round(baseBy[r.dimension].score) : "–"}</td>` : ""}
      <td>${esc(r.label)}</td><td class="note">${esc(r.rationale)}</td></tr>`).join("") + "</tbody></table></details>";

  el.innerHTML = html;
  SC.wireTooltip(el);
};

SC.wireTooltip = function (el) {
  let tip = document.getElementById("scTip");
  if (!tip) {
    tip = document.createElement("div");
    tip.id = "scTip";
    tip.className = "sc-tooltip";
    tip.hidden = true;
    document.body.appendChild(tip);
  }
  const show = (row, x, y) => {
    tip.textContent = row.dataset.tip;
    tip.hidden = false;
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${Math.min(window.innerWidth - w - 8, Math.max(8, x + 14))}px`;
    tip.style.top = `${Math.min(window.innerHeight - h - 8, y + 14)}px`;
  };
  el.querySelectorAll(".sc-row[data-tip]").forEach((row) => {
    row.addEventListener("mousemove", (e) => show(row, e.clientX, e.clientY));
    row.addEventListener("mouseleave", () => { tip.hidden = true; });
    row.addEventListener("focus", () => { const r = row.getBoundingClientRect(); show(row, r.left, r.bottom); });
    row.addEventListener("blur", () => { tip.hidden = true; });
  });
};

/* ---------------------------------------------------------------- theme (shared by both pages) */
SC.applyTheme = function () {
  const saved = localStorage.getItem("gv_theme");
  if (saved === "dark" || saved === "light") document.documentElement.dataset.theme = saved;
  else delete document.documentElement.dataset.theme;
};
SC.isDark = () => {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : window.matchMedia("(prefers-color-scheme: dark)").matches;
};
SC.toggleTheme = function () {
  localStorage.setItem("gv_theme", SC.isDark() ? "light" : "dark");
  SC.applyTheme();
};
SC.applyTheme();
window.addEventListener("storage", (e) => { if (e.key === "gv_theme") SC.applyTheme(); });
