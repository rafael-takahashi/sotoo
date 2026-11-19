// sotoo Firefox extension: asks "what are you opening this for?" on new tabs and when a
// tab enters a site (listed distracting sites, or every site in "all" mode), via the
// local sotoo daemon (native messaging). Local files never prompt.
//
// Privacy: no content scripts and no web-accessible resources, so websites can't see
// anything. Only the hostname (or "new tab") is sent to the local daemon, never URLs.
"use strict";

const L = globalThis.SotooLogic;
const HOST = "sotoo";
const CONFIG_REFRESH_MS = 5 * 60 * 1000;

const startedAt = Date.now();
const debug = (...args) => console.debug("[sotoo]", ...args);
const allowances = new L.Allowances();
const inflight = new Map(); // `${tabId}|${site}` -> Promise<BlockingResponse>
const tabUrls = new Map(); // tabId -> URL of the page the tab is currently on
const openers = new Map(); // tabId -> id of the tab it was opened from
const blocked = new Map(); // tabId -> site whose load we cancelled (its error page isn't "being on" it)

let config = {
  prompt_new_tab: false,
  site_mode: "list",
  distracting_sites: [],
  ignored_sites: L.DEFAULT_IGNORED,
  default_site_allowance: 30,
};

// ---- native messaging --------------------------------------------------------
let port = null;
let nextId = 1;
const pending = new Map();

function failAll(error) {
  for (const resolve of pending.values()) resolve({ ok: false, unavailable: true, error });
  pending.clear();
}

function getPort() {
  if (port) return port;
  port = browser.runtime.connectNative(HOST);
  port.onMessage.addListener((msg) => {
    const resolve = pending.get(msg.id);
    if (resolve) {
      pending.delete(msg.id);
      resolve(msg);
    }
  });
  port.onDisconnect.addListener((p) => {
    // Host crashed, not installed, or daemon restart killed it: fail open, reconnect lazily.
    port = null;
    failAll((p && p.error && p.error.message) || "native host disconnected");
  });
  return port;
}

function call(msg) {
  return new Promise((resolve) => {
    const id = nextId++;
    pending.set(id, resolve);
    try {
      getPort().postMessage(Object.assign({}, msg, { id }));
    } catch (e) {
      pending.delete(id);
      resolve({ ok: false, unavailable: true, error: String(e) });
    }
  });
}

function ask(key, target) {
  return call({ op: "intent", key, target });
}

async function refreshConfig() {
  const reply = await call({ op: "config" });
  if (reply.ok && reply.config) {
    config = Object.assign({}, config, reply.config, {
      distracting_sites: L.normalizeSites(reply.config.distracting_sites),
      ignored_sites: L.normalizeSites(L.DEFAULT_IGNORED.concat(reply.config.ignored_sites || [])),
    });
  }
}

// ---- new tabs ------------------------------------------------------------------
async function onTabCreated(tab) {
  if (tab.openerTabId !== undefined) openers.set(tab.id, tab.openerTabId);
  if (!config.prompt_new_tab || !L.isUserNewTab(tab, startedAt, Date.now())) return;
  const reply = await ask("newtab", "new tab");
  const decision = L.decisionOf(reply);
  if (decision === "cancel") {
    try {
      const tabs = await browser.tabs.query({ windowId: tab.windowId });
      // Closing the last tab would close the window (or quit Firefox): leave it.
      if (tabs.length > 1) await browser.tabs.remove(tab.id);
    } catch (_e) {
      /* tab already gone */
    }
  } else if (decision === "proceed" && reply.ok) {
    allowances.coverNextSite(tab.id, reply.budget_minutes, Date.now());
  }
}

// ---- entering sites -----------------------------------------------------------------
function onBeforeRequest(details) {
  if (details.tabId < 0) return undefined; // background/service-worker requests
  if (L.isSearchPage(details.url)) {
    debug("search", details.tabId);
    return undefined;
  }
  const site = L.siteOf(L.hostnameOf(details.url), config);
  if (!site) return undefined;

  // Only entering a site prompts. Staying on it (in-site links, reloads, the site's own
  // full-page navigations, tabs already open before the extension loaded) never does.
  if (L.isSameSiteStay(tabUrls.get(details.tabId), site, config)) {
    debug("stay", details.tabId, site);
    return undefined;
  }

  const now = Date.now();
  const current = tabUrls.get(details.tabId);
  if (L.isFromSearch(current, tabUrls.get(openers.get(details.tabId)))) {
    debug("from search", details.tabId, site); // the search was the intent
    allowances.grant(details.tabId, site, config.default_site_allowance, now);
    return undefined;
  }

  if (allowances.isAllowed(details.tabId, site, now)) {
    debug("allowed", details.tabId, site);
    return undefined;
  }

  const cover = allowances.takeCover(details.tabId, now);
  if (cover) {
    debug("covered by new-tab answer", details.tabId, site);
    allowances.grant(details.tabId, site, cover.budget || config.default_site_allowance, now);
    return undefined;
  }

  // Redirect chains (youtube.com -> www.youtube.com) and repeated clicks share one prompt.
  const key = details.tabId + "|" + site;
  if (inflight.has(key)) return inflight.get(key);

  debug("prompt", details.tabId, site, "from", tabUrls.get(details.tabId) || "(nothing loaded)");
  const p = ask("site:" + site, site)
    .then((reply) => {
      const decision = L.decisionOf(reply);
      debug("decision", details.tabId, site, decision, reply.ok ? reply.reason || "" : reply.error);
      if (decision === "cancel") {
        blocked.set(details.tabId, site);
        return { cancel: true };
      }
      blocked.delete(details.tabId);
      if (decision === "proceed" && reply.ok) {
        allowances.grant(details.tabId, site, reply.budget_minutes || config.default_site_allowance, Date.now());
      }
      return {};
    })
    .finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}

// ---- wiring ------------------------------------------------------------------------
browser.tabs.onCreated.addListener(onTabCreated);
browser.tabs.onRemoved.addListener((tabId) => {
  allowances.clearTab(tabId);
  tabUrls.delete(tabId);
  openers.delete(tabId);
  blocked.delete(tabId);
});
// Track the document a tab has actually loaded. (tabs.onUpdated is not usable here:
// for link-opened tabs Firefox reports the *target* URL before the request is made.)
browser.webNavigation.onCommitted.addListener((details) => {
  if (details.frameId !== 0) return;
  const site = L.siteOf(L.hostnameOf(details.url), config);
  if (site && blocked.get(details.tabId) === site) return; // "blocked by extension" page
  blocked.delete(details.tabId);
  tabUrls.set(details.tabId, details.url);
});
browser.tabs.query({}).then((tabs) => {
  for (const t of tabs) if (t.url && !tabUrls.has(t.id)) tabUrls.set(t.id, t.url);
});
browser.webRequest.onBeforeRequest.addListener(
  onBeforeRequest,
  { urls: ["http://*/*", "https://*/*"], types: ["main_frame"] },
  ["blocking"]
);

refreshConfig();
setInterval(refreshConfig, CONFIG_REFRESH_MS);
// Coming back to Firefox (e.g. from the settings window) picks up changes right away.
browser.windows.onFocusChanged.addListener((windowId) => {
  if (windowId !== browser.windows.WINDOW_ID_NONE) refreshConfig();
});
