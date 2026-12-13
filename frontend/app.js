/* LifeOS frontend — dependency-free single-page app. Talks only to /api. */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const app = $("#app");
const state = { project: null, ranking: null, profiles: {} };

async function api(path, opts = {}) {
  const res = await fetch("/api" + path, {
    method: opts.method || "GET",
    headers: { "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (t.hidden = true), 2600);
}

const inr = (n) => {
  if (n == null) return "?";
  if (n >= 100000) return "₹" + (n / 100000).toFixed(2).replace(/\.?0+$/, "") + "L";
  return "₹" + Number(n).toLocaleString("en-IN");
};
const priceText = (p) => (p ? (p.min === p.max ? inr(p.min) : `${inr(p.min)}–${inr(p.max)}`) + (p.confidence ? ` · ${p.confidence} conf.` : "") : "Unknown");
const human = (s) => String(s ?? "").replace(/_/g, " ");
const STATUS = {
  verified: ["good", "Verified"], likely: ["warn", "Likely — confirm"], conflicting: ["warn", "Conflicting"],
  unverified: ["bad", "Unverified"], out_of_scope: ["", "Out of scope"], duplicate: ["", "Duplicate"],
};
const statusChip = (s) => { const [c, l] = STATUS[s] || ["", s]; return `<span class="chip ${c}">${esc(l)}</span>`; };
const EVIDENCE = {
  verified_fact: "Verified fact", official_claim: "Brand claim", customer_reported: "Customer-reported",
  third_party: "Third-party report", ai_inference: "AI inference", unavailable: "Not found",
};
const dot = (r, basis) => r == null
  ? `<span class="dot unk" title="Unknown">–</span>`
  : `<span class="dot r${Math.round(r)} ${basis === "inference" ? "basis-inference" : ""}" title="${basis === "inference" ? "Inference" : "Evidence-backed"}">${r}</span>`;

function rangeBar(s) {
  const pct = (x) => ((x - 1) / 4) * 100;
  if (s.score_mid == null) return `<div class="rangebar"></div>`;
  return `<div class="rangebar" title="Plausible range ${s.score_low}–${s.score_high}"><div class="r" style="left:${pct(s.score_low)}%;width:${pct(s.score_high) - pct(s.score_low)}%"></div><div class="m" style="left:${pct(s.score_mid)}%"></div></div>`;
}

// ---------- router ----------
async function router() {
  const h = location.hash.replace(/^#/, "") || "/";
  const parts = h.split("/").filter(Boolean);
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active",
    (parts[0] || "home") === a.dataset.nav || (parts[0] === "project" && a.dataset.nav === "home")));
  closeDrawer();
  try {
    if (!parts.length) return await viewHome();
    if (parts[0] === "project") return await viewProject(parts[1], parts[2] || "shortlist");
    if (parts[0] === "preferences") return await viewPreferences();
    if (parts[0] === "wellness") return await viewWellness(parts[1] || "today");
    if (parts[0] === "history") return await viewHistory();
    app.innerHTML = `<p class="empty">Not found.</p>`;
  } catch (e) {
    app.innerHTML = `<div class="notice">Something went wrong: ${esc(e.message)}</div>`;
  }
}
window.addEventListener("hashchange", router);

// ---------- home ----------
async function viewHome() {
  const [projects, profiles] = await Promise.all([api("/projects"), api("/profiles")]);
  profiles.forEach((p) => (state.profiles[p.id] = p));
  app.innerHTML = `
    <section class="hero">
      <h1>What should I research?</h1>
      <p>Describe it the way you'd tell a friend. I'll pull out the requirements for you to check, then discover options, collect evidence and rank them against what you care about.</p>
      <form class="ask" id="ask">
        <textarea name="text" required placeholder="e.g. Find wedding venues around Noida for 300–400 guests, outdoor lawn, under ₹2,500 per plate"></textarea>
        <button class="btn primary" type="submit">Start research</button>
      </form>
      <div class="row"><small>Research types available:</small>${profiles.map((p) => `<span class="chip">${esc(p.label)}</span>`).join("")}</div>
    </section>
    <h2 style="margin-top:32px">Projects</h2>
    <div class="grid cols-2">
      ${projects.map((p) => `
        <a class="card" href="#/project/${p.id}" style="color:inherit;text-decoration:none">
          <div class="row"><h3 style="margin:0">${esc(p.name)}</h3><span class="spacer"></span><span class="chip ${p.status === "draft" ? "warn" : "good"}">${p.status === "draft" ? "Needs confirmation" : "Active"}</span></div>
          <p class="muted" style="margin:.4em 0 0">${esc(state.profiles[p.profile_id]?.label || p.profile_id)} · ${p.entity_count} ${p.entity_count === 1 ? "entity" : "entities"}</p>
        </a>`).join("") || `<p class="empty">No projects yet.</p>`}
    </div>`;
  $("#ask").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = ev.target.querySelector("button");
    btn.disabled = true; btn.textContent = "Reading…";
    try {
      const p = await api("/projects", { method: "POST", body: { text: ev.target.text.value } });
      location.hash = `#/project/${p.id}/requirements`;
    } catch (e) { toast(e.message); btn.disabled = false; btn.textContent = "Start research"; }
  });
}

// ---------- project ----------
const TABS = [["shortlist", "Shortlist"], ["compare", "Compare"], ["directory", "Directory & coverage"],
  ["calibrate", "Calibrate taste"], ["report", "Visit plan & sources"], ["requirements", "Requirements & runs"]];

async function loadProject(id) {
  state.project = await api(`/projects/${id}`);
  state.ranking = await api(`/projects/${id}/ranking`);
}

