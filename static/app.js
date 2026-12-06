const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const PLATFORM_ORDER = ["instagram", "facebook", "tiktok", "youtube", "threads", "pinterest", "linkedin", "twitter", "x", "bluesky"];
const PLATFORM_NAME = { instagram: "Instagram", facebook: "Facebook", tiktok: "TikTok", youtube: "YouTube", threads: "Threads", pinterest: "Pinterest", linkedin: "LinkedIn", twitter: "X", x: "X", bluesky: "Bluesky" };
const ICON = { instagram: "IG", tiktok: "TT", facebook: "FB", youtube: "YT", threads: "TH", linkedin: "IN", twitter: "X", pinterest: "PIN", bluesky: "BS" };
const PROMPT_KEYS = [
  ["system", "System (brand brief)", "Sent with every request. Describes who the AI writes for."],
  ["carousel", "Carousel", "Instructions for carousels. The slide JSON format is added after it automatically."],
  ["video", "Reel / video", "Instructions for 9:16 reels: hook, scenes, voiceover."],
  ["image", "Single image", "Instructions for single-image posts."],
  ["product", "Product", "Instructions for product posts: which design from your library, which scenes, and the caption."],
  ["poster", "Map poster", "Instructions for map-poster posts: which city or race, theme, layout, mockup and caption."],
  ["topic_new", "Topic: auto", "Becomes {{topic_line}} when you leave the topic empty."],
  ["topic_given", "Topic: given", "Becomes {{topic_line}} when you type a topic."],
  ["image_suffix", "Image style suffix", "Added to every AI image prompt the model writes."],
];
let S = { profiles: [], autopilot: { slots: [] }, accounts: [], config: {}, music: [], prompt_defaults: {}, prompt_vars: {}, schemas: {} };
let pickedProduct = null, fmt = "poster", qStatus = "draft", poll = null, curProfile = null, draft = null, prKey = "system";

async function api(path, opts = {}) {
  const isForm = opts.body instanceof FormData;
  const r = await fetch(path, { ...opts, headers: isForm ? {} : { "Content-Type": "application/json" }, body: opts.body && !isForm && typeof opts.body !== "string" ? JSON.stringify(opts.body) : opts.body });
  if (r.status === 401) location.href = "/login";
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || r.statusText);
  return d;
}
function toast(msg, bad) { const t = $("#toast"); t.textContent = msg; t.className = "toast show" + (bad ? " bad" : ""); clearTimeout(t._h); t._h = setTimeout(() => t.className = "toast", 3800); }
const fmtDate = iso => iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
const localInput = iso => { const d = iso ? new Date(iso) : new Date(Date.now() + 3600e3); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16); };
const toIso = v => v ? new Date(v).toISOString().replace(/\.\d+Z$/, "Z") : null;
const profById = id => S.profiles.find(p => p.id === +id);
const accIcons = list => (list || []).map(a => ICON[a.platform] || a.platform).join(" · ");

function accountChips(el, selected, opts = {}) {
  // Grouped by platform (Instagram first), then by name inside each platform.
  const rank = pl => { const i = PLATFORM_ORDER.indexOf(pl); return i < 0 ? PLATFORM_ORDER.length : i; };
  const list = [...S.accounts].sort((a, b) => rank(a.platform) - rank(b.platform) || String(a.platform).localeCompare(String(b.platform)) || String(a.name).localeCompare(String(b.name)));
  const groups = [];
  for (const a of list) { const g = groups[groups.length - 1]; if (g && g.platform === a.platform) g.items.push(a); else groups.push({ platform: a.platform, items: [a] }); }
  const chip = a => `<span class="chip ${selected.includes(a.id) ? "on" : ""}" data-id="${esc(a.id)}"><b>${ICON[a.platform] || esc(a.platform)}</b> ${esc(a.name)}</span>`;
  el.innerHTML = list.length ? groups.map(g => `<div class="chip-group"><span class="chip-group__label">${esc(PLATFORM_NAME[g.platform] || g.platform)}</span><div class="chip-group__items">${g.items.map(chip).join("")}</div></div>`).join("")
    : `<span class="muted">No channels yet. Go to <a href="#" onclick="tab('setup');return false">Setup</a> and sync from Postiz.</span>`;
  $$(".chip", el).forEach(c => c.onclick = () => { if (opts.readonly) return; c.classList.toggle("on"); opts.onChange?.(); });
}
const chosen = el => $$(".chip.on", el).map(c => c.dataset.id);
const profileOptions = (sel, withAll) => (withAll ? `<option value="">All profiles</option>` : "") + S.profiles.map(p => `<option value="${p.id}" ${+sel === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("");

// ---------------------------------------------------------------- tabs
function tab(name) {
  $$("nav button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  $("#pageTitle").textContent = { create: "Create", queue: "Queue", autopilot: "Autopilot", profiles: "Profiles & Prompts", setup: "Setup" }[name];
  $$("main > section").forEach(s => s.classList.toggle("hide", s.id !== "tab-" + name));
  if (name === "queue") loadPosts();
  if (name === "create") loadRecent();
}
$$("nav button").forEach(b => b.onclick = () => tab(b.dataset.tab));
$("#themeBtn").onclick = () => { const t = document.documentElement.dataset.theme === "light" ? "dark" : "light"; document.documentElement.dataset.theme = t; try { localStorage.setItem("theme", t); } catch (e) {} };

async function loadState(keepProfile = true) {
  S = await api("/api/state");
  if (!S.config.password) $("#logoutLink").classList.add("hide");
  $("#apPill").textContent = S.autopilot.enabled ? (S.autopilot.auto_approve ? "Autopilot: auto-publish" : "Autopilot: review mode") : "Autopilot off";
  $("#apPill").className = "pill" + (S.autopilot.enabled ? " ok" : "");
  startTimer();
  $("#alerts").innerHTML = (S.alerts || []).map(a => `<div class="note bad alert">⚠️ <b>${esc(a.title)}</b> · ${esc(a.message)} <a href="#" data-dismiss="${esc(a.key)}">Dismiss</a></div>`).join("");
  $$("#alerts a[data-dismiss]").forEach(x => x.onclick = async e => { e.preventDefault(); await api(`/api/alerts/${x.dataset.dismiss}/dismiss`, { method: "POST" }); loadState(); });
  const cp = $("#cProfile").value;
  $("#cProfile").innerHTML = profileOptions(cp || S.profiles[0]?.id);
  $("#qProfile").innerHTML = profileOptions($("#qProfile").value, true);
  syncCreateAccounts();
  if (!keepProfile || !profById(curProfile)) curProfile = S.profiles[0]?.id;
  renderProfiles(); renderAutopilot(); renderSetup(); renderPosterOptions(); renderRoutes(); renderProducts();
  if (!window._fmtInit) { window._fmtInit = true; selectFormat(profById($("#cProfile").value)?.brand.default_format || "poster"); }
}

// ---------------------------------------------------------------- autopilot countdown
let timerH = null;
function startTimer() {
  clearInterval(timerH);
  const n = S.autopilot_next, el = $("#apTimer");
  if (!n) { el.classList.add("hide"); return; }
  el.classList.remove("hide");
  el.title = `Next: ${n.profile} · ${n.format} ${n.output} · ${n.local} (${S.config.timezone})${n.auto_publish ? " · auto-publish" : " · goes to review"}`;
  el.onclick = () => tab("autopilot");
  const at = new Date(n.at).getTime();
  const fmtT = ms => {
    const s = Math.max(0, Math.floor(ms / 1000)), d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60), sec = s % 60;
    return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${String(m).padStart(2, "0")}m ${String(sec).padStart(2, "0")}s` : `${m}m ${String(sec).padStart(2, "0")}s`;
  };
  const tickT = () => {
    const left = at - Date.now();
    if (left <= 0) {
      el.innerHTML = `⏱ <b>Generating now</b> · ${esc(n.format)} ${esc(n.output)}`;
      if (left < -60000) { clearInterval(timerH); loadState().catch(() => {}); }
      return;
    }
    el.innerHTML = `⏱ Next post in <b>${fmtT(left)}</b> · ${esc(n.local)} · ${esc(n.format)}`;
  };
  tickT(); timerH = setInterval(tickT, 1000);
}

