"use strict";
/* Restock Pokémon : lit data/status.json (écrit par le scanner GitHub Actions),
   affiche les stocks et permet de modifier data/watch.json via l'API GitHub.
   Tout le texte venant des sites est inséré avec textContent (jamais innerHTML). */

const REPO = { owner: "Baat-boop", name: "restock-pokemon", branch: "main", path: "docs/data/watch.json" };
const TOKEN_KEY = "restock.githubToken";
// En ligne : résultats lus sur la branche « data » ; en local : fichiers du dossier docs/data.
const LOCAL = ["localhost", "127.0.0.1"].includes(location.hostname);
const DATA_BASE = LOCAL ? "data/" : `https://raw.githubusercontent.com/${REPO.owner}/${REPO.name}/data/`;
const REFRESH_MS = 60_000;

const STATUS = {
  in_stock: "En stock",
  preorder: "Précommande",
  store_only: "En magasin",
  out_of_stock: "Rupture",
  unknown: "Non vérifié",
};
const SITE_NAMES = { joueclub: "JouéClub", lgr: "La Grande Récré", philibert: "Philibert" };
const BLOCKED = [
  ["Smyths Toys", "https://www.smythstoys.com/fr/fr-fr/search/?text=pokemon+30e+anniversaire"],
  ["Fnac", "https://www.fnac.com/SearchResult/ResultList.aspx?Search=pokemon+30e+anniversaire"],
  ["Amazon (vendu par Amazon)", "https://www.amazon.fr/s?k=pokemon+30e+anniversaire&rh=p_6%3AA1X6FK5RDHNB96"],
  ["Cultura", "https://www.cultura.com/search/results?search_query=pokemon%2030e%20anniversaire"],
  ["Micromania", "https://www.micromania.fr/search?q=pokemon+30e+anniversaire"],
  ["King Jouet", "https://www.king-jouet.com/resultats.htm?q=pokemon+30e+anniversaire"],
  ["Carrefour", "https://www.carrefour.fr/s?q=pokemon+30e+anniversaire"],
  ["E.Leclerc", "https://www.e.leclerc/recherche?q=pokemon+30e+anniversaire"],
  ["Auchan (recherche)", "https://www.auchan.fr/recherche?text=pokemon+30e+anniversaire"],
  ["PapyMonitor (alertes Smyths et autres)", "https://www.papymonitor.fr/"],
];

let status = null;
let history = { events: [] };
let watch = null;        // version éditée localement
let watchSha = null;     // version GitHub (pour enregistrer sans écraser)
let dirty = false;

