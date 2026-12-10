const $ = (id) => document.getElementById(id);
let dashData = null;
let trendChart = null;
let timerState = { running: false, startedAt: null, accSec: 0, interval: null };

function todayISO() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  setTimeout(() => el.classList.add("hidden"), 2500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    credentials: "include",
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  if (!res.ok) {
    let detail = await res.text();
    try { detail = JSON.parse(detail).detail || detail; } catch {}
    throw new Error(detail);
  }
  return res.json();
}

function getTab() {
  const h = (location.hash || "#dashboard").replace("#", "");
  return ["dashboard", "today", "setup", "analytics"].includes(h) ? h : "dashboard";
}

function switchTab(tab) {
  if (location.hash !== `#${tab}`) location.hash = `#${tab}`;
  ["dashboard", "today", "setup", "analytics"].forEach((t) => {
    $(`view-${t}`).classList.toggle("hidden", t !== tab);
  });
  document.querySelectorAll(".nav-btn").forEach((b) => {
    const active = b.dataset.nav === tab;
    b.classList.toggle("nav-active", active);
    b.classList.toggle("text-[#5C5852]", !active);
  });
  if (tab === "analytics") loadAnalytics();
}

function addWizardRow(defaults = {}) {
  const wrap = document.createElement("div");
  wrap.className = "grid grid-cols-1 sm:grid-cols-12 gap-2 p-3 rounded-xl bg-[#FAF9F6] border border-[#E5E0D8]";
  wrap.innerHTML = `
    <input class="wiz-act-name sm:col-span-4 rounded-lg border border-[#E5E0D8] px-2.5 py-1.5 text-xs bg-white" required placeholder="Activity (e.g. Build 1 App)" value="${defaults.name || ""}" />
    <select class="wiz-act-mode sm:col-span-2 rounded-lg border border-[#E5E0D8] px-2 py-1.5 text-xs bg-white">
      <option value="TIME" ${defaults.mode === "COUNT" ? "" : "selected"}>Time (min)</option>
      <option value="COUNT" ${defaults.mode === "COUNT" ? "selected" : ""}>Counter</option>
    </select>
    <input class="wiz-act-unit sm:col-span-2 rounded-lg border border-[#E5E0D8] px-2.5 py-1.5 text-xs bg-white" placeholder="Unit (min/apps)" value="${defaults.unit || "min"}" />
    <input class="wiz-act-daily sm:col-span-2 rounded-lg border border-[#E5E0D8] px-2.5 py-1.5 text-xs bg-white" type="number" step="any" min="0.1" required placeholder="Daily" value="${defaults.daily || 30}" />
    <input class="wiz-act-total sm:col-span-2 rounded-lg border border-[#E5E0D8] px-2.5 py-1.5 text-xs bg-white" type="number" step="any" min="0" placeholder="Total Goal" value="${defaults.total ?? 0}" />
  `;
  $("wizActivityRows").appendChild(wrap);
}