// ---------------------------------------------------------------- create
function syncCreateAccounts() { const p = profById($("#cProfile").value); accountChips($("#cAccounts"), (p?.accounts || []).map(a => a.id)); }
$("#cProfile").onchange = () => { syncCreateAccounts(); renderPosterOptions(); selectFormat(profById($("#cProfile").value)?.brand.default_format || "poster"); };
function selectFormat(v) { const b = $(`#fmtSeg button[data-v="${v}"]`); if (b) b.onclick(); }
$$("#fmtSeg button").forEach(b => b.onclick = () => {
  fmt = b.dataset.v; $$("#fmtSeg button").forEach(x => x.classList.toggle("on", x === b));
  $("#optSlides").classList.toggle("hide", fmt !== "carousel"); $("#optStyle").classList.toggle("hide", fmt !== "carousel");
  $("#optScenes").classList.toggle("hide", fmt !== "video"); $("#optVoice").classList.toggle("hide", fmt !== "video");
  $("#optPoster").classList.toggle("hide", fmt !== "poster"); $("#optGeneric").classList.toggle("hide", ["poster", "product"].includes(fmt));
  $("#optProduct").classList.toggle("hide", fmt !== "product");
  const up = fmt === "upload";
  $("#optUpload").classList.toggle("hide", !up); $("#cTopicW").classList.toggle("hide", up); $("#cCountW").classList.toggle("hide", up);
  if (up) $("#optGeneric").classList.add("hide");
  $("#cGo").textContent = up ? "Create post" : "Generate";
  $("#cMode").options[0].text = up ? "Save it, I review it in the Queue" : "Generate, then I review it";
  $("#cMode").options[1].text = up ? "Publish right away" : "Generate and publish right away";
  $("#cMode").options[2].text = up ? "Schedule for…" : "Generate and schedule for…";
  if (typeof syncStory === "function") { const so = $("#storyOpts"); (fmt === "poster" ? $("#optPoster") : $("#optProduct")).appendChild(so); syncStory(); }
});
$("#pzSubject").onchange = () => { const v = $("#pzSubject").value; $("#pzRouteW").classList.toggle("hide", v !== "route"); $("#pzPeakW").classList.toggle("hide", v !== "peak"); $("#pzPlaceW").classList.toggle("hide", v === "route" || v === "peak"); };
function renderPosterOptions() {
  const po = S.poster_options || { themes: {}, layouts: {}, scenes: {} };
  const opt = (obj, label) => `<option value="auto">AI picks</option>` + Object.entries(obj).map(([k, v]) => `<option value="${esc(k)}">${esc(label ? k : v)}</option>`).join("");
  $("#pzTheme").innerHTML = opt(po.themes); $("#pzLayout").innerHTML = opt(po.layouts, true); $("#pzScene").innerHTML = opt(po.scenes, true);
  $("#pzRoute").innerHTML = (S.routes || []).map(r => `<option value="${r.id}">${esc(r.name)} · ${r.distance_km} km</option>`).join("") || `<option value="">No routes yet: add one in Setup</option>`;
  const p = profById($("#cProfile").value);
  $("#pzPlaces").innerHTML = ((p?.brand.places) || []).map(x => `<option>${esc(x)}</option>`).join("");
  $("#pzPeaks").innerHTML = ((p?.brand.peaks) || []).map(x => `<option>${esc(String(x).split("|")[0].trim())}</option>`).join("");
}
$("#cMode").onchange = e => { $("#cAtWrap").classList.toggle("hide", e.target.value !== "at"); if (e.target.value === "at" && !$("#cAt").value) $("#cAt").value = localInput(); };
// ---------------------------------------------------------------- my content (own photos / video)
let uFiles = [];
function setUploads(list) {
  const all = [...list];
  const vids = all.filter(f => f.type.startsWith("video") || /\.(mp4|mov|m4v)$/i.test(f.name));
  if (vids.length && all.length > 1) { toast("Choose either one video, or up to 10 photos", true); return; }
  if (all.length > 10) { toast("10 photos at most", true); return; }
  uFiles = all;
  $("#uDropTxt").textContent = all.length ? (vids.length ? "1 video · Reel" : `${all.length} photo(s)${all.length > 1 ? " · carousel" : ""}`) + " · tap to change" : "Tap to choose files, or drop them here";
  $("#uPrev").innerHTML = all.map(f => { const u = URL.createObjectURL(f); return f.type.startsWith("video") || /\.(mp4|mov|m4v)$/i.test(f.name) ? `<video src="${u}" muted playsinline controls></video>` : `<img src="${u}">`; }).join("");
}
$("#uFiles").onchange = e => setUploads(e.target.files);
$("#uDrop").ondragover = e => { e.preventDefault(); $("#uDrop").classList.add("over"); };
$("#uDrop").ondragleave = () => $("#uDrop").classList.remove("over");
$("#uDrop").ondrop = e => { e.preventDefault(); $("#uDrop").classList.remove("over"); setUploads(e.dataTransfer.files); };
$("#uAi").onclick = async () => {
  const about = $("#uAbout").value.trim();
  if (!about) return toast("Describe the photo or video first", true);
  const isVid = uFiles.some(f => f.type.startsWith("video") || /\.(mp4|mov|m4v)$/i.test(f.name));
  const kind = $("#uType").value === "story" ? "story" : isVid ? "video" : uFiles.length > 1 ? "carousel" : "photo";
  $("#uAi").disabled = true; $("#uAi").textContent = "Writing…";
  try { const r = await api("/api/caption", { method: "POST", body: { profile_id: +$("#cProfile").value, about, kind } }); $("#uCap").value = r.caption; toast("Caption ready: edit it as you like"); }
  catch (e) { toast(e.message, true); } finally { $("#uAi").disabled = false; $("#uAi").textContent = "✨ Write caption"; }
};
async function createUpload() {
  const mode = $("#cMode").value, accounts = chosen($("#cAccounts"));
  if (!uFiles.length) return toast("Add your photos or video first", true);
  if (mode !== "review" && !accounts.length) return toast("Pick at least one account to publish to", true);
  if (mode !== "review" && $("#uType").value !== "story" && !$("#uCap").value.trim()) return toast("Write a caption first (or tap ✨ Write caption)", true);
  const fd = new FormData();
  uFiles.forEach(f => fd.append("files", f));
  fd.append("profile_id", $("#cProfile").value); fd.append("caption", $("#uCap").value); fd.append("accounts", JSON.stringify(accounts));
  fd.append("mode", mode); fd.append("post_type", $("#uType").value); fd.append("topic", $("#uAbout").value.trim());
  if (mode === "at") fd.append("scheduled_at", toIso($("#cAt").value) || "");
  $("#cGo").disabled = true; $("#cGo").textContent = "Uploading…";
  try {
    await api("/api/posts/upload", { method: "POST", body: fd });
    toast(mode === "review" ? "Saved: it's in the Queue, To review" : mode === "now" ? "Publishing within 30 s" : "Scheduled");
    setUploads([]); $("#uFiles").value = ""; $("#uCap").value = ""; $("#uAbout").value = ""; loadRecent();
  } catch (e) { toast(e.message, true); } finally { $("#cGo").disabled = false; $("#cGo").textContent = "Create post"; }
}