async function viewProject(id, tab) {
  await loadProject(id);
  const p = state.project;
  const L = p.ledger;
  const draft = p.status === "draft";
  if (draft && tab !== "requirements") tab = "requirements";
  app.innerHTML = `
    <div class="row"><a href="#/" class="muted">← Projects</a></div>
    <h1 style="margin-top:8px">${esc(p.name)}</h1>
    <div class="row muted">${esc(p.profile.label)} · ${esc(p.requirements.location || "location not set")}${p.requirements.budget?.max ? ` · budget ${inr(p.requirements.budget.min)}–${inr(p.requirements.budget.max)}` : ""}</div>
    <div class="stats" style="margin-top:16px">
      <div class="stat"><b>${L.total}</b><span>Identified</span></div>
      <div class="stat"><b>${L.counts.verified || 0}</b><span>Verified</span></div>
      <div class="stat"><b>${L.counts.likely || 0}</b><span>Likely</span></div>
      <div class="stat"><b>${(L.counts.unverified || 0) + (L.counts.conflicting || 0)}</b><span>Unverified</span></div>
      <div class="stat"><b>${L.sources_checked}</b><span>Sources</span></div>
      <div class="stat"><b>${state.ranking.shortlist.length}</b><span>Shortlisted</span></div>
    </div>
    <nav class="tabs">${TABS.map(([k, l]) => `<a href="#/project/${id}/${k}" class="${k === tab ? "active" : ""}">${l}</a>`).join("")}</nav>
    <section id="tab"></section>`;
  const el = $("#tab");
  ({ shortlist: tabShortlist, compare: tabCompare, directory: tabDirectory, calibrate: tabCalibrate,
     report: tabReport, requirements: tabRequirements })[tab](el, p);
}