const $ = (sel) => document.querySelector(sel);
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "text") n.textContent = v;
    else if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids) if (kid) n.append(kid);
  return n;
};
const safeUrl = (u) => (typeof u === "string" && /^https:\/\//i.test(u) ? u : null);
const euro = (p) => (typeof p === "number" ? p.toLocaleString("fr-FR", { style: "currency", currency: "EUR" }) : "");
const siteName = (s) => SITE_NAMES[s] || s;
const isDispo = (s) => s === "in_stock" || s === "preorder";

function ago(iso) {
  if (!iso) return "";
  const min = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (min < 1) return "à l'instant";
  if (min < 60) return `il y a ${min} min`;
  const h = Math.round(min / 60);
  if (h < 48) return `il y a ${h} h`;
  return `il y a ${Math.round(h / 24)} j`;
}
const fmtDate = (iso) => new Date(iso).toLocaleString("fr-FR", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

// ------------------------------------------------------------ filtres (miroir du scanner)
const norm = (t) => (t || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase()
  .replace(/ᵉ/g, "e").replace(/[^a-z0-9]+/g, " ").trim();
const terms = (expr) => expr.split("|").map(norm).filter(Boolean);
const contains = (text, term) => new RegExp(`(^|[^a-z0-9])${term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}($|[^a-z0-9])`).test(text);
function matches(p, w) {
  if (w.enabled === false || !(w.keywords || []).length) return false;
  if ((w.sites || []).length && !w.sites.includes(p.site)) return false;
  const t = norm(p.title);
  if (!w.keywords.every((g) => terms(g).some((x) => contains(t, x)))) return false;
  return !(w.exclude || []).some((g) => terms(g).some((x) => contains(t, x)));
}

// ------------------------------------------------------------ rendu d'une ligne produit
function row(p, maxPrice) {
  const li = $("#rowTpl").content.firstElementChild.cloneNode(true);
  li.dataset.s = p.status;
  const img = li.querySelector(".thumb");
  const src = safeUrl(p.image);
  const noImg = () => img.replaceWith(el("span", { class: "thumb none", "aria-hidden": "true" }));
  if (src) { img.src = src; img.addEventListener("error", noImg, { once: true }); } else noImg();
  const a = li.querySelector(".title");
  a.textContent = p.title;
  const href = safeUrl(p.url);
  if (href) a.href = href;
  const bits = [siteName(p.site)];
  if (isDispo(p.status) || p.status === "store_only") bits.push(`dispo depuis ${ago(p.lastChange).replace("il y a ", "")}`);
  else if (p.lastAvailable) bits.push(`dernier stock ${ago(p.lastAvailable)}`);
  if (p.note && !/^(En stock|Ajouter au panier)$/i.test(p.note)) bits.push(p.note);
  li.querySelector(".meta").textContent = bits.join(" · ");
  const pill = li.querySelector(".pill");
  pill.dataset.s = p.status;
  pill.textContent = STATUS[p.status] || p.status;
  const price = li.querySelector(".price");
  price.textContent = euro(p.price);
  if (maxPrice && typeof p.price === "number" && p.price > maxPrice) {
    price.classList.add("over");
    price.title = `Au-dessus de ton prix max (${euro(Number(maxPrice))})`;
    price.textContent += " ▲";
  }
  return li;
}

const products = () => Object.values(status?.products || {});

// ------------------------------------------------------------ vue « Mes suivis »
function renderSuivi() {
  const all = products();
  const ws = (watch?.watches || []).filter((w) => w.enabled !== false);
  const dispo = [];
  const box = $("#watchList");
  box.replaceChildren();
  for (const w of ws) {
    const list = all.filter((p) => matches(p, w))
      .sort((a, b) => rank(a) - rank(b) || a.title.localeCompare(b.title));
    for (const p of list) if (isDispo(p.status) && !(w.maxPrice && p.price > w.maxPrice)) dispo.push([p, w]);
    const sec = el("section", { class: "watch" },
      el("header", {}, el("h3", { text: w.name }),
        el("span", { class: "sub", text: [w.maxPrice ? `max ${euro(Number(w.maxPrice))}` : "sans prix max",
          `${list.length} produit${list.length > 1 ? "s" : ""} trouvé${list.length > 1 ? "s" : ""}`].join(" · ") })));
    if (list.length) {
      const ul = el("ul", { class: "rows" });
      list.slice(0, 8).forEach((p) => ul.append(row(p, w.maxPrice)));
      sec.append(ul);
      if (list.length > 8) sec.append(el("p", { class: "sub", text: `+ ${list.length - 8} autres dans « Tous les produits »` }));
    } else {
      sec.append(el("p", { class: "none", text: "Aucun produit de ce type sur les sites scannés pour l'instant. L'appli te prévient dès qu'il apparaît." }));
    }
    box.append(sec);
  }
  for (const c of watch?.customUrls || []) {
    const p = status?.products?.[c.url];
    if (p && isDispo(p.status)) dispo.push([p, { maxPrice: c.maxPrice }]);
  }
  const now = $("#nowBox");
  now.replaceChildren();
  const seen = new Set();
  const uniq = dispo.filter(([p]) => !seen.has(p.url) && seen.add(p.url));
  now.classList.toggle("empty", !uniq.length);
  if (uniq.length) {
    now.append(el("h2", { text: `${uniq.length === 1 ? "1 produit suivi est dispo" : `${uniq.length} produits suivis sont dispo`} maintenant` }));
    const ul = el("ul", { class: "rows" });
    uniq.forEach(([p, w]) => ul.append(row(p, w.maxPrice)));
    now.append(ul);
  } else {
    now.append(el("h2", { text: "Rien de ce que tu suis n'est dispo pour l'instant. Tu recevras une alerte Discord dès qu'un produit revient." }));
  }
}
const rank = (p) => ({ in_stock: 0, preorder: 1, store_only: 2, unknown: 3, out_of_stock: 4 }[p.status] ?? 5);

// ------------------------------------------------------------ vue « Tous »
function renderTous() {
  const q = norm($("#q").value);
  const site = $("#fSite").value;
  const st = $("#fStatus").value;
  const list = products().filter((p) =>
    (!q || q.split(" ").every((w) => norm(p.title).includes(w))) &&
    (!site || p.site === site) &&
    (!st || (st === "dispo" ? isDispo(p.status) : p.status === st)))
    .sort((a, b) => rank(a) - rank(b) || a.title.localeCompare(b.title));
  $("#allCount").textContent = `${list.length} produit${list.length > 1 ? "s" : ""}`;
  const ul = $("#allList");
  ul.replaceChildren(...list.slice(0, 300).map((p) => row(p)));
}

// ------------------------------------------------------------ vue « Historique »
function renderHistorique() {
  const ev = history.events || [];
  const back = ev.filter((e) => e.watched && (e.to === "in_stock" || e.to === "preorder"));
  const days = ["lun", "mar", "mer", "jeu", "ven", "sam", "dim"];
  const slots = ["0-4h", "4-8h", "8-12h", "12-16h", "16-20h", "20-24h"];
  const grid = Array.from({ length: 7 }, () => Array(6).fill(0));
  for (const e of back) {
    const d = new Date(e.t);
    grid[(d.getDay() + 6) % 7][Math.floor(d.getHours() / 4)]++;
  }
  const max = Math.max(1, ...grid.flat());
  const heat = $("#heat");
  heat.replaceChildren(el("span"), ...slots.map((s) => el("span", { class: "col", text: s })));
  grid.forEach((r, i) => {
    heat.append(el("span", { class: "lbl", text: days[i] }));
    r.forEach((n, j) => {
      const c = el("span", { class: "cell", title: `${days[i]} ${slots[j]} : ${n} retour${n > 1 ? "s" : ""} en stock` });
      if (n) c.style.background = `color-mix(in srgb, var(--stock) ${Math.round(20 + 80 * n / max)}%, var(--surface))`;
      heat.append(c);
    });
  });
  const onlyWatched = $("#histWatched").checked;
  const list = ev.filter((e) => !onlyWatched || e.watched).slice(-150).reverse();
  const ol = $("#events");
  ol.replaceChildren(...(list.length ? list.map((e) => {
    const href = safeUrl(e.url);
    return el("li", {},
      el("time", { datetime: e.t, text: fmtDate(e.t) }),
      el("div", {},
        href ? el("a", { href, target: "_blank", rel: "noopener noreferrer", text: e.title }) : el("span", { text: e.title }),
        el("div", { class: "chg", text: `${siteName(e.site)} : ${STATUS[e.from] || "nouveau"} → ${STATUS[e.to] || e.to}${e.price ? " · " + euro(e.price) : ""}` })));
  }) : [el("li", {}, el("span", { text: "Pas encore de changement enregistré. L'historique se remplit à chaque scan." }))]));
}

// ------------------------------------------------------------ vue « Sites »
function renderSites() {
  const ok = $("#sitesOk");
  ok.replaceChildren(...Object.entries(status?.sites || {}).map(([, s]) =>
    el("li", {}, el("span", { class: `dot ${s.ok ? "ok" : "ko"}` }), el("strong", { text: s.name }),
      el("span", { class: "state", text: s.ok ? `${s.count} produits lus` : s.error || "Erreur" }))));
  $("#sitesBlocked").replaceChildren(...BLOCKED.map(([n, u]) =>
    el("li", {}, el("span", { class: "dot ko" }), el("strong", { text: n }), el("span", { class: "state", text: "Pas de scan automatique" }),
      el("a", { class: "btn", href: u, target: "_blank", rel: "noopener noreferrer", text: "Ouvrir la recherche" }))));
}

// ------------------------------------------------------------ vue « Réglages »
function markDirty() {
  dirty = true;
  $("#saveBar").className = "savebar dirty";
  $("#saveState").textContent = "Modifications non enregistrées.";
  $("#saveBtn").disabled = false;
  renderSuivi();
}

function renderReglages() {
  const box = $("#watchEdit");
  box.replaceChildren();
  (watch.watches || []).forEach((w, i) => {
    const id = `w${i}`;
    const onEnabled = (e) => { w.enabled = e.target.checked; card.classList.toggle("off", !w.enabled); markDirty(); };
    const card = el("div", { class: `wedit${w.enabled === false ? " off" : ""}` },
      el("div", { class: "line1" },
        el("label", { class: "check" }, el("input", { type: "checkbox", checked: w.enabled !== false, onchange: onEnabled }), "Actif"),
        el("label", { class: "field grow", for: `${id}n` }, el("span", { text: "Nom" }),
          el("input", { id: `${id}n`, value: w.name || "", oninput: (e) => { w.name = e.target.value; markDirty(); } })),
        el("label", { class: "field small", for: `${id}p` }, el("span", { text: "Prix max (€)" }),
          el("input", { id: `${id}p`, type: "number", min: "0", step: "0.01", inputmode: "decimal", value: w.maxPrice ?? "",
            oninput: (e) => { w.maxPrice = e.target.value === "" ? null : Number(e.target.value); markDirty(); } })),
        el("button", { class: "btn danger", type: "button", text: "Supprimer",
          onclick: () => { if (confirm(`Supprimer le suivi « ${w.name} » ?`)) { watch.watches.splice(i, 1); renderReglages(); markDirty(); } } })),
      el("div", { class: "two" },
        el("label", { class: "field", for: `${id}k` }, el("span", { text: "Mots-clés (une ligne = un mot obligatoire)" }),
          el("textarea", { id: `${id}k`, oninput: (e) => { w.keywords = e.target.value.split("\n").map((s) => s.trim()).filter(Boolean); markDirty(); } })),
        el("label", { class: "field", for: `${id}x` }, el("span", { text: "Exclure si le titre contient" }),
          el("textarea", { id: `${id}x`, oninput: (e) => { w.exclude = e.target.value.split("\n").map((s) => s.trim()).filter(Boolean); markDirty(); } }))));
    card.querySelector(`#${id}k`).value = (w.keywords || []).join("\n");
    card.querySelector(`#${id}x`).value = (w.exclude || []).join("\n");
    box.append(card);
  });

  $("#customList").replaceChildren(...(watch.customUrls || []).map((c, i) => {
    const p = status?.products?.[c.url];
    return el("li", {}, el("span", { text: `${c.url}${c.maxPrice ? ` (max ${euro(Number(c.maxPrice))})` : ""}${p ? ` : ${STATUS[p.status]}` : " : pas encore scanné"}` }),
      el("button", { class: "btn danger", type: "button", text: "Retirer", onclick: () => { watch.customUrls.splice(i, 1); renderReglages(); markDirty(); } }));
  }));

  watch.settings = watch.settings || {};
  $("#optStore").checked = !!watch.settings.alertStoreOnly;
  const pick = $("#sitePick");
  pick.replaceChildren(el("legend", { text: "Sites à scanner" }), ...Object.entries(SITE_NAMES).map(([k, n]) =>
    el("label", { class: "check" }, el("input", { type: "checkbox", checked: (watch.settings.sites || Object.keys(SITE_NAMES)).includes(k),
      onchange: (e) => {
        const set = new Set(watch.settings.sites || Object.keys(SITE_NAMES));
        e.target.checked ? set.add(k) : set.delete(k);
        watch.settings.sites = [...set]; markDirty();
      } }), n)));
  $("#tokenState").textContent = localStorage.getItem(TOKEN_KEY)
    ? "Un jeton est enregistré sur cet appareil." : "Aucun jeton sur cet appareil : tu peux modifier, mais pas encore enregistrer.";
}

// ------------------------------------------------------------ GitHub
function b64encode(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  bytes.forEach((b) => { bin += String.fromCharCode(b); });
  return btoa(bin);
}
function b64decode(b64) {
  const bin = atob(b64.replace(/\s/g, ""));
  return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
}
async function gh(path, opts = {}) {
  const token = localStorage.getItem(TOKEN_KEY);
  if (!token) throw new Error("Ajoute d'abord ton jeton GitHub (en bas de cette page).");
  const r = await fetch(`https://api.github.com/repos/${REPO.owner}/${REPO.name}/${path}`, {
    ...opts,
    headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", ...(opts.headers || {}) },
  });
  if (r.status === 401) throw new Error("Jeton refusé par GitHub : vérifie qu'il est valide et non expiré.");
  if (r.status === 403 || r.status === 404) throw new Error("Ce jeton n'a pas accès au dépôt (droit « Contents : lecture et écriture » nécessaire).");
  if (r.status === 409) throw new Error("Le fichier a changé entre-temps. Recharge la page puis refais ta modification.");
  if (!r.ok) throw new Error(`GitHub a répondu ${r.status}.`);
  return r.status === 204 ? null : r.json();
}

async function save() {
  const bar = $("#saveBar");
  $("#saveBtn").disabled = true;
  $("#saveState").textContent = "Enregistrement…";
  try {
    const cur = await gh(`contents/${REPO.path}?ref=${REPO.branch}`);
    if (watchSha && cur.sha !== watchSha && !confirm("Les réglages ont été modifiés ailleurs depuis l'ouverture de la page. Écraser avec ta version ?")) {
      throw new Error("Enregistrement annulé. Recharge la page pour voir l'autre version.");
    }
    const body = JSON.stringify(watch, null, 1) + "\n";
    const res = await gh(`contents/${REPO.path}`, {
      method: "PUT",
      body: JSON.stringify({ message: "Réglages modifiés depuis l'appli", content: b64encode(body), sha: cur.sha, branch: REPO.branch }),
    });
    watchSha = res.content.sha;
    dirty = false;
    bar.className = "savebar";
    $("#saveState").textContent = "Enregistré. Le prochain scan utilisera ces réglages.";
    gh("actions/workflows/scan.yml/dispatches", { method: "POST", body: JSON.stringify({ ref: REPO.branch }) }).catch(() => {});
  } catch (err) {
    bar.className = "savebar err";
    $("#saveState").textContent = err.message;
    $("#saveBtn").disabled = false;
  }
}

// ------------------------------------------------------------ chargement
async function getJSON(url) {
  const r = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
  if (!r.ok) throw new Error(`${url} : ${r.status}`);
  return r.json();
}

async function load() {
  try {
    const [s, h] = await Promise.all([getJSON(`${DATA_BASE}status.json`), getJSON(`${DATA_BASE}history.json`).catch(() => ({ events: [] }))]);
    status = s; history = h;
    if (!dirty) {
      watch = await loadWatch();
    }
    const info = $("#scanInfo");
    const late = Date.now() - new Date(s.updatedAt).getTime() > 45 * 60000;
    info.textContent = `Dernier scan ${ago(s.updatedAt)}${late ? " : le scan semble en retard" : ""}`;
    info.classList.toggle("late", late);
    const sel = $("#fSite");
    if (sel.options.length === 1) {
      [...new Set(products().map((p) => p.site))].sort().forEach((k) => sel.append(el("option", { value: k, text: siteName(k) })));
    }
    renderAll();
  } catch (err) {
    $("#scanInfo").textContent = "Impossible de charger les données. Vérifie ta connexion puis réessaie.";
    console.error(err);
  }
}

async function loadWatch() {
  // Avec un jeton : on lit la version GitHub (la plus récente, avec son sha).
  if (localStorage.getItem(TOKEN_KEY)) {
    try {
      const cur = await gh(`contents/${REPO.path}?ref=${REPO.branch}`);
      watchSha = cur.sha;
      return JSON.parse(b64decode(cur.content));
    } catch (err) { console.warn(err); }
  }
  return getJSON("data/watch.json");
}

function renderAll() {
  renderSuivi();
  renderTous();
  renderHistorique();
  renderSites();
  if (watch && !document.activeElement?.closest?.("#view-reglages")) renderReglages();
}

function show(view) {
  document.querySelectorAll(".tab").forEach((t) => {
    if (t.dataset.view === view) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
  });
  document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${view}`; });
  history_replace(view);
}
const history_replace = (view) => window.history.replaceState(null, "", `#${view}`);

// ------------------------------------------------------------ événements
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.view)));
$("#refreshBtn").addEventListener("click", load);
["#q", "#fSite", "#fStatus"].forEach((s) => $(s).addEventListener("input", renderTous));
$("#histWatched").addEventListener("change", renderHistorique);
$("#saveBtn").addEventListener("click", save);
$("#addWatch").addEventListener("click", () => {
  watch.watches.push({ id: `w${Date.now()}`, name: "Nouveau suivi", enabled: true, maxPrice: null, keywords: ["30e|30eme|anniversaire"], exclude: ["descelle|occasion"] });
  renderReglages(); markDirty();
});
$("#addUrlForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const url = $("#newUrl").value.trim();
  if (!safeUrl(url)) return;
  watch.customUrls = watch.customUrls || [];
  if (!watch.customUrls.some((c) => c.url === url)) {
    const max = $("#newUrlMax").value;
    watch.customUrls.push({ url, maxPrice: max ? Number(max) : null });
  }
  $("#newUrl").value = ""; $("#newUrlMax").value = "";
  renderReglages(); markDirty();
});
$("#optStore").addEventListener("change", (e) => { watch.settings.alertStoreOnly = e.target.checked; markDirty(); });
$("#tokenSave").addEventListener("click", async () => {
  const v = $("#token").value.trim();
  if (!/^(github_pat_|ghp_)[A-Za-z0-9_]{20,}$/.test(v)) { $("#tokenState").textContent = "Ce n'est pas un jeton GitHub valide (il commence par github_pat_)."; return; }
  localStorage.setItem(TOKEN_KEY, v);
  $("#token").value = "";
  try { await gh(""); $("#tokenState").textContent = "Jeton enregistré et accepté par GitHub."; }
  catch (err) { $("#tokenState").textContent = err.message; }
});
$("#tokenForget").addEventListener("click", () => { localStorage.removeItem(TOKEN_KEY); renderReglages(); });
window.addEventListener("beforeunload", (e) => { if (dirty) e.preventDefault(); });

const VIEWS = ["suivi", "tous", "historique", "sites", "reglages"];
const fromHash = () => show(VIEWS.includes(location.hash.slice(1)) ? location.hash.slice(1) : "suivi");
window.addEventListener("hashchange", fromHash);
fromHash();
load();
setInterval(() => { if (!document.hidden) load(); }, REFRESH_MS);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