$("#cGo").onclick = async () => {
  if (fmt === "upload") return createUpload();
  const mode = $("#cMode").value, accounts = chosen($("#cAccounts"));
  if (mode !== "review" && !accounts.length) return toast("Pick at least one account to auto-publish", true);
  const body = {
    profile_id: +$("#cProfile").value, format: fmt, topic: $("#cTopic").value, count: +$("#cCount").value || 1, accounts,
    options: fmt === "product" ? { product_id: pickedProduct || "", mode: $("#pdMode").value, output: $("#pdOutput").value, voiceover: false, scenario: $("#stScenario").value, motion: $("#stMotion").value } : fmt === "poster"
      ? { subject: $("#pzSubject").value, place: ["route", "peak"].includes($("#pzSubject").value) ? "" : $("#pzPlace").value.trim(), peak: $("#pzSubject").value === "peak" ? $("#pzPeak").value.trim() : "", route_id: $("#pzSubject").value === "route" ? $("#pzRoute").value : "",
          theme: $("#pzTheme").value, layout: $("#pzLayout").value, scene: $("#pzScene").value, output: $("#pzOutput").value, voiceover: false, scenario: $("#stScenario").value, motion: $("#stMotion").value }
      : { slides: +$("#cSlides").value, scenes: +$("#cScenes").value, carousel_style: $("#cStyle").value, voiceover: $("#cVoice").value === "1" },
    auto_approve: mode !== "review", scheduled_at: mode === "at" ? toIso($("#cAt").value) : null,
  };
  $("#cGo").disabled = true;
  try { const r = await api("/api/posts", { method: "POST", body }); toast(`Generating ${r.ids.length} post(s). This usually takes 30 to 120 s`); $("#cTopic").value = ""; loadRecent(); }
  catch (e) { toast(e.message, true); } finally { $("#cGo").disabled = false; }
};