function tabShortlist(el, p) {
  const r = state.ranking;
  const card = (s) => `
    <div class="card pick">
      <div class="pos">${s.position}</div>
      <div>
        <div class="row"><h3 data-entity="${s.entity_id}">${esc(s.name)}</h3>${s.kind === "multi_designer_store" ? `<span class="chip">Multi-designer</span>` : ""}${s.user_status === "saved" ? `<span class="chip accent">Saved</span>` : ""}</div>
        <p style="margin:.3em 0 0">${esc(s.reason)}</p>
        ${s.caveats?.length ? `<ul class="caveats">${s.caveats.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
        <div class="row" style="margin-top:10px">
          <button class="btn small" data-entity="${s.entity_id}">Evidence</button>
          ${s.user_status === "saved" ? "" : `<button class="btn small" data-sl="saved" data-id="${s.entity_id}">Save</button>`}
          <button class="btn small ghost" data-sl="rejected" data-id="${s.entity_id}">Reject</button>
        </div>
      </div>
      <div class="score"><b>${s.score_mid ?? "–"}</b><small> / 5</small><div class="muted" style="font-size:13px">${esc(s.band)}</div>${rangeBar(s)}</div>
    </div>`;
  el.innerHTML = `
    <div class="notice" style="margin-bottom:16px">Scores are on a 1–5 scale. The bar shows the plausible range given what's unknown; ranking uses its centre, so brands with more online content aren't favoured. Italic ratings are inferences, not evidence.</div>
    <div class="stack">${r.shortlist.map(card).join("") || `<p class="empty">Nothing meets the bar yet.</p>`}</div>
    ${r.rejected.length ? `<h3 style="margin-top:28px">You rejected</h3><div class="row">${r.rejected.map((s) => `<span class="chip">${esc(s.name)} <button class="icon-btn" style="font-size:12px" data-sl="recommended" data-id="${s.entity_id}" title="Undo">↺</button></span>`).join("")}</div>` : ""}
    <h3 style="margin-top:28px">Not shortlisted — and why</h3>
    <div class="table-wrap"><table><thead><tr><th>Name</th><th>Reason</th><th></th></tr></thead><tbody>
      ${r.excluded.map((x) => `<tr class="clickable" data-entity="${x.entity_id}"><td>${esc(x.name)}</td><td>${esc(x.reason)}</td>
        <td><button class="btn small" data-sl="saved" data-id="${x.entity_id}">Add anyway</button></td></tr>`).join("")}
    </tbody></table></div>`;
  bindEntityLinks(el);
  el.querySelectorAll("[data-sl]").forEach((b) => b.addEventListener("click", async (ev) => {
    ev.stopPropagation();
    let reason = null;
    if (b.dataset.sl === "rejected") reason = prompt("Why reject? (optional — helps future recommendations)") || null;
    state.ranking = await api(`/projects/${p.id}/shortlist`, { method: "POST", body: { entity_id: b.dataset.id, status: b.dataset.sl, reason } });
    toast(b.dataset.sl === "saved" ? "Saved to shortlist" : b.dataset.sl === "rejected" ? "Rejected — remembered for later" : "Restored");
    tabShortlist(el, p);
  }));
}

function tabCompare(el, p) {
  const crit = state.ranking.criteria;
  const rows = state.ranking.ranking.filter((r) => r.score_mid != null);
  el.innerHTML = `
    <p class="muted">Every ranked ${esc(p.profile.entity_label)} against the profile's criteria. Click a row for its evidence. Weights come from the research profile.</p>
    <div class="table-wrap"><table>
      <thead><tr><th>Name</th>${crit.map((c) => `<th title="${esc(c.method)}">${esc(c.label)}<br><small>${Math.round(c.weight * 100)}%</small></th>`).join("")}<th>Price</th><th>Score</th></tr></thead>
      <tbody>${rows.map((r) => `<tr class="clickable" data-entity="${r.entity_id}">
        <td><b>${esc(r.name)}</b><br>${statusChip(r.status)}</td>
        ${r.criteria.map((c) => `<td>${dot(c.rating, c.basis)}</td>`).join("")}
        <td style="white-space:nowrap">${priceText(r.price)}</td>
        <td style="white-space:nowrap"><b>${r.score_mid}</b> <small class="muted">${r.score_low}–${r.score_high}</small></td></tr>`).join("")}
      </tbody></table></div>`;
  bindEntityLinks(el);
}

function tabDirectory(el, p) {
  const L = p.ledger;
  el.innerHTML = `
    <div class="notice">${esc(L.coverage_statement)}</div>
    <div class="row" style="margin:14px 0">${Object.entries(L.sources_by_type).map(([k, v]) => `<span class="chip">${esc(human(k))}: ${v}</span>`).join("")}</div>
    <div class="table-wrap"><table><thead><tr><th>Name</th><th>Type</th><th>Status</th><th>Sources</th><th>Notes</th></tr></thead><tbody>
      ${L.entities.map((e) => `<tr class="clickable" data-entity="${e.id}"><td><b>${esc(e.name)}</b></td><td>${esc(human(e.kind))}</td><td>${statusChip(e.status)}</td><td>${e.sources}</td><td class="muted">${esc(e.notes || "")}</td></tr>`).join("")}
    </tbody></table></div>
    <h3 style="margin-top:24px">Coverage gaps (${L.coverage_gaps.length})</h3>
    <div class="table-wrap"><table><thead><tr><th>Name</th><th>Status</th><th>Sources</th><th>Missing</th></tr></thead><tbody>
      ${L.coverage_gaps.map((g) => `<tr class="clickable" data-entity="${g.entity_id}"><td>${esc(g.name)}</td><td>${statusChip(g.status)}</td><td>${g.sources}</td><td>${esc(g.missing_dimensions.map(human).join(", ") || "—")}</td></tr>`).join("")}
    </tbody></table></div>`;
  bindEntityLinks(el);
}

async function tabCalibrate(el, p) {
  const items = await api(`/projects/${p.id}/calibration`);
  const tags = (a) => Object.entries(a || {}).flatMap(([k, vs]) => (Array.isArray(vs) ? vs : [vs]).map((v) => `<span class="chip" title="${esc(human(k))}">${esc(human(v))}</span>`)).join("");
  const pairable = items.filter((i) => !i.voted);
  el.innerHTML = `
    <div class="card taste-panel" id="taste-panel" style="margin-bottom:18px"><span class="muted">Loading your saved pins…</span></div>
    <p class="muted">React to real pieces from the researched collections. Each vote is a signal on its attributes (embroidery, fabric, colour…). After three consistent signals I propose an <b>inferred</b> preference — it never overwrites what you've told me, and you can confirm or dismiss it in Preferences.</p>
    <p class="muted"><small>Images aren't shown because their reuse isn't licensed — each card links to the source page.</small></p>
    ${pairable.length >= 2 ? `<div class="card" id="pair" style="margin-bottom:18px"></div>` : ""}
    <div class="grid cols-3">${items.map((i) => `
      <div class="card calib-card ${i.voted ? "voted" : ""}">
        <div class="muted" style="font-size:13px">${esc(i.entity_name)}</div>
        <h3 style="margin:0">${esc(i.title)}</h3>
        <div style="font-size:14px">${esc(i.description || "")}</div>
        <div class="tags">${tags(i.attributes)}</div>
        <div class="row" style="font-size:13px">${i.price_inr ? `<span>${inr(i.price_inr)}</span>` : ""}${i.source_url ? `<a href="${esc(i.source_url)}" target="_blank" rel="noopener">View source ↗</a>` : ""}</div>
        <div class="votes">${["like", "dislike", "neutral", "unsure"].map((v) => `<button class="btn small" data-vote="${v}" data-item="${i.id}">${{ like: "♥ Like", dislike: "✕ Dislike", neutral: "Neutral", unsure: "Unsure" }[v]}</button>`).join("")}</div>
      </div>`).join("")}</div>`;
  tastePanel($("#taste-panel"), p, () => tabCalibrate(el, p));
  el.querySelectorAll("[data-vote]").forEach((b) => b.addEventListener("click", async () => {
    const reason = b.dataset.vote === "like" || b.dataset.vote === "dislike" ? prompt("What about it? (optional)") || null : null;
    const res = await api(`/projects/${p.id}/calibration`, { method: "POST", body: { item_id: b.dataset.item, vote: b.dataset.vote, reason } });
    toast(res.inferred.length ? `Inferred so far: ${res.inferred.map(human).join(", ")}` : "Noted");
    if (res.conflicts.length) toast(`Your votes conflict with a stated preference on ${human(res.conflicts[0].value)} — review in Preferences`);
    await loadProject(p.id);
    tabCalibrate(el, p);
  }));
  if (pairable.length >= 2) {
    const [a, b] = pairable.sort(() => Math.random() - 0.5);
    $("#pair").innerHTML = `<h3>Which would you rather wear?</h3>
      <div class="grid cols-2">${[a, b].map((x) => `<button class="btn" style="border-radius:12px;text-align:left;padding:14px;white-space:normal" data-win="${x.id}" data-lose="${(x === a ? b : a).id}"><b>${esc(x.title)}</b><br><small class="muted">${esc(x.entity_name)}</small><div class="tags" style="margin-top:6px">${tags(x.attributes)}</div></button>`).join("")}</div>`;
    $("#pair").querySelectorAll("[data-win]").forEach((btn) => btn.addEventListener("click", async () => {
      await api(`/projects/${p.id}/calibration`, { method: "POST", body: { winner_id: btn.dataset.win, loser_id: btn.dataset.lose } });
      toast("Comparison recorded");
      tabCalibrate(el, p);
    }));
  }
}

async function tastePanel(box, p, refresh) {
  const scope = p.profile.domain;
  const t = await api(`/taste?scope=${encodeURIComponent(scope)}`);
  const d = t.domains[scope];
  const importForm = `
    <div class="row" style="gap:8px;flex-wrap:wrap;margin-top:8px">
      <input id="taste-path" placeholder="Path to your Pinterest export, e.g. ~/Downloads/pinterest-export.zip" style="flex:1;min-width:280px">
      <button class="btn small" id="taste-inspect">Check boards</button>
      <button class="btn small primary" id="taste-import">Import</button>
    </div><div id="taste-out" class="muted" style="margin-top:8px;font-size:14px"></div>`;
  if (!d || !d.pins) {
    box.innerHTML = `<h3 style="margin-top:0">Learn from your Pinterest boards</h3>
      <p class="muted">Request your data on Pinterest (Settings → Privacy and data → Request your data). When the email arrives, download the zip and point LifeOS at it. Only boards about ${esc(p.profile.label.toLowerCase())} are read; secret boards are skipped. What it learns appears here as <b>inferred</b> preferences for you to confirm or dismiss.</p>${importForm}`;
  } else {
    const counted = d.values.filter((v) => v.counts);
    const near = d.values.filter((v) => !v.counts && v.pins >= 2).slice(0, 8);
    box.innerHTML = `<h3 style="margin-top:0">What your saved pins say</h3>
      <p class="muted" style="margin-top:0">${d.pins} pins from ${d.boards.map(esc).join(", ")} · ${d.tagged} tagged (${d.basis.map((b) => b === "ai_inference" ? "AI read the images" : "from pin text").join(", ") || "—"})${d.irrelevant ? ` · ${d.irrelevant} not relevant` : ""}${d.untagged ? ` · ${d.untagged} without tags` : ""}. A style counts once it appears in at least ${d.thresholds.min_pins} pins and ${Math.round(d.thresholds.min_share * 100)}% of them.</p>
      ${counted.length ? `<div class="taste-values">${counted.map((v) => `
        <div class="taste-value"><div><b>${esc(human(v.value))}</b> <span class="muted">${esc(human(v.attribute))} · ${v.pins} pins (${Math.round(v.share * 100)}%)</span></div>
          <div class="taste-thumbs">${v.examples.map((x) => x.image_url ? `<a href="${esc(x.link || x.image_url)}" target="_blank" rel="noopener" title="${esc(x.title || "")}"><img src="${esc(x.image_url)}" alt="" loading="lazy" referrerpolicy="no-referrer"></a>` : "").join("")}</div></div>`).join("")}</div>`
        : `<p>Nothing recurs often enough yet to count as a preference.</p>`}
      ${near.length ? `<p class="muted" style="font-size:14px">Not enough yet: ${near.map((v) => `${esc(human(v.value))} (${v.pins})`).join(", ")}</p>` : ""}
      ${d.inferred_preferences.length ? `<h4>Proposed preferences</h4>${d.inferred_preferences.map((r) => `
        <div class="row" style="justify-content:space-between;gap:8px;padding:4px 0"><span>${esc(human(r.attribute))}: <b>${esc(human(r.value))}</b> <small class="muted">${esc(r.provenance)}</small></span>
          <span><button class="btn small primary" data-tconfirm="${r.id}">Confirm</button> <button class="btn small" data-tdismiss="${r.id}">Dismiss</button></span></div>`).join("")}` : ""}
      <details style="margin-top:10px"><summary class="muted">Import again or forget</summary>${importForm}
        <button class="btn small ghost" id="taste-forget" style="margin-top:8px">Forget my Pinterest data for ${esc(p.profile.label.toLowerCase())}</button></details>`;
  }
  const out = $("#taste-out", box);
  const path = () => $("#taste-path", box).value.trim();
  $("#taste-inspect", box)?.addEventListener("click", async () => {
    if (!path()) return toast("Enter the path to the export first");
    const r = await api("/taste/inspect", { method: "POST", body: { path: path() } });
    out.innerHTML = `${r.pins} pins found. ` + r.boards.map((b) => `${esc(b.board)} (${b.pins}) → ${b.domain ? esc(b.domain) : "not used"}`).join(" · ");
  });
  $("#taste-import", box)?.addEventListener("click", async () => {
    if (!path()) return toast("Enter the path to the export first");
    out.textContent = "Importing and tagging… this can take a few minutes for big boards.";
    const r = await api("/taste/import", { method: "POST", body: { path: path() } });
    toast(`Tagged ${r.tagged} pins (${r.tagger})`);
    await loadProject(p.id);
    refresh();
  });
  $("#taste-forget", box)?.addEventListener("click", async () => {
    if (!confirm("Delete the imported pins and everything learned from them?")) return;
    await api("/taste/forget", { method: "POST", body: { scope } });
    toast("Forgotten");
    await loadProject(p.id);
    refresh();
  });
  box.querySelectorAll("[data-tconfirm]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/preferences/${b.dataset.tconfirm}/confirm`, { method: "POST", body: {} });
    toast("Confirmed — scores recalculated"); await loadProject(p.id); refresh();
  }));
  box.querySelectorAll("[data-tdismiss]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/preferences/${b.dataset.tdismiss}`, { method: "PATCH", body: { active: 0 } });
    toast("Dismissed — it won't be proposed again"); await loadProject(p.id); refresh();
  }));
}

