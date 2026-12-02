// Shared helpers for the TA pages.
const ADMIN_KEY = "interviewAgentAdminToken";

function adminToken() {
  try { return localStorage.getItem(ADMIN_KEY) || ""; } catch { return ""; }
}

async function api(path, options = {}) {
  const headers = { "X-Admin-Token": adminToken(), ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData)) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { ...options, headers });
  if (res.status === 401) {
    const t = prompt("Enter the TA admin password (ADMIN_TOKEN):");
    if (t !== null) {
      try { localStorage.setItem(ADMIN_KEY, t); } catch {}
      return api(path, options);
    }
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data));
  return data;
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const STATUS_BADGE = {
  draft: ["Draft", ""], ready: ["Link sent", ""], in_progress: ["In progress", "warn"], submitted: ["Submitted", "warn"],
  evaluating: ["Evaluating…", "warn"], evaluated: ["Evaluated", "ok"], failed: ["Failed", "bad"],
};
function statusBadge(s) {
  const [label, cls] = STATUS_BADGE[s] || [s, ""];
  return `<span class="badge ${cls}">${esc(label)}</span>`;
}
const REC_CLASS = { strong_fit: "ok", proceed: "ok", borderline: "warn", not_recommended: "bad" };

// Pipeline stage (lines up with Zoho Recruit candidate statuses).
const STAGE_CLASS = { draft: "", sent: "", expired: "bad", in_progress: "warn", completed: "warn",
  recommended: "ok", borderline: "warn", not_recommended: "bad", failed: "bad" };
function stageBadge(stage, label) {
  return `<span class="badge ${STAGE_CLASS[stage] || ""}">${esc(label || stage)}</span>`;
}

// ---------- app shell ----------
const ICONS = {
  list: '<path d="M8 6h13M8 12h13M8 18h13"/><circle cx="3.5" cy="6" r="1"/><circle cx="3.5" cy="12" r="1"/><circle cx="3.5" cy="18" r="1"/>',
  plus: '<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>',
  doc: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6M8 13h8M8 17h5"/>',
  send: '<path d="M22 2 11 13M22 2l-7 20-4-9-9-4z"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  review: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  star: '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  back: '<path d="M19 12H5M11 18l-6-6 6-6"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 3.5 2.3c-.6.3-1 .9-1 1.6V14M12 17.5v.01"/>',
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  cam: '<path d="M23 7l-7 5 7 5z"/><rect x="1" y="5" width="15" height="14" rx="2"/>',
  shield: '<path d="M12 3 4 6v6c0 5 3.4 8.4 8 9 4.6-.6 8-4 8-9V6z"/><path d="m9 12 2 2 4-4"/>',
  check: '<path d="m5 12 5 5 9-10"/>',
  copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-2.6-6.4L21 8M21 3v5h-5"/>',
  print: '<path d="M6 9V3h12v6M6 18H4a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2h-2"/><rect x="6" y="14" width="12" height="7"/>',
};
const icon = (name, cls = "i") => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[name] || ""}</svg>`;
// CIFL mark: yellow C, white arc over the top, white "CIFL" sitting on the yellow base.
const LOGO = `<svg class="mark" viewBox="110 170 600 522" aria-hidden="true">
  <path d="M290 212A240 240 0 0 0 358 683H690L610 583H358A140 144 0 0 1 358 295Z" fill="#ffcd34"/>
  <path d="M306 227A222 222 0 0 1 556 336" fill="none" stroke="#fff" stroke-width="52"/>
  <text x="372" y="560" fill="#fff" font-family="Figtree, Segoe UI, Arial, sans-serif" font-weight="800" font-size="168" letter-spacing="2">CIFL</text>
</svg>`;
const brandHtml = (sub) => `<a class="brand" href="/admin">${LOGO}<div><div class="name">AI Interview Agent</div><div class="sub">${esc(sub)}</div></div></a>`;

/* Renders the black sidebar into <aside id="sidebar">. `extra` is HTML placed under the nav (e.g. filters). */
function renderSidebar(active, extra = "") {
  const el = document.getElementById("sidebar");
  if (!el) return;
  const link = (key, href, ic, label) => `<a href="${href}" data-nav="${key}" class="${active === key ? "active" : ""}">${icon(ic)}<span>${label}</span><span class="count" data-count="${key}" hidden></span></a>`;
  el.innerHTML = `
    ${brandHtml("Candidate Screening")}
    <nav class="nav">
      ${link("new", "/admin#new", "plus", "New interview")}
      ${link("interviews", "/admin#interviews", "list", "Interviews")}
      ${link("review", "/admin#review", "review", "Needs review")}
    </nav>
    ${extra}
    <div class="side-foot">
      <div class="avatar">TA</div>
      <div><div class="who">Talent Acquisition</div><div class="role">Staff Augmentation</div></div>
    </div>`;
}

function fmtDate(iso, withTime = false) {
  if (!iso) return "–";
  const d = new Date(iso);
  const opts = { day: "numeric", month: "short", year: "numeric" };
  if (withTime) Object.assign(opts, { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleString(undefined, opts);
}