const isVid = p => p.format === "video" || (p.media || []).some(f => /\.mp4$/i.test(f));
function thumb(p) {
  if (!p.media?.length) return "";
  return `/media/post_${p.id}/${isVid(p) ? "cover.jpg" : p.media[0]}?v=${encodeURIComponent(p.updated_at)}`;
}
function badge(p) { return `<span class="badge st-${p.status}">${["generating", "publishing"].includes(p.status) ? '<span class="spin"></span> ' : ""}${{ draft: "to review", published: "sent" }[p.status] || p.status}</span>`; }
function card(p) {
  const when = p.status === "published" ? "Sent " + fmtDate(p.published_at) : p.status === "scheduled" ? "⏰ " + fmtDate(p.scheduled_at) : fmtDate(p.created_at);
  const busy = ["generating", "publishing"].includes(p.status);
  return `<div class="post" data-id="${p.id}"><div class="thumb" style="background-image:url('${thumb(p)}')">${badge(p)}<span class="badge fmt">${p.format === "upload" ? "my content" : p.format}${p.source === "autopilot" ? " · auto" : ""}</span>${busy ? "" : `<input type="checkbox" class="pick" title="Select"><button class="del" title="Delete">✕</button>`}</div>
    <div class="meta"><div class="t">${esc(p.topic || "…")}</div><div class="s">${esc(profById(p.profile_id)?.name || "deleted profile")} · ${esc(accIcons(p.accounts) || "no accounts")}</div><div class="s">${esc(when)}</div>${p.error ? `<div class="s st-failed">${esc(p.error).slice(0, 140)}</div>` : ""}</div></div>`;
}
function bindCards(el) {
  $$(".post", el).forEach(c => {
    c.onclick = () => openPost(+c.dataset.id);
    const pick = $(".pick", c), del = $(".del", c);
    if (pick) pick.onclick = e => { e.stopPropagation(); c.classList.toggle("sel", pick.checked); updateBulk(); };
    if (del) del.onclick = async e => {
      e.stopPropagation();
      if (!confirm("Delete this post?")) return;
      try { await api("/api/posts/" + c.dataset.id, { method: "DELETE" }); c.remove(); toast("Deleted"); updateBulk(); } catch (er) { toast(er.message, true); }
    };
  });
}
function updateBulk() {
  const n = $$("#posts .pick:checked").length;
  $("#qDel").disabled = !n; $("#qDel").textContent = n ? `Delete selected (${n})` : "Delete selected";
  const all = $$("#posts .pick"); $("#qAll").checked = all.length > 0 && n === all.length;
}
$("#qAll").onchange = () => { $$("#posts .pick").forEach(p => { p.checked = $("#qAll").checked; p.closest(".post").classList.toggle("sel", p.checked); }); updateBulk(); };
$("#qDel").onclick = async () => {
  const ids = $$("#posts .pick:checked").map(p => +p.closest(".post").dataset.id);
  if (!ids.length || !confirm(`Delete ${ids.length} post(s)? This cannot be undone.`)) return;
  try {
    const r = await api("/api/posts/delete", { method: "POST", body: { ids } });
    toast(`${r.deleted.length} deleted` + (r.busy.length ? `, ${r.busy.length} busy (try again shortly)` : ""));
    $("#qAll").checked = false; loadPosts();
  } catch (e) { toast(e.message, true); }
};
function schedulePoll(list) { clearTimeout(poll); if (list.some(p => ["generating", "publishing"].includes(p.status))) poll = setTimeout(refresh, 4000); }

async function loadRecent() {
  const { posts } = await api("/api/posts");
  const list = posts.slice(0, 6);
  $("#recent").innerHTML = list.length ? `<div class="posts">${list.map(card).join("")}</div>` : `<div class="empty">Nothing yet. Generate your first post.</div>`;
  bindCards($("#recent")); schedulePoll(list);
}

// ---------------------------------------------------------------- queue
$$("#qFilter button").forEach(b => b.onclick = () => { qStatus = b.dataset.s; $$("#qFilter button").forEach(x => x.classList.toggle("on", x === b)); loadPosts(); });
$("#qProfile").onchange = () => loadPosts();
async function loadPosts() {
  const qs = new URLSearchParams(); if (qStatus) qs.set("status", qStatus); if ($("#qProfile").value) qs.set("profile", $("#qProfile").value);
  const keep = new Set($$("#posts .pick:checked").map(p => p.closest(".post").dataset.id));
  const { posts } = await api("/api/posts?" + qs);
  const list = qStatus === "scheduled" ? posts.sort((a, b) => (a.scheduled_at || "").localeCompare(b.scheduled_at || "")) : posts;
  $("#posts").innerHTML = list.length ? list.map(card).join("") : `<div class="empty">Nothing here.</div>`;
  bindCards($("#posts"));
  $$("#posts .post").forEach(c => { const pk = $(".pick", c); if (pk && keep.has(c.dataset.id)) { pk.checked = true; c.classList.add("sel"); } });
  schedulePoll(list); updateBulk();
}
const refresh = () => $("#tab-queue").classList.contains("hide") ? loadRecent() : loadPosts();