async function tabReport(el, p) {
  const rep = await api(`/projects/${p.id}/report`);
  el.innerHTML = `
    <div class="grid cols-2">
      <div class="card"><h2>Suggested visit order</h2>
        <p class="muted">Grouped by unit number so you walk the complex once. Confirm addresses before going.</p>
        <ol class="visit">${rep.visit_sequence.map((v) => `<li><b>${esc(v.name)}</b><br><small class="muted">${esc(v.address)}</small></li>`).join("")}</ol>
      </div>
      <div class="card"><h2>Price positioning</h2>
        <table><tbody>${rep.price_positioning.filter((x) => x.price).sort((a, b) => a.price.min - b.price.min).map((x) => `<tr><td>${esc(x.name)}</td><td style="white-space:nowrap">${priceText(x.price)}</td></tr>`).join("")}</tbody></table>
        <p class="muted" style="font-size:13px">${rep.price_positioning.filter((x) => !x.price).length} in-scope entries have no reliable price yet.</p>
      </div>
    </div>
    <h2 style="margin-top:24px">Questions to ask</h2>
    <div class="grid cols-2">${rep.ranking.shortlist.map((s) => `<div class="card"><h3>${esc(s.name)}</h3><ol style="padding-left:18px;margin:0">${(rep.vendor_questions[s.entity_id] || []).map((q) => `<li style="margin:4px 0">${esc(q)}</li>`).join("")}</ol></div>`).join("")}</div>
    <h2 style="margin-top:24px">Bibliography (${rep.bibliography.length})</h2>
    <div class="table-wrap"><table><thead><tr><th>Source</th><th>Type</th><th>Reliability</th><th>Published</th><th>Findings</th></tr></thead><tbody>
      ${rep.bibliography.map((s) => `<tr><td><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a><br><small class="muted">${esc(s.publisher || "")} · accessed ${esc(s.accessed_at)}</small></td><td>${esc(human(s.source_type))}</td><td>${esc(s.reliability)}</td><td>${esc(s.published_at || "—")}</td><td>${s.findings}</td></tr>`).join("")}
    </tbody></table></div>`;
}