async function loadDashboard() {
  dashData = await api(`/api/dashboard?today=${todayISO()}`);
  const s = dashData.summary;
  $("kpiCloseness").textContent = `${s.overall_closeness_pct}%`;
  $("kpiTimeToday").textContent = `${s.today_time_mins}m`;
  $("kpiTimeTarget").textContent = `of ${s.today_time_target}m target`;
  $("kpiCountToday").textContent = `${s.today_count_total}`;
  $("kpiCountTarget").textContent = `of ${s.today_count_target} target`;
  $("kpiTotalLogs").textContent = `${s.total_logs_count}`;

  // Dashboard Goal Cards
  if (!dashData.goals.length) {
    $("dashboardGoalsGrid").innerHTML = `<div class="card rounded-2xl p-8 text-center space-y-3">
      <div class="text-sm font-semibold">No goals created yet</div>
      <p class="text-xs text-[#5C5852]">Start by defining your first goal and its daily time or counter activities.</p>
      <button onclick="switchTab('setup')" class="btn-primary rounded-xl px-4 py-2 text-xs font-medium">+ Create Your First Goal</button>
    </div>`;
  } else {
    $("dashboardGoalsGrid").innerHTML = dashData.goals.map((g) => `
      <div class="card rounded-2xl p-5 space-y-4">
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div>
            <div class="flex items-center gap-2">
              <span class="w-3 h-3 rounded-full" style="background:${g.color}"></span>
              <h3 class="text-base font-semibold">${g.title}</h3>
              <span class="rounded-full bg-[#F3F0EA] text-[#A94D28] px-2.5 py-0.5 text-xs font-semibold tabular">${g.closeness_pct}% close</span>
            </div>
            ${g.why ? `<p class="text-xs text-[#5C5852] mt-1">${g.why}</p>` : ""}
          </div>
          <div class="flex items-center gap-3 text-xs text-[#5C5852] tabular">
            ${g.projected_eta ? `<span>Projected ETA: <b>${g.projected_eta}</b></span>` : ""}
            <button onclick="deleteGoal('${g.id}')" class="hover:text-red-600">Delete</button>
          </div>
        </div>
        <div class="h-2 rounded-full bg-[#F3F0EA] overflow-hidden">
          <div class="h-full rounded-full" style="width:${g.closeness_pct}%; background:${g.color}"></div>
        </div>
        <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
          ${g.activities.map((a) => `
            <div class="rounded-xl border border-[#E5E0D8] bg-[#FAF9F6] p-3 space-y-1.5">
              <div class="flex items-center justify-between text-xs">
                <span class="font-semibold">${a.name}</span>
                <span class="tabular font-semibold text-[#A94D28]">${a.goal_pct}%</span>
              </div>
              <div class="text-[11px] text-[#5C5852] tabular">
                Today: <b>${a.today_logged} / ${a.daily_target} ${a.unit_label}</b> ·
                Total: <b>${a.total_logged}${a.total_target > 0 ? ` / ${a.total_target}` : ""} ${a.unit_label}</b> ·
                Avg/day: <b>${a.avg_daily}</b>
              </div>
            </div>
          `).join("")}
        </div>
      </div>
    `).join("");
  }

  // Timer dropdown (TIME activities)
  const timeActs = dashData.activities.filter((a) => a.mode === "TIME");
  $("timerActSelect").innerHTML = timeActs.length
    ? timeActs.map((a) => `<option value="${a.id}">${a.name}</option>`).join("")
    : `<option value="">Add a Time activity first</option>`;

  // Today Logging List
  $("todayList").innerHTML = dashData.activities.length
    ? dashData.activities.map((a) => `
      <div class="card rounded-2xl p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div class="space-y-1 flex-1">
          <div class="flex items-center gap-2">
            <span class="text-sm font-semibold">${a.name}</span>
            <span class="rounded-full bg-[#F3F0EA] px-2 py-0.5 text-[10px] font-medium">${a.mode}</span>
          </div>
          <div class="text-xs text-[#5C5852] tabular">
            Today: <b>${a.today_logged} / ${a.daily_target} ${a.unit_label}</b> (${a.today_pct}%)
            ${a.total_target > 0 ? ` · Overall: <b>${a.total_logged} / ${a.total_target} ${a.unit_label}</b> (${a.goal_pct}%)` : ""}
          </div>
        </div>
        <div class="flex items-center gap-1.5">
          ${a.mode === "TIME"
            ? `<button onclick="quickLog('${a.id}', 15)" class="btn-ghost rounded-xl px-2.5 py-1.5 text-xs">+15m</button>
               <button onclick="quickLog('${a.id}', 30)" class="btn-ghost rounded-xl px-2.5 py-1.5 text-xs">+30m</button>`
            : `<button onclick="quickLog('${a.id}', 1)" class="btn-primary rounded-xl px-3 py-1.5 text-xs">+1 ${a.unit_label}</button>`}
          <input id="custom_${a.id}" type="number" step="any" min="0.1" placeholder="Custom" class="w-20 rounded-xl border border-[#E5E0D8] px-2 py-1.5 text-xs" />
          <button onclick="customLog('${a.id}')" class="btn-ghost rounded-xl px-2.5 py-1.5 text-xs">Log</button>
        </div>
      </div>
    `).join("")
    : `<div class="card rounded-2xl p-6 text-center text-xs text-[#5C5852]">No activities yet. Go to <b>+ Goal Setup</b>.</div>`;
}