// ---------------------------------------------------------------- post modal
async function openPost(id) {
  const { post: p } = await api("/api/posts/" + id);
  const m = $("#modalBody"), v = encodeURIComponent(p.updated_at);
  const media = isVid(p)
    ? (p.media?.length ? `<video src="/media/post_${p.id}/video.mp4?v=${v}" controls playsinline></video>` : "")
    : (p.media || []).map(f => `<img src="/media/post_${p.id}/${f}?v=${v}">`).join("");
  const editable = ["draft", "scheduled", "failed"].includes(p.status);
  m.innerHTML = `
    <div class="row" style="justify-content:space-between;margin-bottom:12px"><h2 style="margin:0">${esc(p.topic || "Post #" + p.id)} ${badge(p)} <span class="muted" style="font-size:13px">${esc(profById(p.profile_id)?.name || "")}</span></h2><button class="btn sm" id="mClose">Close ✕</button></div>
    ${p.error ? `<div class="note bad">${esc(p.error)}</div>` : ""}
    ${(p.warnings || []).map(w => `<div class="note">${esc(w)}</div>`).join("")}
    ${p.status === "published" ? `<div class="note ok">Sent to Postiz ${fmtDate(p.published_at)}. The Postiz calendar shows whether each account posted.</div>` : ""}
    ${p.status === "generating" ? `<div class="empty"><span class="spin"></span> Generating… this takes 30 to 120 s</div>` : ""}
    <div class="viewer">${media}</div>
    ${p.media?.length ? `<div class="grid g2" style="margin-top:16px">
      <div><div class="field"><label>Caption</label><textarea id="mCap" rows="10" ${editable ? "" : "disabled"}>${esc(p.caption)}</textarea></div>${captionCheck(p.content?.caption_check, p.content?.hook_scores)}</div>
      <div>
        <div class="field"><label>Post to</label><div class="chips" id="mAcc"></div></div>
        <div class="field"><label>Publish time</label><input type="datetime-local" id="mAt" value="${localInput(p.scheduled_at)}" ${editable ? "" : "disabled"}></div>
        <div class="row">
          ${editable ? `<button class="btn primary" id="mNow">Publish now</button><button class="btn" id="mSched">Schedule</button>` : ""}
          ${p.status === "scheduled" ? `<button class="btn" id="mUnsched">Back to review</button>` : ""}
          ${editable ? `<button class="btn" id="mSave">Save edits</button>${p.format === "upload" ? "" : `<button class="btn" id="mRegen">Regenerate</button>`}` : ""}
          ${!["generating", "publishing"].includes(p.status) ? `<button class="btn danger" id="mDel">Delete</button>` : ""}
        </div>
        ${p.result ? `<details style="margin-top:12px"><summary class="muted">Postiz response</summary><pre>${esc(JSON.stringify(p.result, null, 2))}</pre></details>` : ""}
      </div></div>` : (p.status === "failed" ? `<div class="row" style="margin-top:12px"><button class="btn" id="mRegen">Retry generation</button><button class="btn danger" id="mDel">Delete</button></div>` : "")}`;
  $("#modal").classList.add("open");
  if ($("#mAcc")) accountChips($("#mAcc"), (p.accounts || []).map(a => a.id), { readonly: !editable });
  const close = () => { $("#modal").classList.remove("open"); refresh(); };
  $("#mClose").onclick = close;
  const act = (sel, fn) => $(sel) && ($(sel).onclick = async () => { try { await fn(); } catch (e) { toast(e.message, true); } });
  const save = () => api("/api/posts/" + p.id, { method: "PATCH", body: { caption: $("#mCap").value, accounts: chosen($("#mAcc")) } });
  act("#mSave", async () => { await save(); toast("Saved"); });
  act("#mNow", async () => { await save(); await api(`/api/posts/${p.id}/approve`, { method: "POST", body: { accounts: chosen($("#mAcc")) } }); toast("Publishing within 30 s"); close(); });
  act("#mSched", async () => { await save(); await api(`/api/posts/${p.id}/approve`, { method: "POST", body: { accounts: chosen($("#mAcc")), scheduled_at: toIso($("#mAt").value) } }); toast("Scheduled"); close(); });
  act("#mUnsched", async () => { await api(`/api/posts/${p.id}/unschedule`, { method: "POST" }); toast("Moved back to review"); close(); });
  act("#mRegen", async () => { if ($("#mCap")) await save(); await api(`/api/posts/${p.id}/regenerate`, { method: "POST" }); toast("Regenerating…"); close(); });
  act("#mDel", async () => { if (!confirm("Delete this post?")) return; await api("/api/posts/" + p.id, { method: "DELETE" }); toast("Deleted"); close(); });
}
function captionCheck(c, hooks) {
  if (!c) return "";
  const cls = { READY: "ok", REVIEW: "", FIX: "bad" }[c.verdict] ?? "";
  const items = c.checks.filter(x => x.status !== "PASS").map(x => `<li><b>${esc(x.check)}</b>: ${esc(x.detail)}</li>`).join("");
  const hk = (hooks || []).map(h => `<li>${h.score} · ${esc(h.on_screen)}</li>`).join("");
  return `<details class="note ${cls}" style="margin-top:4px"><summary>Caption check: <b>${esc(c.verdict)}</b> · ${c.characters} chars · ${c.hashtags} hashtags${c.rewritten ? " · auto-rewritten" : ""}${c.humanized ? ` · ${c.humanized} AI artefacts removed` : ""}</summary>
    <div style="margin-top:8px"><small>What the feed shows before “… more”:</small><pre>${esc(c.visible)}</pre>${items ? `<ul>${items}</ul>` : ""}
    ${hk ? `<small>Reel hook candidates (best first):</small><ul>${hk}</ul>` : ""}</div></details>`;
}
$("#modal").onclick = e => { if (e.target.id === "modal") { $("#modal").classList.remove("open"); refresh(); } };

// ---------------------------------------------------------------- autopilot
function renderAutopilot() {
  const ap = S.autopilot; $("#apEnabled").checked = !!ap.enabled; $("#apAuto").checked = !!ap.auto_approve; $("#tzName").textContent = S.config.timezone;
  $("#slots").innerHTML = (ap.slots || []).map((s, i) => `<tr data-i="${i}">
    <td><select class="sProf">${profileOptions(s.profile_id || S.profiles[0]?.id)}</select></td>
    <td><div class="days">${DAYS.map((d, k) => `<span class="${(s.days || []).includes(k) ? "on" : ""}" data-k="${k}">${d.slice(0, 2)}</span>`).join("")}</div></td>
    <td><input type="time" class="sTime" value="${esc(s.time || "10:00")}"></td>
    <td><select class="sFmt">${["product", "poster", "carousel", "video", "image"].map(f => `<option ${s.format === f ? "selected" : ""}>${f}</option>`).join("")}</select>
      <select class="sOut" style="margin-top:6px">${[["carousel", "carousel"], ["single", "single image"], ["reel", "reel"], ["story", "story reel"]].map(([v, l]) => `<option value="${v}" ${(s.output || "carousel") === v ? "selected" : ""}>${l}</option>`).join("")}</select></td>
    <td><div class="chips sAcc"></div></td>
    <td><input class="sHint" value="${esc(s.topic_hint || "")}" placeholder="optional"></td>
    <td><button class="btn sm sRun">Run now</button> <button class="btn sm danger sDel">✕</button></td></tr>`).join("")
    || `<tr><td colspan="7" class="muted">No slots yet.</td></tr>`;
  $$("#slots tr[data-i]").forEach(tr => {
    const s = ap.slots[+tr.dataset.i];
    accountChips($(".sAcc", tr), s.accounts || []);
    $$(".days span", tr).forEach(d => d.onclick = () => d.classList.toggle("on"));
    $(".sDel", tr).onclick = () => { collectSlots(); S.autopilot.slots.splice(+tr.dataset.i, 1); renderAutopilot(); };
    $(".sRun", tr).onclick = async () => { try { await saveAp(true); const r = await api(`/api/autopilot/run/${tr.dataset.i}`, { method: "POST" }); toast(`Post #${r.id} is being generated. It will appear in To review.`); } catch (e) { toast(e.message, true); } };
  });
}
function collectSlots() {
  S.autopilot.slots = $$("#slots tr[data-i]").map(tr => ({
    profile_id: +$(".sProf", tr).value, days: $$(".days span.on", tr).map(d => +d.dataset.k), time: $(".sTime", tr).value,
    format: $(".sFmt", tr).value, output: $(".sOut", tr).value, accounts: chosen($(".sAcc", tr)), topic_hint: $(".sHint", tr).value,
  }));
}
async function saveAp(silent) {
  collectSlots(); S.autopilot.enabled = $("#apEnabled").checked; S.autopilot.auto_approve = $("#apAuto").checked;
  await api("/api/autopilot", { method: "PUT", body: S.autopilot }); if (!silent) { toast("Autopilot saved"); loadState(); }
}
$("#apSave").onclick = () => saveAp().catch(e => toast(e.message, true));
$("#apAdd").onclick = () => { collectSlots(); S.autopilot.slots.push({ profile_id: S.profiles[0]?.id, days: [0, 1, 2, 3, 4], time: "12:00", format: S.profiles[0]?.brand.default_format || "poster", accounts: [], topic_hint: "" }); renderAutopilot(); };