function tabRequirements(el, p) {
  const r = p.requirements;
  const b = r.budget || {};
  const g = r.guest_count || {};
  const draft = p.status === "draft";
  el.innerHTML = `
    ${draft ? `<div class="notice" style="margin-bottom:16px">Here's what I understood. Correct anything, then confirm to start.${r.questions?.length ? "<br><b>" + r.questions.map(esc).join("<br>") + "</b>" : ""}${r.extraction_warning ? "<br><small>" + esc(r.extraction_warning) + "</small>" : ""}</div>` : ""}
    <form id="req" class="card grid cols-2">
      <div><label>Research type</label><select name="profile_id">${Object.values(state.profiles).length ? "" : ""}</select></div>
      <div><label>Location</label><input name="location" value="${esc(r.location || "")}"></div>
      <div><label>Budget min (₹)</label><input name="bmin" type="number" value="${b.min ?? ""}"></div>
      <div><label>Budget max (₹)</label><input name="bmax" type="number" value="${b.max ?? ""}"></div>
      <div><label>Guest count (venues)</label><input name="guests" type="number" value="${g.max ?? ""}"></div>
      <div><label>Depth</label><select name="depth">${["quick", "standard", "exhaustive"].map((d) => `<option ${d === r.depth ? "selected" : ""}>${d}</option>`).join("")}</select></div>
      <div style="grid-column:1/-1"><label>Objective</label><textarea name="objective">${esc(r.objective || "")}</textarea></div>
      <div style="grid-column:1/-1"><label>Preferences (comma-separated)</label><input name="preferences" value="${esc((r.preferences || []).join(", "))}"></div>
      <div style="grid-column:1/-1"><label>Constraints (comma-separated)</label><input name="constraints" value="${esc((r.constraints || []).join(", "))}"></div>
      <div class="row" style="grid-column:1/-1"><small class="muted">Extracted by: ${esc(r.extracted_by || "—")}</small><span class="spacer"></span><button class="btn primary">${draft ? "Confirm & start" : "Save changes"}</button></div>
    </form>
    <div class="row" style="margin:24px 0 8px"><h2 style="margin:0">Research runs</h2><span class="spacer"></span><button class="btn" id="run">Run full research</button></div>
    <div class="stack">${p.runs.map(runCard).join("") || `<p class="muted">No runs yet.</p>`}</div>`;
  const sel = el.querySelector("[name=profile_id]");
  api("/profiles").then((ps) => { sel.innerHTML = ps.map((x) => `<option value="${x.id}" ${x.id === (r.profile_id || p.profile_id) ? "selected" : ""}>${esc(x.label)}</option>`).join(""); });
  $("#req").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const list = (s) => s.split(",").map((x) => x.trim()).filter(Boolean);
    const body = {
      profile_id: f.profile_id.value, location: f.location.value || null, objective: f.objective.value, depth: f.depth.value,
      preferences: list(f.preferences.value), constraints: list(f.constraints.value),
      budget: f.bmax.value ? { min: Number(f.bmin.value) || null, max: Number(f.bmax.value), currency: "INR" } : null,
    };
    if (f.guests.value) body.guest_count = { min: Number(f.guests.value), max: Number(f.guests.value) };
    await api(`/projects/${p.id}/confirm`, { method: "POST", body });
    toast("Requirements saved");
    location.hash = `#/project/${p.id}/${draft ? "directory" : "requirements"}`;
    if (!draft) router();
  });
  $("#run").addEventListener("click", async () => {
    const run = await api(`/projects/${p.id}/runs`, { method: "POST", body: {} });
    toast("Research started: finding stores, checking Google, reading brand sites");
    pollRun(run.id, p.id);
  });
}

function runCard(r) {
  const u = r.usage || {};
  return `<div class="card"><div class="row"><b>${esc(human(r.kind))}</b>
    <span class="chip ${r.status === "done" ? "good" : r.status === "failed" ? "bad" : "warn"}">${esc(r.status)}</span>
    <span class="spacer"></span><small class="muted">${esc(r.created_at)}</small></div>
    ${u.est_cost_usd != null ? `<small class="muted">Calls: ${esc(JSON.stringify(u.calls || {}))} · tokens ${u.tokens_in || 0}/${u.tokens_out || 0} · est. $${u.est_cost_usd}</small>` : u.note ? `<small class="muted">${esc(u.note)}</small>` : ""}
    <details style="margin-top:6px"><summary>Log (${(r.log || []).length} steps)</summary><ul style="font-size:13px">${(r.log || []).map((l) => `<li>${esc(l.step)} — ${esc(l.status)} ${esc(l.query || "")} ${esc(l.detail || "")}</li>`).join("")}</ul></details></div>`;
}

async function pollRun(runId, projectId) {
  for (let i = 0; i < 120; i++) {
    const r = await api(`/runs/${runId}`);
    if (["done", "failed", "skipped"].includes(r.status)) {
      toast(`Run ${r.status}`);
      if (location.hash.includes(projectId)) router();
      return;
    }
    await new Promise((res) => setTimeout(res, 2500));
  }
}

// ---------- entity drawer ----------
function bindEntityLinks(el) {
  el.querySelectorAll("[data-entity]").forEach((n) => n.addEventListener("click", (ev) => {
    if (ev.target.closest("[data-sl]")) return;
    openEntity(n.dataset.entity);
  }));
}

