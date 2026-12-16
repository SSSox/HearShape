/* HearShape Browser Companion — reports active audible tab URL/title strictly to local HearShape. */
const ENDPOINT = "http://127.0.0.1:8000/api/browser-tab";
const api = typeof browser !== "undefined" ? browser : chrome;

function detectBrowserName() {
  const ua = (navigator.userAgent || "").toLowerCase();
  if (ua.includes("firefox")) return "firefox";
  if (ua.includes("edg/")) return "msedge";
  if (ua.includes("opr/") || ua.includes("opera")) return "opera";
  if (ua.includes("yabrowser")) return "yandex";
  if (ua.includes("vivaldi")) return "vivaldi";
  if (ua.includes("brave")) return "brave";
  return "chrome";
}

// Matched anywhere in the name, so id_token, sessionid and access-token are dropped too.
// The same list is in audio_origin.py (SENSITIVE_QUERY_NAME).
const SENSITIVE_PARAMS = /token|auth|key|secret|pass|session|sid|sig|code|cookie|jwt|credential|otp|nonce|state|ticket/i;

function sanitizeTabUrl(rawUrl) {
  try {
    const u = new URL(String(rawUrl || ""));
    u.hash = "";
    for (const key of Array.from(u.searchParams.keys())) {
      if (SENSITIVE_PARAMS.test(key)) {
        u.searchParams.delete(key);
      }
    }
    return u.toString();
  } catch {
    return "";
  }
}

// Port 8000 may belong to another program, so tab addresses are not sent when it does not answer as HearShape.
// This only avoids a wrong port; it does not authenticate the server: any local program can give the same answer.
const HELLO = "http://127.0.0.1:8000/api/companion/hello";
let helloOkUntil = 0;

async function isHearShape() {
  if (Date.now() < helloOkUntil) return true;
  try {
    const reply = await fetch(HELLO, { cache: "no-store" });
    const data = reply.ok ? await reply.json() : null;
    if (data && data.app === "HearShape") {
      helloOkUntil = Date.now() + 60000;
      return true;
    }
  } catch {
    // Nothing is listening.
  }
  return false;
}

let lastSentSig = "";
let lastSentAt = 0;

async function reportAudibleTab(force = false) {
  try {
    const tabs = await api.tabs.query({ audible: true });
    // Prefer an audible tab that is not HearShape's own local UI.
    const usable = (tabs || []).filter((t) => {
      const u = String(t.url || "");
      return u.startsWith("http://") || u.startsWith("https://");
    }).filter((t) => {
      try {
        const host = new URL(t.url).hostname;
        return host !== "127.0.0.1" && host !== "localhost";
      } catch {
        return false;
      }
    });

    // Prefer active window tab if multiple tabs are audible.
    usable.sort((a, b) => Number(Boolean(b.active)) - Number(Boolean(a.active)));
    const target = usable[0] || null;
    const payload = target
      ? {
          browser: detectBrowserName(),
          url: sanitizeTabUrl(target.url || ""),
          title: target.title || "",
          audible: true,
        }
      : {
          browser: detectBrowserName(),
          url: "",
          title: "",
          audible: false,
        };

    const sig = JSON.stringify(payload);
    const now = Date.now();
    if (!force && sig === lastSentSig && now - lastSentAt < 8000) {
      return;
    }
    if (!(await isHearShape())) return;
    lastSentSig = sig;
    lastSentAt = now;

    const sent = await fetch(ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!sent.ok) helloOkUntil = 0;
  } catch {
    // HearShape is not running locally — silently ignore.
    helloOkUntil = 0;
  }
}

api.tabs.onUpdated.addListener((_tabId, changeInfo) => {
  if ("audible" in changeInfo || "url" in changeInfo || "title" in changeInfo) {
    reportAudibleTab(false);
  }
});
api.tabs.onActivated.addListener(() => reportAudibleTab(false));
api.tabs.onRemoved.addListener(() => reportAudibleTab(true));

// Periodic lightweight heartbeat so HearShape knows the audible tab stays alive.
setInterval(() => reportAudibleTab(false), 7000);
reportAudibleTab(true);