// ---------------------------------------------------------------- profiles
function renderProfiles() {
  $("#pList").innerHTML = S.profiles.map(p => `<div class="pi ${p.id === curProfile ? "on" : ""}" data-id="${p.id}"><b>${esc(p.name)}</b><small>${esc(p.brand.handle || "")} · ${esc(accIcons(p.accounts) || "no channels")}</small></div>`).join("");
  $$("#pList .pi").forEach(el => el.onclick = () => { if (draft?.dirty && !confirm("Discard unsaved changes?")) return; curProfile = +el.dataset.id; renderProfiles(); });
  const p = profById(curProfile); if (!p) return;
  draft = { brand: JSON.parse(JSON.stringify(p.brand)), prompts: { ...S.prompt_defaults, ...p.prompts }, dirty: false };
  $$("[data-b]").forEach(el => {
    const k = el.dataset.b, v = draft.brand[k];
    if (el.type === "checkbox") el.checked = !!v;
    else if (el.dataset.list === "1") el.value = (v || []).join("\n");
    else if (el.dataset.list === "space") el.value = (v || []).join(" ");
    else el.value = v ?? "";
  });
  $$("[data-c]").forEach(el => el.value = draft.brand.colors?.[el.dataset.c] || "#000000");
  accountChips($("#pAccounts"), p.accounts.map(a => a.id), { onChange: markDirty });
  renderPromptEditor(); markDirty(false);
}
function markDirty(v = true) { if (draft) draft.dirty = v; $("#pDirty").textContent = v ? "Unsaved changes" : ""; }
$$("[data-b],[data-c]").forEach(el => el.addEventListener("input", () => markDirty()));
$$("#pSub button").forEach(b => b.onclick = () => { $$("#pSub button").forEach(x => x.classList.toggle("on", x === b)); $$("[data-pane]").forEach(p => p.classList.toggle("hide", p.dataset.pane !== b.dataset.p)); });

function renderPromptEditor() {
  $("#prSel").innerHTML = PROMPT_KEYS.map(([k, l]) => `<button data-k="${k}" class="${k === prKey ? "on" : ""}">${l}${(draft.prompts[k] || "").trim() !== (S.prompt_defaults[k] || "").trim() ? " •" : ""}</button>`).join("");
  $$("#prSel button").forEach(b => b.onclick = () => { stashPrompt(); prKey = b.dataset.k; renderPromptEditor(); });
  const meta = PROMPT_KEYS.find(x => x[0] === prKey);
  $("#prLabel").textContent = meta[1]; $("#prHelp").textContent = meta[2];
  $("#prText").value = draft.prompts[prKey] ?? "";
  const mod = (draft.prompts[prKey] || "").trim() !== (S.prompt_defaults[prKey] || "").trim();
  $("#prMod").textContent = mod ? "customized" : "default"; $("#prMod").className = "pill" + (mod ? " mod" : "");
  const sch = S.schemas[prKey] || S.schemas[$("#tFmt").value];
  $("#prSchema").textContent = sch || "";
  $("#prVars").innerHTML = Object.entries(S.prompt_vars).map(([k, d]) => `<code title="${esc(d)}" data-v="${k}">{{${k}}}</code>`).join("");
  $$("#prVars code").forEach(c => c.onclick = () => {
    const t = $("#prText"), ins = `{{${c.dataset.v}}}`, s = t.selectionStart, e = t.selectionEnd;
    t.value = t.value.slice(0, s) + ins + t.value.slice(e); t.focus(); t.selectionStart = t.selectionEnd = s + ins.length; stashPrompt(); markDirty();
  });
}
function stashPrompt() { if (draft) draft.prompts[prKey] = $("#prText").value; }
$("#prText").addEventListener("input", () => { stashPrompt(); markDirty(); });
$("#prReset").onclick = () => { draft.prompts[prKey] = S.prompt_defaults[prKey]; renderPromptEditor(); markDirty(); };

