const BASE = "http://127.0.0.1:8090";
const SERVER_DOWN =
  "Can't reach the local downloader service on 127.0.0.1:8090. Start it, then try again.";

const $ = (id) => document.getElementById(id);

let currentInfo = null;
let activeJob = null;
let settings = { cookies: "", quality: "1080" };

const setStatus = (html, isError = false) => {
  const el = $("status");
  el.className = "status" + (isError ? " error" : "");
  el.innerHTML = html;
};

function setProgress(pct, text, speed) {
  $("barInner").style.width = pct + "%";
  $("pctText").textContent = pct + "%";
  $("stageText").textContent = speed ? `${text} · ${speed}` : text;
}

function isActive(job) {
  return !!job && ["starting", "downloading", "saving"].includes(job.status);
}

async function api(path, options) {
  let r;
  try {
    r = await fetch(BASE + path, options);
  } catch (e) {
    throw new Error(SERVER_DOWN);
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || "Request failed.");
  return data;
}

function saveSettings() {
  settings = { cookies: $("cookies").value, quality: $("quality").value };
  chrome.storage.local.set({ settings });
}

function renderInfo(info) {
  currentInfo = info;
  $("thumbWrap").style.display = "";
  $("thumb").src = info.thumbnail || "";
  $("title").textContent = info.title || "Untitled";
  $("uploader").textContent = info.uploader || "";
  $("duration").textContent = info.duration || "";
  $("duration").hidden = !info.duration;
  $("progressArea").classList.remove("show");
  $("doneActions").classList.remove("show");
  $("card").classList.add("show");
}

function clearCard() {
  currentInfo = null;
  $("card").classList.remove("show");
  $("progressArea").classList.remove("show");
  $("doneActions").classList.remove("show");
}

function renderJob(job) {
  activeJob = job;
  const active = isActive(job);
  $("fetchBtn").disabled = active;
  $("dlBtn").disabled = active;

  if (!job) return;

  if (active) {
    $("card").classList.add("show");
    if (!currentInfo || !currentInfo.thumbnail) {
      $("thumbWrap").style.display = "none";
    }
    if (!currentInfo && job.title) $("title").textContent = job.title;
    $("progressArea").classList.add("show");
    $("doneActions").classList.remove("show");
    const merging = job.stage === "processing" || job.stage === "saving";
    setProgress(
      Math.floor(job.percent || 0),
      job.stage === "saving" ? "Saving to Downloads…" : merging ? "Merging…" : "Downloading…",
      job.speed
    );
    setStatus('<span class="spinner"></span>Downloading…');
  } else if (job.status === "done") {
    $("card").classList.add("show");
    $("progressArea").classList.add("show");
    $("doneActions").classList.add("show");
    $("barInner").style.width = "100%";
    $("pctText").textContent = "100%";
    $("stageText").innerHTML = '<span class="done-msg">✓ Saved to Downloads</span>';
    setStatus("");
  } else if (job.status === "error") {
    $("progressArea").classList.remove("show");
    $("doneActions").classList.remove("show");
    setStatus(job.error || "Download failed.", true);
  }
}

async function fetchInfo() {
  const url = $("urlInput").value.trim();
  if (!url) return;
  saveSettings();
  $("fetchBtn").disabled = true;
  $("fetchBtn").textContent = "Fetching…";
  setStatus('<span class="spinner"></span>Reading video info…');
  clearCard();

  try {
    const data = await api("/api/info", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url, cookies: $("cookies").value }),
    });
    // Drop any stale finished job so its progress panel doesn't cover the new card.
    if (activeJob) await chrome.runtime.sendMessage({ type: "clearJob" });
    activeJob = null;
    renderInfo(data);
    setStatus("");
  } catch (err) {
    setStatus(err.message || "Failed to fetch video info.", true);
  } finally {
    $("fetchBtn").disabled = false;
    $("fetchBtn").textContent = "Fetch";
  }
}

$("searchForm").addEventListener("submit", (e) => {
  e.preventDefault();
  fetchInfo();
});

// Pasting a link starts the lookup straight away.
$("urlInput").addEventListener("paste", () => setTimeout(fetchInfo, 60));

$("cookies").addEventListener("change", () => {
  saveSettings();
});
$("quality").addEventListener("change", () => saveSettings());

$("dlBtn").addEventListener("click", async () => {
  const url = (currentInfo && currentInfo.url) || $("urlInput").value.trim();
  if (!url) return;
  saveSettings();
  $("dlBtn").disabled = true;
  $("progressArea").classList.add("show");
  $("doneActions").classList.remove("show");
  setProgress(0, "Starting…");

  try {
    const res = await chrome.runtime.sendMessage({
      type: "startDownload",
      payload: {
        url,
        quality: $("quality").value,
        cookies: $("cookies").value,
        title: currentInfo ? currentInfo.title : "",
      },
    });
    if (!res || !res.ok) {
      const msg = (res && res.error) || "Could not start download.";
      throw new Error(/fetch/i.test(msg) ? SERVER_DOWN : msg);
    }
    renderJob(res.job);
  } catch (err) {
    $("dlBtn").disabled = false;
    $("progressArea").classList.remove("show");
    setStatus(err.message || "Could not start download.", true);
  }
});

$("openFolderBtn").addEventListener("click", () => {
  chrome.downloads.showDefaultFolder();
});

chrome.storage.onChanged.addListener((changes, area) => {
  if (area === "session" && changes.job) {
    renderJob(changes.job.newValue || null);
  }
});

(async function init() {
  // Restore saved options.
  const stored = await chrome.storage.local.get("settings");
  if (stored.settings) settings = { ...settings, ...stored.settings };
  $("cookies").value = settings.cookies || "";
  $("quality").value = settings.quality || "1080";

  // Pick up an in-flight (or just finished) download.
  let job = null;
  try {
    const res = await chrome.runtime.sendMessage({ type: "getState" });
    if (res && res.ok) job = res.job;
  } catch (e) {
    /* background not ready yet - ignore */
  }

  if (isActive(job)) {
    renderJob(job);
    return;
  }

  // Prefill from the active tab when it looks like a web page.
  let tabUrl = "";
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    tabUrl = (tab && tab.url) || "";
  } catch (e) {
    /* no access to the tab URL - ignore */
  }

  if (/^https?:\/\//i.test(tabUrl) && !tabUrl.startsWith(BASE)) {
    $("urlInput").value = tabUrl;
    let host = "";
    try {
      host = new URL(tabUrl).hostname;
    } catch (e) {
      /* ignore */
    }
    const isSearchOrGeneric = /(^|\.)(google|bing|duckduckgo|yahoo|yandex)\.[a-z.]+$/i.test(host);
    if (!isSearchOrGeneric) {
      fetchInfo();
      return;
    }
  }

  if (job) renderJob(job);
})();