window.quickLog = async (activityId, value) => {
  await api("/api/logs", { method: "POST", body: JSON.stringify({ activity_id: activityId, log_date: todayISO(), value }) });
  toast("Progress saved durably");
  await loadDashboard();
};

window.customLog = async (activityId) => {
  const val = Number($(`custom_${activityId}`).value);
  if (!val || val <= 0) return;
  await api("/api/logs", { method: "POST", body: JSON.stringify({ activity_id: activityId, log_date: todayISO(), value: val }) });
  $(`custom_${activityId}`).value = "";
  toast("Progress saved durably");
  await loadDashboard();
};

window.deleteGoal = async (goalId) => {
  await api(`/api/goals/${goalId}`, { method: "DELETE" });
  toast("Goal deleted");
  await loadDashboard();
};

async function loadAnalytics() {
  if (!dashData) await loadDashboard();
  const series = dashData.daily_series || [];
  const ctx = $("trendChart").getContext("2d");
  if (trendChart) trendChart.destroy();
  trendChart = new Chart(ctx, {
    type: "bar",
    data: {
      labels: series.map((x) => x.date.slice(5)),
      datasets: [
        { label: "Minutes Spent", data: series.map((x) => x.time_mins), backgroundColor: "#161514", borderRadius: 5 },
        { label: "Counter Units", data: series.map((x) => x.count_units), backgroundColor: "#A94D28", borderRadius: 5 },
      ],
    },
    options: { responsive: true, maintainAspectRatio: false, scales: { y: { beginAtZero: true } } },
  });

  const { logs } = await api("/api/logs?limit=100");
  $("logsTableBody").innerHTML = logs.length
    ? logs.map((l) => `
      <tr>
        <td class="py-2 pr-3 tabular text-[#5C5852]">${l.log_date}</td>
        <td class="py-2 pr-3 font-medium">${l.goal_title}</td>
        <td class="py-2 pr-3">${l.activity_name}</td>
        <td class="py-2 pr-3 tabular font-semibold">${l.value} ${l.unit_label}</td>
        <td class="py-2 pr-3 text-[#5C5852]">${l.note || "—"}</td>
        <td class="py-2 text-right"><button onclick="deleteLog('${l.id}')" class="text-[#5C5852] hover:text-red-600">Delete</button></td>
      </tr>
    `).join("")
    : `<tr><td colspan="6" class="py-6 text-center text-[#5C5852]">No logs saved yet.</td></tr>`;
}

window.deleteLog = async (id) => {
  await api(`/api/logs/${id}`, { method: "DELETE" });
  await loadDashboard();
  await loadAnalytics();
};

// Stopwatch controls
function updateClock() {
  const sec = timerState.running ? timerState.accSec + Math.floor((Date.now() - timerState.startedAt) / 1000) : timerState.accSec;
  const m = String(Math.floor(sec / 60)).padStart(2, "0");
  const s = String(sec % 60).padStart(2, "0");
  $("timerClock").textContent = `${m}:${s}`;
}

$("timerToggleBtn").onclick = () => {
  if (timerState.running) {
    timerState.accSec += Math.floor((Date.now() - timerState.startedAt) / 1000);
    timerState.running = false;
    clearInterval(timerState.interval);
    $("timerToggleBtn").textContent = "Start";
  } else {
    timerState.running = true;
    timerState.startedAt = Date.now();
    timerState.interval = setInterval(updateClock, 1000);
    $("timerToggleBtn").textContent = "Pause";
  }
  updateClock();
};

