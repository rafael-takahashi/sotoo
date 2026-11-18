// Run: node --test firefox/test/
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const L = require("../extension/logic.js");

test("new tab detection skips startup grace and link-opened tabs", () => {
  const t0 = 1_000_000;
  const later = t0 + L.STARTUP_GRACE_MS + 1;
  assert.strictEqual(L.isUserNewTab({ url: "about:newtab" }, t0, t0 + 100), false); // session start
  assert.strictEqual(L.isUserNewTab({ url: "about:newtab" }, t0, later), true);
  assert.strictEqual(L.isUserNewTab({ url: "about:home" }, t0, later), true);
  assert.strictEqual(L.isUserNewTab({ url: "about:blank" }, t0, later), false); // middle-clicked link
  assert.strictEqual(L.isUserNewTab({ url: "https://x.org" }, t0, later), false);
});

test("site list normalization", () => {
  assert.deepStrictEqual(
    L.normalizeSites(["https://www.YouTube.com/feed", "*.reddit.com", "x.com:443", "", "youtube.com"]),
    ["youtube.com", "reddit.com", "x.com"]
  );
});

test("matchSite: exact and subdomains, never suffix lookalikes", () => {
  const sites = ["youtube.com", "x.com", "news.ycombinator.com"];
  assert.strictEqual(L.matchSite("youtube.com", sites), "youtube.com");
  assert.strictEqual(L.matchSite("www.youtube.com", sites), "youtube.com");
  assert.strictEqual(L.matchSite("m.youtube.com.", sites), "youtube.com");
  assert.strictEqual(L.matchSite("notyoutube.com", sites), null);
  assert.strictEqual(L.matchSite("box.com", sites), null); // not "x.com"
  assert.strictEqual(L.matchSite("ycombinator.com", sites), null);
  assert.strictEqual(L.matchSite("", sites), null);
});

test("hostnameOf only for web URLs", () => {
  assert.strictEqual(L.hostnameOf("https://www.youtube.com/watch?v=1"), "www.youtube.com");
  assert.strictEqual(L.hostnameOf("about:newtab"), null);
  assert.strictEqual(L.hostnameOf("not a url"), null);
});

test("decisionOf fails open", () => {
  assert.strictEqual(L.decisionOf({ ok: false, unavailable: true }), "proceed");
  assert.strictEqual(L.decisionOf(undefined), "proceed");
  assert.strictEqual(L.decisionOf({ ok: true, decision: "cancel" }), "cancel");
  assert.strictEqual(L.decisionOf({ ok: true, decision: "bypass" }), "bypass");
  assert.strictEqual(L.decisionOf({ ok: true, decision: "weird" }), "proceed");
});

test("allowances are per tab and per site, expire, and clear with the tab", () => {
  const a = new L.Allowances();
  a.grant(1, "youtube.com", 20, 0);
  assert.ok(a.isAllowed(1, "youtube.com", 60_000)); // reload a minute later: no prompt
  assert.ok(!a.isAllowed(2, "youtube.com", 60_000)); // other tab
  assert.ok(!a.isAllowed(1, "reddit.com", 60_000)); // other site
  assert.ok(!a.isAllowed(1, "youtube.com", 20 * 60_000)); // expired
  a.grant(1, "youtube.com", 20, 0);
  a.clearTab(1);
  assert.ok(!a.isAllowed(1, "youtube.com", 1));
});

test("new-tab answer covers only the first site, only briefly", () => {
  const a = new L.Allowances();
  a.coverNextSite(5, 15, 0);
  assert.deepStrictEqual(a.takeCover(5, 1000), { until: L.NEWTAB_COVER_MS, budget: 15 });
  assert.strictEqual(a.takeCover(5, 1000), null); // used up
  a.coverNextSite(6, null, 0);
  assert.strictEqual(a.takeCover(6, L.NEWTAB_COVER_MS + 1), null); // too late
});