async function openEntity(id) {
  const e = await api(`/entities/${id}`);
  const s = e.score;
  const byCat = {};
  e.findings.forEach((f) => (byCat[f.category] = byCat[f.category] || []).push(f));
  const dims = Object.fromEntries((state.project?.profile.dimensions || []).map((d) => [d.id, d.label]));
  const p = e.attributes?.bridal_price_inr || e.attributes?.per_plate_inr;
  $("#drawer-body").innerHTML = `
    <div class="row">${statusChip(e.discovery_status)}<span class="chip">${esc(human(e.kind))}</span></div>
    <h2 id="drawer-title" style="margin-top:10px">${esc(e.name)}</h2>
    <p>${esc(e.summary || "")}</p>
    ${e.notes ? `<div class="notice">${esc(e.notes)}</div>` : ""}
    <p class="muted">${e.locations.map((l) => `${esc(l.address)} <small>(${esc(l.relation)})</small>`).join("<br>")}${e.official_url ? `<br><a href="${esc(e.official_url)}" target="_blank" rel="noopener">${esc(e.official_url)} ↗</a>` : ""}</p>
    <p><b>Price:</b> ${priceText(p)}</p>
    ${s ? `<h3 style="margin-top:20px">Score ${s.score_mid ?? "–"} <small class="muted">(range ${s.score_low}–${s.score_high} · ${esc(s.band)})</small></h3>
      <table><tbody>${s.criteria.map((c) => `<tr><td>${esc(c.label)}<br><small class="muted">${Math.round(c.weight * 100)}% · ${esc(c.basis)}</small></td><td>${dot(c.rating, c.basis)}</td><td style="font-size:14px">${esc(c.rationale)}${c.method === "assessed" ? ` <button class="btn small ghost" data-rate="${c.criterion_id}">Adjust</button>` : ""}</td></tr>`).join("")}</tbody></table>
      ${s.missing.length ? `<p class="muted" style="font-size:13px">Missing: ${esc(s.missing.join(", "))}</p>` : ""}` : ""}
    ${e.reviews.length ? `<h3 style="margin-top:20px">Customer reviews</h3>${e.reviews.map((r) => `<div class="finding"><b>${esc(r.platform)}</b> ${r.rating ? `· ${r.rating}★` : ""} ${r.rating_count ? `(${r.rating_count})` : ""}<div>${esc(r.summary)}</div><div class="row" style="margin-top:4px">${(r.themes || []).map((t) => `<span class="chip ${t.polarity === "negative" ? "bad" : "good"}">${esc(t.theme)}</span>`).join("")}</div></div>`).join("")}` : ""}
    <h3 style="margin-top:20px">Evidence</h3>
    ${Object.entries(byCat).map(([cat, fs]) => `<h4 style="margin:14px 0 4px">${esc(dims[cat] || human(cat))}</h4>${fs.map((f) => `
      <div class="finding"><div>${esc(f.content)}</div>
        <div class="meta"><span class="ev-${f.evidence_type}">${esc(EVIDENCE[f.evidence_type] || f.evidence_type)}</span> · ${esc(f.confidence)} confidence · ${esc(f.verification_status)}
        ${f.source_url ? ` · <a href="${esc(f.source_url)}" target="_blank" rel="noopener">${esc(f.source_title)}</a>${f.source_published ? ` (${esc(f.source_published)})` : ""}` : ""}</div></div>`).join("")}`).join("")}
    ${e.decisions.length ? `<h3 style="margin-top:20px">Your decisions</h3>${e.decisions.map((d) => `<div class="finding">${esc(human(d.decision))} ${d.note ? "— " + esc(d.note) : ""} <small class="muted">${esc(d.created_at)}</small></div>`).join("")}` : ""}
    <div class="row" style="margin-top:16px"><button class="btn small" id="rerun">Re-research this store</button><small class="muted">Checks Google and the brand's own site again</small></div>
    <h3 style="margin-top:20px">Log a decision</h3>
    <div class="row">${["visited", "contacted", "purchased"].map((d) => `<button class="btn small" data-decision="${d}">${human(d)}</button>`).join("")}</div>`;
  $("#drawer").hidden = false;
  $("#rerun").addEventListener("click", async () => {
    const run = await api(`/projects/${e.project_id}/runs`, { method: "POST", body: { kind: "full", entity_ids: [e.id] } });
    toast("Re-researching this store…");
    for (let i = 0; i < 90; i++) {
      const r = await api(`/runs/${run.id}`);
      if (["done", "failed", "skipped"].includes(r.status)) { toast(r.status === "done" ? "Updated" : `Research ${r.status} — see Requirements & runs`); openEntity(id); return; }
      await new Promise((res) => setTimeout(res, 2000));
    }
  });
  document.querySelectorAll("[data-decision]").forEach((b) => b.addEventListener("click", async () => {
    const note = prompt("Any notes? (optional)") || null;
    await api("/decisions", { method: "POST", body: { decision: b.dataset.decision, project_id: e.project_id, entity_id: e.id, note } });
    toast("Decision saved");
    openEntity(id);
  }));
  document.querySelectorAll("[data-rate]").forEach((b) => b.addEventListener("click", async () => {
    const v = prompt("Your rating 1–5 (blank = unknown):");
    if (v === null) return;
    const why = prompt("Why? (shown as your rationale)") || "Set by user";
    await api(`/entities/${id}/assessments`, { method: "POST", body: { criterion_id: b.dataset.rate, rating: v === "" ? null : Number(v), rationale: why, basis: "inference" } });
    toast("Updated — scores recalculated");
    openEntity(id);
  }));
}
function closeDrawer() { $("#drawer").hidden = true; }
document.querySelectorAll("[data-close]").forEach((n) => n.addEventListener("click", () => { closeDrawer(); if (state.project) router(); }));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });

// ---------- preferences ----------
async function viewPreferences() {
  const { preferences } = await api("/preferences");
  const groups = {};
  preferences.forEach((r) => (groups[r.scope] = groups[r.scope] || []).push(r));
  const kindChip = (k) => `<span class="kind chip ${k === "inferred" ? "warn" : k === "explicit" ? "good" : ""}">${esc(k)}</span>`;
  const show = (v) => (typeof v === "object" ? (Array.isArray(v) ? v.map((x) => (x === "*" ? "any" : human(x))).join(", ") : v.attribute ? `${v.polarity > 0 ? "likes" : "avoids"} ${human(v.value)} (${human(v.attribute)}; ${v.support} signals, ${Math.round(v.agreement * 100)}% agree)` : v.max ? `${inr(v.min)}–${inr(v.max)}${v.item ? " for " + v.item : ""}` : JSON.stringify(v)) : String(v));
  app.innerHTML = `
    <h1>Your preferences</h1>
    <p class="muted">Everything LifeOS uses to personalise research. <b>Explicit</b> = you said it. <b>Inferred</b> = learned from repeated signals; it counts for less and never replaces what you said. Edit anything.</p>
    ${Object.entries(groups).map(([scope, rows]) => `
      <div class="card" style="margin-top:16px"><h2>${esc(scope === "global" ? "Everywhere" : ({ "fashion.bridal": "Bridal fashion", "events.venue": "Wedding venues" }[scope] || human(scope)))}</h2>
      ${rows.map((r) => `<div class="pref-row">
        <div><div class="row"><b>${esc(human(r.key))}</b>${kindChip(r.kind)}<small class="muted">confidence ${Math.round(r.confidence * 100)}%</small></div>
          <div>${esc(show(r.value))}</div><small class="muted">${esc(r.provenance)}</small></div>
        <div class="row">${r.kind === "inferred" ? `<button class="btn small primary" data-confirm="${r.id}">Confirm</button><button class="btn small" data-dismiss="${r.id}">Dismiss</button>` : `<button class="btn small" data-edit="${r.id}">Edit</button><button class="btn small ghost" data-dismiss="${r.id}">Remove</button>`}</div>
      </div>`).join("")}</div>`).join("") || `<p class="empty">No preferences yet.</p>`}
    <form id="addpref" class="card grid cols-3" style="margin-top:16px">
      <div><label>Scope</label><input name="scope" value="fashion.bridal"></div>
      <div><label>Key</label><input name="key" placeholder="e.g. fabric or colour_avoid"></div>
      <div><label>Values (comma-separated)</label><input name="value" placeholder="e.g. velvet, raw_silk"></div>
      <div class="row" style="grid-column:1/-1"><span class="spacer"></span><button class="btn primary">Add preference</button></div>
    </form>`;
  app.querySelectorAll("[data-confirm]").forEach((b) => b.addEventListener("click", async () => { await api(`/preferences/${b.dataset.confirm}/confirm`, { method: "POST", body: {} }); toast("Confirmed as explicit"); viewPreferences(); }));
  app.querySelectorAll("[data-dismiss]").forEach((b) => b.addEventListener("click", async () => { await api(`/preferences/${b.dataset.dismiss}`, { method: "PATCH", body: { active: 0 } }); toast("Removed"); viewPreferences(); }));
  app.querySelectorAll("[data-edit]").forEach((b) => b.addEventListener("click", async () => {
    const r = preferences.find((x) => x.id === b.dataset.edit);
    const cur = JSON.stringify(r.value);
    const v = prompt(`Edit ${human(r.key)} (JSON, e.g. ["vintage","mughal"] or {"min":100000,"max":175000})`, cur);
    if (v === null || v === cur) return;
    try { await api(`/preferences/${r.id}`, { method: "PATCH", body: { value: JSON.parse(v) } }); toast("Saved — scores recalculated"); viewPreferences(); }
    catch (e) { toast("Not valid JSON: " + e.message); }
  }));
  $("#addpref").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    await api("/preferences", { method: "POST", body: { scope: f.scope.value, key: f.key.value.trim(), value: f.value.value.split(",").map((x) => x.trim()).filter(Boolean) } });
    toast("Added"); viewPreferences();
  });
}