$("timerSaveBtn").onclick = async () => {
  const sec = timerState.running ? timerState.accSec + Math.floor((Date.now() - timerState.startedAt) / 1000) : timerState.accSec;
  const aid = $("timerActSelect").value;
  if (!aid || sec < 60) { toast("Run at least 1 minute first"); return; }
  clearInterval(timerState.interval);
  timerState = { running: false, startedAt: null, accSec: 0, interval: null };
  $("timerToggleBtn").textContent = "Start";
  updateClock();
  await quickLog(aid, Math.round(sec / 60));
};

// Auth Form
let authMode = "login";
document.querySelectorAll("#authForm button[data-mode]").forEach((b) => {
  b.addEventListener("click", () => { authMode = b.dataset.mode; });
});

$("authForm").onsubmit = async (e) => {
  e.preventDefault();
  $("authError").classList.add("hidden");
  try {
    const endpoint = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
    const { user } = await api(endpoint, {
      method: "POST",
      body: JSON.stringify({
        name: $("authName").value,
        email: $("authEmail").value,
        password: $("authPassword").value,
      }),
    });
    onSignedIn(user);
  } catch (err) {
    $("authError").textContent = err.message;
    $("authError").classList.remove("hidden");
  }
};

$("logoutBtn").onclick = async () => {
  await api("/api/auth/logout", { method: "POST" });
  location.reload();
};

$("goalWizardForm").onsubmit = async (e) => {
  e.preventDefault();
  const rows = [...document.querySelectorAll("#wizActivityRows > div")];
  const activities = rows.map((r) => ({
    name: r.querySelector(".wiz-act-name").value.trim(),
    mode: r.querySelector(".wiz-act-mode").value,
    unit_label: r.querySelector(".wiz-act-unit").value.trim(),
    daily_target: Number(r.querySelector(".wiz-act-daily").value),
    total_target: Number(r.querySelector(".wiz-act-total").value) || 0,
  })).filter((a) => a.name && a.daily_target > 0);

  await api("/api/goals", {
    method: "POST",
    body: JSON.stringify({
      title: $("wizTitle").value,
      why: $("wizWhy").value,
      target_date: $("wizDate").value,
      color: $("wizColor").value,
      activities,
    }),
  });
  e.target.reset();
  $("wizActivityRows").innerHTML = "";
  addWizardRow({ name: "Build 1 Application", mode: "COUNT", unit: "apps", daily: 1, total: 1000 });
  toast("Goal & activities saved!");
  await loadDashboard();
  switchTab("dashboard");
};

$("addWizRowBtn").onclick = () => addWizardRow();

$("exportBtn").onclick = async () => {
  const data = await api("/api/privacy/export");
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `monktrack-export-${todayISO()}.json`;
  a.click();
  URL.revokeObjectURL(url);
};

$("eraseAccountBtn").onclick = async () => {
  if (!window.confirm("Permanently erase your account and all logs?")) return;
  await api("/api/privacy/account", { method: "DELETE" });
  location.reload();
};

document.querySelectorAll(".nav-btn").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.nav)));
window.addEventListener("hashchange", () => switchTab(getTab()));

async function onSignedIn(user) {
  $("authScreen").classList.add("hidden");
  $("userBadge").textContent = `${user.name} (${user.auth_provider})`;
  await loadDashboard();
  switchTab(getTab());
}

async function boot() {
  addWizardRow({ name: "Build 1 Application", mode: "COUNT", unit: "apps", daily: 1, total: 1000 });
  addWizardRow({ name: "Deep Engineering Study", mode: "TIME", unit: "min", daily: 60, total: 6000 });
  const health = await api("/api/health");
  if (health.google_oauth_enabled) {
    $("googleOAuthBlock").classList.remove("hidden");
    $("googleOAuthHint").classList.add("hidden");
  }
  try {
    const { user } = await api("/api/auth/me");
    await onSignedIn(user);
  } catch {
    $("authScreen").classList.remove("hidden");
  }
}

boot();