test("only entering a site prompts; staying on it does not", () => {
  const sites = { site_mode: "list", distracting_sites: ["youtube.com", "reddit.com"] };
  // already watching YouTube: YouTube's own full-page navigation / reload
  assert.ok(L.isSameSiteStay("https://www.youtube.com/watch?v=a", "youtube.com", sites));
  assert.ok(L.isSameSiteStay("https://m.youtube.com/", "youtube.com", sites));
  // entering from elsewhere / from a new tab / from another distracting site
  assert.ok(!L.isSameSiteStay("https://github.com/", "youtube.com", sites));
  assert.ok(!L.isSameSiteStay("about:newtab", "youtube.com", sites));
  assert.ok(!L.isSameSiteStay(undefined, "youtube.com", sites));
  assert.ok(!L.isSameSiteStay("https://www.reddit.com/r/x", "youtube.com", sites));
});

test("siteKey groups subdomains, handles two-label suffixes and IPs", () => {
  assert.strictEqual(L.siteKey("docs.github.com"), "github.com");
  assert.strictEqual(L.siteKey("github.com"), "github.com");
  assert.strictEqual(L.siteKey("g1.globo.com.br"), "globo.com.br");
  assert.strictEqual(L.siteKey("www.bbc.co.uk"), "bbc.co.uk");
  assert.strictEqual(L.siteKey("user.github.io"), "user.github.io");
  assert.strictEqual(L.siteKey("192.168.0.10"), "192.168.0.10");
  assert.strictEqual(L.siteKey("[::1]"), "[::1]");
});

test("all mode: every web site prompts except ignored and local ones", () => {
  const cfg = {
    site_mode: "all",
    distracting_sites: [],
    ignored_sites: L.normalizeSites(L.DEFAULT_IGNORED.concat(["github.com"])),
  };
  assert.strictEqual(L.siteOf("news.ycombinator.com", cfg), "ycombinator.com");
  assert.strictEqual(L.siteOf("www.youtube.com", cfg), "youtube.com");
  assert.strictEqual(L.siteOf("gist.github.com", cfg), null); // ignored (subdomain too)
  assert.strictEqual(L.siteOf("localhost", cfg), null);
  assert.strictEqual(L.siteOf("127.0.0.1", cfg), null);
  assert.strictEqual(L.siteOf(L.hostnameOf("file:///home/me/notes.html"), cfg), null); // files
  // staying within a site in all mode
  assert.ok(L.isSameSiteStay("https://news.ycombinator.com/", "ycombinator.com", cfg));
  assert.ok(!L.isSameSiteStay("https://www.google.com/search?q=x", "ycombinator.com", cfg));
});

test("list mode only prompts for listed sites", () => {
  const cfg = { site_mode: "list", distracting_sites: ["youtube.com"], ignored_sites: [] };
  assert.strictEqual(L.siteOf("www.youtube.com", cfg), "youtube.com");
  assert.strictEqual(L.siteOf("github.com", cfg), null);
});

test("search result pages are recognised by host and path", () => {
  const yes = [
    "https://www.google.com/search?q=rust+traits",
    "https://www.google.com.br/search?q=x",
    "https://www.google.com/",
    "https://duckduckgo.com/?q=x",
    "https://html.duckduckgo.com/html/?q=x",
    "https://www.bing.com/search?q=x",
    "https://search.brave.com/search?q=x",
    "https://kagi.com/search?q=x",
    "https://www.startpage.com/sp/search",
    "https://www.ecosia.org/search?q=x",
    "https://search.yahoo.com/search?p=x",
  ];
  for (const u of yes) assert.ok(L.isSearchPage(u), u);
  const no = [
    "https://www.google.com/maps/place/x",
    "https://mail.google.com/mail/u/0",
    "https://www.youtube.com/results?search_query=x",
    "https://notgoogle.com/search?q=x",
    "https://www.bing.com/videos/x",
    "about:newtab",
    "file:///home/x/search",
  ];
  for (const u of no) assert.ok(!L.isSearchPage(u), u);
});

test("a result opened from a search is covered by the search", () => {
  const search = "https://www.google.com/search?q=x";
  assert.ok(L.isFromSearch(search, null)); // clicked in the same tab
  assert.ok(L.isFromSearch("about:blank", search)); // middle-clicked into a new tab
  assert.ok(L.isFromSearch(undefined, search)); // new tab, nothing committed yet
  assert.ok(!L.isFromSearch("https://news.ycombinator.com/", search)); // tab moved on
  assert.ok(!L.isFromSearch("https://news.ycombinator.com/", null));
  assert.ok(!L.isFromSearch("about:blank", "https://news.ycombinator.com/"));
  assert.ok(!L.isFromSearch(undefined, undefined));
});
