// Video Downloader - background service worker.
// Talks to the local Flask service (yt-dlp) and saves the finished file
// through the browser's Downloads API so it lands in the Downloads folder.

const BASE = "http://127.0.0.1:8090";
const POLL_MS = 800;

let pollTimer = null;
let pollingJobId = null;

async function getState() {
  const { job } = await chrome.storage.session.get("job");
  return job || null;
}

async function setState(job) {
  await chrome.storage.session.set({ job });
}

function setBadge(text, color) {
  chrome.action.setBadgeText({ text });
  if (color) chrome.action.setBadgeBackgroundColor({ color });
}

function clearBadgeLater(jobId) {
  setTimeout(async () => {
    const job = await getState();
    if (!job || job.jobId !== jobId) return;
    if (job.status === "done" || job.status === "error") {
      chrome.action.setBadgeText({ text: "" });
    }
  }, 8000);
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = null;
  pollingJobId = null;
}

async function ensurePolling() {
  const job = await getState();
  if (!job || !["starting", "downloading", "saving"].includes(job.status)) {
    stopPolling();
    return;
  }
  if (job.status === "saving") {
    // The service worker was restarted after yt-dlp finished but before we
    // handed the file to the browser - finish saving it now.
    await saveFile(job);
    return;
  }
  if (pollTimer && pollingJobId === job.jobId) return;
  stopPolling();
  pollingJobId = job.jobId;
  pollTimer = setInterval(() => pollOnce(job.jobId), POLL_MS);
  pollOnce(job.jobId);
}

async function saveFile(job) {
  try {
    const downloadId = await chrome.downloads.download({
      url: `${BASE}/api/file/${job.jobId}`,
      saveAs: false,
    });
    job.downloadId = downloadId;
    job.status = "done";
    job.stage = "done";
    job.error = null;
    await setState(job);
    setBadge("✓", "#10b981");
    clearBadgeLater(job.jobId);
  } catch (e) {
    job.status = "error";
    job.error = "Download finished, but the browser could not save it: " + (e && e.message ? e.message : e);
    await setState(job);
    setBadge("!", "#f87171");
    clearBadgeLater(job.jobId);
  }
}

async function pollOnce(jobId) {
  const job = await getState();
  if (!job || job.jobId !== jobId) {
    stopPolling();
    return;
  }
  if (job.status !== "starting" && job.status !== "downloading") return;

  try {
    const r = await fetch(`${BASE}/api/progress/${jobId}`, { cache: "no-store" });
    const p = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(p.error || "Download failed.");

    const cur = await getState();
    if (!cur || cur.jobId !== jobId) {
      stopPolling();
      return;
    }

    if (p.status === "downloading") {
      cur.status = "downloading";
      cur.percent = p.percent || 0;
      cur.stage = p.stage || "downloading";
      cur.speed = p.speed || "";
      cur.title = p.title || cur.title;
      await setState(cur);
      setBadge(Math.floor(cur.percent) + "%", "#4f8cff");
    } else if (p.status === "done") {
      stopPolling();
      cur.status = "saving";
      cur.percent = 100;
      cur.stage = "saving";
      cur.title = p.title || cur.title;
      await setState(cur);
      setBadge("…", "#10b981");
      await saveFile(cur);
    } else if (p.status === "error") {
      throw new Error(p.error || "Download failed.");
    }
  } catch (e) {
    stopPolling();
    const cur = await getState();
    if (cur && cur.jobId === jobId) {
      cur.status = "error";
      cur.error = e && e.message ? e.message : String(e);
      await setState(cur);
      setBadge("!", "#f87171");
      clearBadgeLater(jobId);
    }
  }
}

async function startDownload({ url, quality, cookies, title }) {
  const r = await fetch(`${BASE}/api/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, quality: quality || "best", cookies: cookies || "" }),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || "Could not start download.");

  const job = {
    jobId: data.job_id,
    url,
    quality: quality || "best",
    cookies: cookies || "",
    title: title || "",
    status: "starting",
    percent: 0,
    stage: "starting",
    speed: "",
    error: null,
    downloadId: null,
    started: Date.now(),
  };
  await setState(job);
  setBadge("0%", "#4f8cff");
  ensurePolling();
  return job;
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  (async () => {
    try {
      if (msg && msg.type === "getState") {
        await ensurePolling();
        sendResponse({ ok: true, job: await getState(), base: BASE });
      } else if (msg && msg.type === "startDownload") {
        const job = await startDownload(msg.payload || {});
        sendResponse({ ok: true, job });
      } else if (msg && msg.type === "clearJob") {
        stopPolling();
        await chrome.storage.session.remove("job");
        chrome.action.setBadgeText({ text: "" });
        sendResponse({ ok: true });
      } else {
        sendResponse({ ok: false, error: "Unknown message" });
      }
    } catch (e) {
      sendResponse({ ok: false, error: e && e.message ? e.message : String(e) });
    }
  })();
  return true; // keep the message channel open for the async response
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "vd-download-link",
      title: "Download with Video Downloader",
      contexts: ["link"],
    });
  });
});

chrome.runtime.onStartup.addListener(() => {
  ensurePolling();
});

chrome.contextMenus.onClicked.addListener(async (info) => {
  if (info.menuItemId !== "vd-download-link" || !info.linkUrl) return;
  if (info.linkUrl.startsWith(BASE)) return;
  const { settings } = await chrome.storage.local.get("settings");
  const s = settings || {};
  try {
    await startDownload({
      url: info.linkUrl,
      quality: s.quality || "best",
      cookies: s.cookies || "",
    });
  } catch (e) {
    setBadge("!", "#f87171");
    clearBadgeLater(null);
  }
});