function collectProfile() {
  const b = draft.brand;
  $$("[data-b]").forEach(el => {
    const k = el.dataset.b;
    b[k] = el.type === "checkbox" ? el.checked : el.dataset.list === "1" ? el.value.split("\n").map(s => s.trim()).filter(Boolean)
      : el.dataset.list === "space" ? el.value.split(/[\s,]+/).filter(Boolean) : el.value;
  });
  b.colors = {}; $$("[data-c]").forEach(el => b.colors[el.dataset.c] = el.value);
  stashPrompt();
  return { name: b.name, brand: b, prompts: draft.prompts, account_ids: chosen($("#pAccounts")) };
}
$("#pSave").onclick = async () => {
  try { await api(`/api/profiles/${curProfile}`, { method: "PUT", body: collectProfile() }); toast("Profile saved"); markDirty(false); await loadState(); }
  catch (e) { toast(e.message, true); }
};
$("#pNew").onclick = async () => { const name = prompt("Profile name (e.g. the Instagram account)"); if (!name) return; const r = await api("/api/profiles", { method: "POST", body: { name } }); curProfile = r.profile.id; await loadState(); toast("Profile created. Fill in its brand and channels."); };
$("#pDup").onclick = async () => { const r = await api("/api/profiles", { method: "POST", body: { copy_from: curProfile } }); curProfile = r.profile.id; await loadState(); toast("Duplicated (prompts included, channels empty)"); };
$("#pDel").onclick = async () => { if (!confirm("Delete this profile? Its posts stay in the queue.")) return; try { await api(`/api/profiles/${curProfile}`, { method: "DELETE" }); curProfile = null; await loadState(false); } catch (e) { toast(e.message, true); } };

$("#tFmt").onchange = () => renderPromptEditor();
$("#tGo").onclick = async () => {
  const body = { format: $("#tFmt").value, topic: $("#tTopic").value, prompts: (stashPrompt(), draft.prompts), options: { slides: 7, scenes: 5 } };
  $("#tGo").disabled = true; $("#tOut").innerHTML = `<p class="muted"><span class="spin"></span> Asking the model…</p>`;
  try {
    const r = await api(`/api/profiles/${curProfile}/test`, { method: "POST", body });
    const o = r.output, list = o.slides || o.scenes;
    $("#tOut").innerHTML = `
      <div class="tsec"><h4>RESULT</h4><div class="note ok"><b>${esc(o.topic || "")}</b><br>${esc(o.hook || o.title || "")}
        ${list ? `<ol style="margin:8px 0 0;padding-left:18px">${list.map(s => `<li>${esc(s.title || s.text)}</li>`).join("")}</ol>` : ""}</div></div>
      <div class="tsec"><h4>CAPTION</h4><pre>${esc(o.caption)}\n\n${esc((o.hashtags || []).join(" "))}</pre></div>
      <details class="tsec"><summary class="muted">Full JSON</summary><pre>${esc(JSON.stringify(o, null, 2))}</pre></details>
      <details class="tsec"><summary class="muted">Rendered prompts sent to the model</summary><pre>${esc(r.messages.map(m => `[${m.role}]\n${m.content}`).join("\n\n"))}</pre></details>`;
  } catch (e) { $("#tOut").innerHTML = `<div class="note bad">${esc(e.message)}</div>`; }
  finally { $("#tGo").disabled = false; }
};

