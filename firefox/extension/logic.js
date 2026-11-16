// Pure decision logic for the sotoo extension (no browser APIs; unit-tested with node).
"use strict";

(function (root) {
  const NEW_TAB_URLS = new Set(["about:newtab", "about:home", "about:privatebrowsing"]);

  // Tabs Firefox creates at startup (session restore, home page) are not the user
  // opening a tab; and a browser launched via Rofi was already prompted for.
  const STARTUP_GRACE_MS = 8000;

  // After answering on a new tab, the first distracting site visited in that tab
  // is covered by that answer instead of prompting again.
  const NEWTAB_COVER_MS = 2 * 60 * 1000;

  function isUserNewTab(tab, startedAt, now) {
    if (now - startedAt < STARTUP_GRACE_MS) return false;
    return NEW_TAB_URLS.has(tab.url || "");
  }

  function normalizeSite(entry) {
    let s = String(entry || "").trim().toLowerCase();
    s = s.replace(/^[a-z]+:\/\//, "").replace(/[/?#].*$/, "").replace(/:\d+$/, "");
    s = s.replace(/^\*\./, "").replace(/^www\./, "").replace(/\.$/, "");
    return s;
  }

  function normalizeSites(list) {
    return Array.from(new Set((list || []).map(normalizeSite).filter(Boolean)));
  }

  // Returns the configured site that `hostname` belongs to (exact or subdomain), or null.
  function matchSite(hostname, sites) {
    const host = String(hostname || "").toLowerCase().replace(/\.$/, "");
    if (!host) return null;
    let best = null;
    for (const site of sites) {
      if (host === site || host.endsWith("." + site)) {
        if (!best || site.length > best.length) best = site;
      }
    }
    return best;
  }

  // Public suffixes with two labels, so "globo.com.br" groups as one site (not "com.br").
  const TWO_LABEL_SUFFIXES = new Set([
    "com.br", "net.br", "org.br", "gov.br", "edu.br", "art.br", "blog.br", "app.br", "dev.br",
    "co.uk", "org.uk", "ac.uk", "gov.uk", "com.au", "net.au", "org.au", "co.jp", "ne.jp",
    "co.nz", "co.za", "com.ar", "com.mx", "com.pt", "co.in", "co.kr", "com.cn", "com.tr",
    "github.io", "gitlab.io", "vercel.app", "netlify.app", "pages.dev", "web.app", "herokuapp.com",
  ]);

  // "docs.github.com" -> "github.com"; IPs are their own site.
  function siteKey(hostname) {
    const host = String(hostname || "").toLowerCase().replace(/\.$/, "");
    if (!host) return null;
    if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host) || host.includes(":") || host.startsWith("[")) return host;
    const labels = host.split(".");
    if (labels.length <= 2) return host;
    const lastTwo = labels.slice(-2).join(".");
    return TWO_LABEL_SUFFIXES.has(lastTwo) ? labels.slice(-3).join(".") : lastTwo;
  }

  const DEFAULT_IGNORED = ["localhost", "127.0.0.1", "[::1]", "0.0.0.0"];

  // Which site (if any) a hostname counts as for prompting.
  //   site_mode "list": only configured distracting_sites
  //   site_mode "all":  every http(s) site except ignored_sites
  function siteOf(hostname, cfg) {
    if (!hostname) return null;
    if (cfg.site_mode === "all") {
      if (matchSite(hostname, cfg.ignored_sites || [])) return null;
      return siteKey(hostname);
    }
    return matchSite(hostname, cfg.distracting_sites || []);
  }

  // True when the tab is already on `site` (so this navigation stays within it).
  function isSameSiteStay(currentUrl, site, cfg) {
    if (!currentUrl) return false;
    return siteOf(hostnameOf(currentUrl), cfg) === site;
  }

  function hostnameOf(url) {
    try {
      const u = new URL(url);
      return u.protocol === "http:" || u.protocol === "https:" ? u.hostname : null;
    } catch (_e) {
      return null;
    }
  }

  // Map the daemon/native-host reply to an action. Anything unexpected fails open.
  function decisionOf(reply) {
    if (!reply || !reply.ok) return "proceed";
    if (reply.decision === "cancel") return "cancel";
    if (reply.decision === "bypass") return "bypass";
    return "proceed";
  }

  class Allowances {
    constructor() {
      this.until = new Map(); // `${tabId}|${site}` -> ms timestamp
      this.cover = new Map(); // tabId -> {until, budget}
    }
    isAllowed(tabId, site, now) {
      const key = tabId + "|" + site;
      const t = this.until.get(key);
      if (t === undefined) return false;
      if (now < t) return true;
      this.until.delete(key);
      return false;
    }
    grant(tabId, site, minutes, now) {
      this.until.set(tabId + "|" + site, now + minutes * 60 * 1000);
    }
    coverNextSite(tabId, budget, now) {
      this.cover.set(tabId, { until: now + NEWTAB_COVER_MS, budget: budget || null });
    }
    // If the tab has a fresh new-tab answer, use it up and return it.
    takeCover(tabId, now) {
      const c = this.cover.get(tabId);
      if (!c) return null;
      this.cover.delete(tabId);
      return now < c.until ? c : null;
    }
    clearTab(tabId) {
      this.cover.delete(tabId);
      for (const key of Array.from(this.until.keys())) {
        if (key.startsWith(tabId + "|")) this.until.delete(key);
      }
    }
  }

  const api = {
    NEW_TAB_URLS,
    STARTUP_GRACE_MS,
    NEWTAB_COVER_MS,
    isUserNewTab,
    normalizeSite,
    normalizeSites,
    matchSite,
    hostnameOf,
    siteKey,
    siteOf,
    DEFAULT_IGNORED,
    isSameSiteStay,
    decisionOf,
    Allowances,
  };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.SotooLogic = api;
})(typeof globalThis !== "undefined" ? globalThis : this);