// ---------- wellness ----------
const WDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const WDAY_LABEL = { mon: "Mon", tue: "Tue", wed: "Wed", thu: "Thu", fri: "Fri", sat: "Sat", sun: "Sun" };
const srcLink = (s) => (s ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>` : "");

async function viewWellness(day) {
  const [o, plan, questions] = await Promise.all([api("/wellness"), api(`/wellness/day?day=${encodeURIComponent(day)}`), api("/wellness/questions")]);
  const win = (ws) => (ws || []).map((w) => o.windows[w] || human(w)).join(", ");
  const dayBtn = (d, label) => `<a class="btn small ${day === d ? "primary" : ""}" href="#/wellness/${d}">${label}</a>`;
  const entry = (e) => {
    if (e.type !== "dose") return `<div class="w-row w-${e.type}"><span class="w-time">${esc(e.time)}</span><span>${esc(e.label)}</span>${(e.tags || []).map((t) => `<span class="chip">${esc(human(t))}</span>`).join("")}</div>`;
    return `<div class="w-row w-dose ${e.conflicts.length ? "w-clash" : ""}"><span class="w-time">${esc(e.time)}</span>
      <div><b>● ${esc(e.label)}</b> ${e.dose ? `<small>${esc(e.dose)}</small>` : ""} ${e.kind === "medication" ? `<span class="chip accent">medication</span>` : ""}
        <ul class="w-reasons">${e.reasons.map((r) => `<li>${esc(r.text)}${r.source ? ` <small class="muted" title="${esc(r.why)}">· ${srcLink(r.source)}</small>` : ""}</li>`).join("")}
        ${e.conflicts.map((c) => `<li class="w-warn">⚠ ${esc(c.detail)}${c.rule_free_time ? ` Every rule would hold at ${esc(c.rule_free_time)}.` : ""} Ask your doctor. <small>· ${srcLink(c.source)}</small></li>`).join("")}</ul></div></div>`;
  };
  app.innerHTML = `
    <h1>Wellness</h1>
    <div class="notice">${esc(o.disclaimer)} Your data stays in the local database on this computer.</div>
    <form id="wgoal" class="card" style="margin-top:16px">
      <label>Add a goal in your own words</label>
      <div class="row"><input name="text" style="flex:1" placeholder="e.g. start taking Ferric Glow every morning"><button class="btn primary">Draft</button></div>
      <div id="wdrafts">${o.drafts.map(draftCard).join("")}</div>
    </form>
    <div class="grid w-grid" style="margin-top:16px">
      <div class="card"><h2>Routine</h2>
        <div class="row">${dayBtn("today", "Today")}${dayBtn("tomorrow", "Tomorrow")}${WDAYS.map((d) => dayBtn(d, WDAY_LABEL[d])).join("")}</div>
        <p class="muted">${esc(WDAY_LABEL[plan.day])} ${esc(plan.date || "")}</p>
        ${plan.timeline.map(entry).join("")}
        ${plan.notes.map((n) => `<p class="muted"><small>${esc(n)}</small></p>`).join("")}
      </div>
      <div>
        <div class="card"><h2>Questions for my doctor</h2>
          ${questions.map((q) => `<div class="finding">${esc(q.question)}${q.days.length && q.days.length < 7 ? ` <small class="muted">(${q.days.map((d) => WDAY_LABEL[d]).join(", ")})</small>` : ""}${q.source ? `<div class="meta">${esc(q.why)} ${srcLink(q.source)}</div>` : ""}</div>`).join("") || `<p class="muted">Nothing to ask right now.</p>`}
        </div>
        <div class="card" style="margin-top:16px"><h2>What I take</h2>
          ${o.items.map((i) => `<div class="pref-row"><div><b>${esc(i.name)}</b> ${i.dose ? esc(i.dose) : ""} <span class="chip ${i.active ? "good" : ""}">${i.active ? esc(i.kind) : "stopped"}</span>
            <div><small>${esc(win(i.windows))}${i.fixed_time ? " · fixed " + esc(i.fixed_time) : ""}${i.days.length < 7 ? " · " + i.days.map((d) => WDAY_LABEL[WDAYS[d]]).join(", ") : ""}${i.end_date ? " · until " + esc(i.end_date) : ""}</small></div>
            <small class="muted">contains: ${i.tags.length ? esc(i.tags.map(human).join(", ")) : "unknown"}${i.tags_basis === "name_match" ? " (guessed from the name)" : ""} · ${esc(i.provenance || "")}</small></div>
            ${i.active ? `<div class="row"><button type="button" class="btn small" data-wedit="${i.id}">Edit</button><button type="button" class="btn small ghost" data-wstop="${i.id}">Stop</button></div>` : ""}</div>`).join("") || `<p class="muted">Nothing yet. Add a goal above.</p>`}
        </div>
        <form id="wdiet" class="card" style="margin-top:16px"><h2>Diet plan</h2>
          ${o.diet ? `<p class="muted">Using <b>${esc(o.diet.label)}</b> (${esc(o.diet.source)}), loaded ${esc(o.diet.created_at.slice(0, 10))}.${o.diet.unparsed.length ? ` ${o.diet.unparsed.length} line(s) without a time were not used.` : ""}</p>` : `<p class="muted">No plan yet. Meal times are assumed until you add one.</p>`}
          <textarea name="text" rows="6" style="width:100%" placeholder="Daily&#10;7:00 Warm water with lemon&#10;8:30 Breakfast: besan chilla, green tea&#10;Monday&#10;1:30 pm Lunch: dal, rice, curd"></textarea>
          <div class="row"><span class="spacer"></span><button class="btn primary">Load plan</button></div>
        </form>
        <form id="wset" class="card grid cols-3" style="margin-top:16px">
          <div><label>Wake up</label><input name="wake" value="${esc(o.settings.wake)}"></div>
          <div><label>Sleep</label><input name="sleep" value="${esc(o.settings.sleep)}"></div>
          <div class="row"><button class="btn">Save</button></div>
        </form>
      </div>
    </div>`;
  const reload = () => viewWellness(day);
  $("#wgoal").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const t = ev.target.text.value.trim();
    if (!t) return;
    await api("/wellness/goals", { method: "POST", body: { text: t } });
    reload();
  });
  app.querySelectorAll("[data-gsave]").forEach((b) => b.addEventListener("click", async () => {
    const box = b.closest(".w-draft");
    const val = (n) => box.querySelector(`[name=${n}]`).value.trim();
    const list = (n) => val(n).split(",").map((x) => x.trim().toLowerCase().replace(/ +/g, "_")).filter(Boolean);
    const edits = { name: val("name"), dose: val("dose") || null, windows: list("windows"), tags: list("tags"), fixed_time: val("fixed_time") || null };
    try { await api(`/wellness/goals/${b.dataset.gsave}/confirm`, { method: "POST", body: { edits } }); toast("Saved, routine updated"); reload(); }
    catch (e) { toast(e.message); }
  }));
  app.querySelectorAll("[data-gdrop]").forEach((b) => b.addEventListener("click", async () => { await api(`/wellness/goals/${b.dataset.gdrop}/dismiss`, { method: "POST", body: {} }); reload(); }));
  app.querySelectorAll("[data-wstop]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/wellness/items/${b.dataset.wstop}`, { method: "PATCH", body: { active: false, end_date: new Date().toISOString().slice(0, 10) } });
    toast("Stopped"); reload();
  }));
  app.querySelectorAll("[data-wedit]").forEach((b) => b.addEventListener("click", async () => {
    const i = o.items.find((x) => x.id === b.dataset.wedit);
    const v = prompt(`What does ${i.name} contain? Comma-separated, from: ${o.ingredient_tags.map(human).join(", ")}`, i.tags.map(human).join(", "));
    if (v === null) return;
    const tags = v.split(",").map((x) => x.trim().toLowerCase().replace(/ +/g, "_")).filter(Boolean);
    try { await api(`/wellness/items/${i.id}`, { method: "PATCH", body: { tags } }); toast("Saved"); reload(); } catch (e) { toast(e.message); }
  }));
  $("#wdiet").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/wellness/diet", { method: "POST", body: { text: ev.target.text.value } }); toast("Plan loaded, routine rebuilt"); reload(); }
    catch (e) { toast(e.message); }
  });
  $("#wset").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { await api("/wellness/settings", { method: "POST", body: { wake: ev.target.wake.value, sleep: ev.target.sleep.value } }); toast("Saved"); reload(); }
    catch (e) { toast(e.message); }
  });
}