// ---------------------------------------------------------------- setup
function renderSetup() {
  accountChips($("#allAccounts"), [], { readonly: true });
  $("#musicList").innerHTML = S.music.length ? S.music.map(m => `<span class="chip">${esc(m)} <a href="#" data-m="${esc(m)}">✕</a></span>`).join("") : `<span class="muted">No tracks yet.</span>`;
  $$("#musicList a").forEach(a => a.onclick = async e => { e.preventDefault(); await api("/api/music/" + encodeURIComponent(a.dataset.m), { method: "DELETE" }); loadState(); });
  const c = S.config, row = (ok, t, hint) => `<div class="note ${ok ? "ok" : "bad"}">${ok ? "✓" : "✕"} ${t}${!ok && hint ? `<br><small>${hint}</small>` : ""}</div>`;
  $("#cfg").innerHTML = row(c.postiz, `Postiz API · <code>${esc(c.postiz_url)}</code>`, "Set POSTIZ_API_KEY and POSTIZ_BASE_URL (Postiz: Settings, then Public API)")
    + row(c.llm, `Text AI · <code>${esc(c.llm_model)}</code> · key <code>${esc(c.llm_key)}</code> <button class="btn sm" id="chkLlm">Check key</button>`, "Set OPENROUTER_API_KEY (or LLM_API_KEY)")
    + row(c.fal, `fal.ai product scenes · <code>${esc(c.fal_edit_model)}</code>`, "Set FAL_KEY to let fal.ai stage your products in lifestyle photos")
    + row(c.image_provider !== "none", `Image AI · ${esc(c.image_provider)}`, "IMAGE_PROVIDER=none uses brand gradients only")
    + row(S.notify_channels.ntfy || S.notify_channels.telegram, `Alerts (fal.ai credits finished) · ${[S.notify_channels.ntfy && "ntfy push", S.notify_channels.telegram && "Telegram"].filter(Boolean).join(" + ") || "in-app only"} <button class="btn sm" id="tstNotify">Send test</button>`, "Set NTFY_TOPIC (free phone push via the ntfy app) and/or TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID")
    + row(c.password, "Password protection", "Set APP_PASSWORD. Until you do, anyone with the URL can use the app.")
    + `<div id="llmRes"></div><p class="muted">Timezone: ${esc(c.timezone)} · ${S.profiles.length} profile(s) · ${S.accounts.length} channel(s)</p>`;
}
document.addEventListener("click", async e => {
  if (e.target.id !== "tstNotify") return;
  e.target.disabled = true;
  await api("/api/notify-test", { method: "POST" }).catch(() => {});
  e.target.textContent = "Sent ✓";
});
document.addEventListener("click", async e => {
  if (e.target.id !== "chkLlm") return;
  $("#llmRes").innerHTML = `<p class="muted"><span class="spin"></span> Checking…</p>`;
  const r = await api("/api/check-llm").catch(er => ({ ok: false, error: er.message }));
  $("#llmRes").innerHTML = `<div class="note ${r.ok ? "ok" : "bad"}">${r.ok ? "✓ OpenRouter accepted the key" : "✕ Rejected"} · ${esc(r.key || "")}<br><small>${esc(r.body || r.error || "")}</small></div>`;
});
const SCENARIOS = { creation: "Creating the poster", delivery: "Delivery & unboxing", home: "Poster at home", gift: "The perfect gift", love: "Love gift / anniversary", runner: "Runner's finish line", new_home: "First thing on the new wall", diaspora: "Home is a map (diaspora)", summit: "Summit story (mountains)" };
$("#stScenario").innerHTML = `<option value="">AI picks (rotates)</option>` + Object.entries(SCENARIOS).map(([k, v]) => `<option value="${k}">${v}</option>`).join("");
const syncStory = () => $("#storyOpts").classList.toggle("hide", !((fmt === "product" && $("#pdOutput").value === "story") || (fmt === "poster" && $("#pzOutput").value === "story")));
$("#pdOutput").addEventListener("change", syncStory); $("#pzOutput").addEventListener("change", syncStory);
function renderProducts() {
  const list = S.products || [];
  $("#pdPick").innerHTML = `<div class="pcard ${!pickedProduct ? "on" : ""}" data-id=""><div class="auto">AI picks</div></div>` +
    list.map(p => `<div class="pcard ${pickedProduct == p.id ? "on" : ""}" data-id="${p.id}" title="${esc(p.name)}"><img src="/products/${esc(p.file)}" loading="lazy"></div>`).join("");
  $$("#pdPick .pcard").forEach(c => c.onclick = () => { pickedProduct = c.dataset.id || null; renderProducts(); });
  $("#productList").innerHTML = list.map(p => `<div class="pcard" data-id="${p.id}"><img src="/products/${esc(p.file)}" loading="lazy">
    <button class="btn sm danger x" data-del="${p.id}">✕</button>
    <div class="pm"><input class="pName" value="${esc(p.name)}"><textarea class="pDesc">${esc(p.description || "")}</textarea>
    <span class="muted">${esc(p.kind)} · posted ${p.uses}×</span></div></div>`).join("") || `<p class="muted">No products yet.</p>`;
  $$("#productList .pcard").forEach(c => {
    const id = c.dataset.id, save = () => api("/api/products/" + id, { method: "PATCH", body: { name: $(".pName", c).value, description: $(".pDesc", c).value } }).then(() => toast("Saved"));
    $(".pName", c).onchange = save; $(".pDesc", c).onchange = save;
    $("[data-del]", c).onclick = async () => { if (!confirm("Remove this product?")) return; await api("/api/products/" + id, { method: "DELETE" }); loadState(); };
  });
}
$("#pUpload").onclick = async () => {
  const files = $("#pFiles").files; if (!files.length) return toast("Choose images", true);
  const fd = new FormData(); [...files].forEach(f => fd.append("files", f)); fd.append("kind", $("#pKind").value); fd.append("description", $("#pDesc").value);
  $("#pUpload").disabled = true;
  try { const r = await api("/api/products", { method: "POST", body: fd }); toast(`${r.ids.length} product(s) added`); $("#pFiles").value = ""; $("#pDesc").value = ""; loadState(); }
  catch (e) { toast(e.message, true); } finally { $("#pUpload").disabled = false; }
};
function renderRoutes() {
  const list = S.routes || [];
  $("#routeList").innerHTML = list.length ? `<table><thead><tr><th>Name</th><th>Type</th><th>Distance</th><th>Climb</th><th>Date</th><th>Time</th><th></th></tr></thead><tbody>${list.map(r => `<tr>
    <td>${esc(r.name)}</td><td>${esc(r.kind)}</td><td>${r.distance_km} km</td><td>${r.has_elevation ? r.gain_m + " m" : "n/a"}</td>
    <td>${esc(r.date || "")}</td><td>${esc(r.time || "")}</td><td><button class="btn sm danger" data-del="${r.id}">✕</button></td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">No routes yet.</p>`;
  $$("#routeList [data-del]").forEach(b => b.onclick = async () => { if (!confirm("Delete this route?")) return; await api("/api/routes/" + b.dataset.del, { method: "DELETE" }); loadState(); });
}
$("#rUpload").onclick = async () => {
  const f = $("#rFile").files[0]; if (!f) return toast("Choose a .gpx file", true);
  const fd = new FormData(); fd.append("file", f); ["name", "kind", "date", "time"].forEach(k => fd.append(k, $("#r" + k[0].toUpperCase() + k.slice(1)).value));
  $("#rUpload").disabled = true;
  try { const r = await api("/api/routes", { method: "POST", body: fd }); toast(`Added ${r.route.name} (${r.route.distance_km} km)`); $("#rFile").value = ""; loadState(); }
  catch (e) { toast(e.message, true); } finally { $("#rUpload").disabled = false; }
};
$("#rSearchGo").onclick = async () => {
  $("#rResults").innerHTML = `<p class="muted"><span class="spin"></span> Searching OpenStreetMap…</p>`;
  try {
    const r = await api("/api/routes/search?q=" + encodeURIComponent($("#rSearch").value));
    $("#rResults").innerHTML = (r.results || []).map(x => `<div class="row" style="margin-bottom:6px"><span style="flex:1">${esc(x.name)} <span class="muted">(${esc(x.route)})</span></span><button class="btn sm" data-imp="${x.id}" data-name="${esc(x.name)}">Import</button></div>`).join("") || `<p class="muted">Nothing found.</p>`;
    $$("#rResults [data-imp]").forEach(b => b.onclick = async () => {
      b.disabled = true; b.textContent = "Importing…";
      try { const res = await api("/api/routes/osm", { method: "POST", body: { id: b.dataset.imp, name: b.dataset.name, kind: "trail" } }); toast(`Imported ${res.route.name} (${res.route.distance_km} km)`); loadState(); }
      catch (e) { toast(e.message, true); b.disabled = false; b.textContent = "Import"; }
    });
  } catch (e) { $("#rResults").innerHTML = `<div class="note bad">${esc(e.message)}</div>`; }
};
$("#syncAcc").onclick = async () => { try { const r = await api("/api/accounts"); toast(`${r.accounts.length} channel(s) synced`); loadState(); } catch (e) { toast(e.message, true); } };
$("#musicFile").onchange = async e => {
  const f = e.target.files[0]; if (!f) return; const fd = new FormData(); fd.append("file", f);
  try { await api("/api/music", { method: "POST", body: fd }); toast("Uploaded"); loadState(); } catch (er) { toast(er.message, true); }
  e.target.value = "";
};

loadState().then(loadRecent).catch(e => toast(e.message, true));