function draftCard(g) {
  const d = g.payload;
  const verb = { start: "Start", stop: "Stop", change: "Change" }[d.action] || d.action;
  return `<div class="w-draft card" style="margin-top:12px">
    <div class="row"><span class="chip accent">${esc(verb)}</span><small class="muted">“${esc(g.text)}”</small></div>
    <div class="grid cols-3" style="margin-top:8px">
      <div><label>Name</label><input name="name" value="${esc(d.name)}"></div>
      <div><label>Dose</label><input name="dose" value="${esc(d.dose || "")}"></div>
      <div><label>When (windows)</label><input name="windows" value="${esc((d.windows || []).map(human).join(", "))}"></div>
      <div><label>Contains</label><input name="tags" value="${esc((d.tags || []).map(human).join(", "))}"></div>
      <div><label>Fixed time (if your doctor gave one)</label><input name="fixed_time" placeholder="e.g. 07:00"></div>
    </div>
    ${(d.assumptions || []).map((a) => `<p class="muted"><small>${esc(a)}</small></p>`).join("")}
    <div class="row"><span class="spacer"></span><button type="button" class="btn small ghost" data-gdrop="${g.id}">Discard</button><button type="button" class="btn small primary" data-gsave="${g.id}">Save</button></div>
  </div>`;
}

// ---------- history ----------
async function viewHistory() {
  const h = await api("/history");
  app.innerHTML = `
    <h1>History</h1>
    <p class="muted">Decisions are kept across projects so future research can use them.</p>
    <div class="card"><h2>Decisions</h2>${h.decisions.map((d) => `<div class="finding"><b>${esc(human(d.decision))}</b> ${d.entity_name ? "· " + esc(d.entity_name) : ""} ${d.note ? "— " + esc(d.note) : ""}<div class="meta">${esc(d.project_name || "")} · ${esc(d.created_at)}</div></div>`).join("") || `<p class="muted">None yet.</p>`}</div>
    <div class="card" style="margin-top:16px"><h2>Research runs</h2>${h.runs.map((r) => `<div class="finding"><b>${esc(r.project_name)}</b> · ${esc(r.kind)} · ${esc(r.status)}<div class="meta">${esc(r.created_at)}</div></div>`).join("")}</div>`;
}

api("/health").then((h) => ($("#providers").textContent = `AI: ${h.llm} · Search: ${h.search} · Places: ${h.places}`)).catch(() => {});
router();
