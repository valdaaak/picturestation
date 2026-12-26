// SPDX-License-Identifier: GPL-3.0-or-later
"use strict";
// Screens of the TV app: address of the server, pairing code, albums and photos, viewer with slideshow, settings.
// Everything is ES5 (Chromium 38 on webOS 3.x). Keys come from ui.js; the server from api.js.

var APP_VERSION = "0.1.8";

// The Best Foto heart: one outline for every state (the same as on the web and in the Android app).
// item.info.best: 0 = not marked, 1 = has the tag, 2 = my suggestion waits for the administrator.
var HEART = '<svg viewBox="0 0 24 24"><path d="M12 20.4C5.6 15.6 3 12.3 3 8.9 3 6.1 5.1 4 7.8 4c1.7 0 3.2.9 4.2 2.3C13 4.9 14.5 4 16.2 4 18.9 4 21 6.1 21 8.9c0 3.4-2.6 6.7-9 11.5z"/></svg>';
function bestOf(item) { return (item && item.info && item.info.best) || 0; }
function heartClass(base, state) { return base + (state === 1 ? " on" : (state === 2 ? " pending" : "")); }
var COLS = 6, TILE = 290, GAP = 16, STEP = TILE + GAP, ROWS_VISIBLE = 3, PAGE = 400;
var INTERVALS = [3, 5, 8, 12, 20, 30];
// pendingBase: the gallery address the setup and pairing screens work on
var STATE = { title: "", user: "", interval: 8, noTimeline: false, sortBy: "filename", sortDir: "asc", pendingBase: "" };

function loadPrefs() {
  var g = API.current();
  STATE.user = g ? g.user : "";
  STATE.title = g ? g.title : "";
  var iv = parseInt(store("ps_interval") || "0", 10);
  if (iv > 0) STATE.interval = iv;
}

// ---------------- galleries ----------------
// Setup and Pair can be left when a screen lies below them (adding a gallery) or another paired gallery exists
function otherGallery() {
  for (var i = 0; i < API.galleries.length; i++) {
    var g = API.galleries[i];
    if (g.sid && g.base !== STATE.pendingBase) return i;
  }
  return -1;
}
function canCancel() { return UI.stack.length > 1 || otherGallery() >= 0; }
function cancelSetup() {
  if (UI.stack.length > 1) { UI.pop(); return; }
  var i = otherGallery();
  if (i >= 0) switchGallery(i);
}
// the screen on top gives way to another (Setup -> Pair), below it the rest of the stack stays
function swapTo(screen) {
  if (UI.stack.length > 1) { UI.pop(); UI.push(screen); } else UI.reset(screen);
}
function changeAddress() { swapTo(setupScreen()); }
function switchGallery(i) {
  COLL = null;
  API.use(i);
  API.save();
  loadPrefs();
  UI.reset(startScreen());
}
function removeGallery(i) {
  var g = API.galleries[i];
  if (!g) return;
  if (g.sid) API.call("auth.php", "SYNO.PhotoStation.Auth", "logout", {}, function () { /* the server forgets the TV */ }, { base: g.base, sid: g.sid });
  var wasActive = i === API.active;
  API.remove(i);
  API.save();
  if (!API.galleries.length) { STATE.pendingBase = ""; UI.reset(setupScreen()); }
  else if (wasActive) switchGallery(API.active);
  else { loadPrefs(); UI.pop(); UI.push(settingsScreen()); }
}

function itemTitle(it) {
  return (it && it.info && (it.info.title || it.info.name)) || (it && it.name) || "";
}

// a lost session (removed under Settings, TV) sends the TV back to a new code
function apiFailed(err) {
  if (err && err.code === "timeout") {
    API.setSid("");
    API.save();
    STATE.pendingBase = API.server;
    UI.reset(pairScreen(t("The session has ended, a new code is needed.")));
    return true;
  }
  return false;
}

// ---------------- address of the server ----------------
function setupScreen(message) {
  var node = el("div", "screen center");
  node.appendChild(el("div", "logo", "Picturestation"));
  var form = el("div", "form");
  form.appendChild(el("div", "label", t("Address of your Picturestation")));
  var input = el("input", "field");
  input.type = "text";
  input.value = STATE.pendingBase || "";
  input.setAttribute("autocapitalize", "off");
  input.setAttribute("autocorrect", "off");
  input.setAttribute("spellcheck", "false");
  form.appendChild(input);
  form.appendChild(el("div", "muted", t("For example photos.example.com or 192.168.1.10")));
  var btn = el("div", "btn", t("Connect"));
  form.appendChild(btn);
  var err = el("div", "err", message || "");
  form.appendChild(err);
  var cancel = null;
  if (canCancel()) { cancel = el("div", "btn", t("Cancel")); form.appendChild(cancel); }
  node.appendChild(form);

  var editing = false, busy = false;
  var focus = new FocusList(cancel ? [input, btn, cancel] : [input, btn], function (i) {
    if (i === 0) edit(); else if (i === 1) connect(); else cancelSetup();
  });
  focus.pointer();
  function edit() { editing = true; input.focus(); }
  input.addEventListener("focus", function () { editing = true; focus.set(0); }, false);
  input.addEventListener("blur", function () { editing = false; }, false);

  function connect() {
    if (busy) return;
    var cands = serverCandidates(input.value);
    if (!cands.length) { err.textContent = t("Address of your Picturestation"); return; }
    busy = true;
    btn.textContent = t("Connecting…");
    err.textContent = "";
    tryNext(0, cands);
  }
  function tryNext(i, cands) {
    if (i >= cands.length) {
      busy = false;
      btn.textContent = t("Connect");
      err.textContent = t("The server did not answer. Check the address and the network.");
      return;
    }
    var base = cands[i];
    API.call("query.php", "SYNO.API.Info", "query", { query: "all" }, function (e, d) {
      if (e && e.code === "network") return tryNext(i + 1, cands);
      busy = false;
      btn.textContent = t("Connect");
      if (e || !d["SYNO.PhotoStation.Auth"]) { err.textContent = t("This is not a Picturestation server."); return; }
      STATE.pendingBase = base;
      swapTo(pairScreen());
    }, { base: base, sid: "" });
  }

  return {
    node: node,
    onKey: function (code) {
      if (editing) {
        if (code === KEY.OK) { input.blur(); editing = false; connect(); return true; }
        if (code === KEY.BACK || code === KEY.ESC) { input.blur(); editing = false; return true; }
        return false;  // typing goes to the input (the TV shows its keyboard)
      }
      return focus.key(code);
    }
  };
}

// ---------------- pairing code ----------------
function pairScreen(message) {
  var node = el("div", "screen center");
  node.appendChild(el("div", "logo", "Picturestation"));
  node.appendChild(el("div", "label", t("Enter this code in Picturestation")));
  var code = el("div", "code", "······");
  node.appendChild(code);
  node.appendChild(el("div", "muted", STATE.pendingBase.replace(/^https:\/\//, "")));
  node.appendChild(el("div", "muted", t("In a browser open the gallery, Settings, TV, and allow this code under your name.")));
  var wait = el("div", "wait", message || t("Waiting for approval…"));
  node.appendChild(wait);
  var btn = el("div", "btn", t("Change address"));
  node.appendChild(btn);
  var btns = [btn];
  if (canCancel()) { var cancel = el("div", "btn", t("Cancel")); node.appendChild(cancel); btns.push(cancel); }
  var focus = new FocusList(btns, function (i) { if (i === 0) changeAddress(); else cancelSetup(); });
  focus.pointer();

  var base = STATE.pendingBase;
  var token = "", timer = null, alive = true, note = message || "";
  function later(fn, ms) { if (timer) clearTimeout(timer); timer = setTimeout(fn, ms); }
  function getCode() {
    API.post("/api/tv/code", { name: deviceName() }, function (e, d) {
      if (!alive) return;
      if (e || !d.code) {
        wait.textContent = e && e.code === "network" ? t("Network error, trying again…") : t("The server did not give a code. Trying again…");
        return later(getCode, 5000);
      }
      token = d.token;
      code.textContent = d.code;
      wait.textContent = note || t("Waiting for approval…");
      note = "";
      later(poll, 3000);
    }, { base: base, sid: "" });
  }
  function poll() {
    API.post("/api/tv/poll", { token: token }, function (e, d) {
      if (!alive) return;
      if (e) { wait.textContent = t("Network error, trying again…"); return later(poll, 5000); }
      if (d.status === "ok") {
        // the gallery joins the list (or replaces its old entry) and becomes the active one
        API.use(API.upsert({ base: base, sid: d.sid, user: d.username || "", title: d.title || "" }));
        API.save();
        loadPrefs();
        UI.reset(startScreen());
        return;
      }
      if (d.status === "pending") return later(poll, 3000);
      note = t("The code has expired, here is a new one.");
      getCode();
    }, { base: base, sid: "" });
  }
  return {
    node: node,
    enter: getCode,
    leave: function () { alive = false; if (timer) clearTimeout(timer); },
    onKey: function (c) { return focus.key(c); }
  };
}

// ---------------- start with a saved session ----------------
function startScreen() {
  var node = el("div", "screen center");
  node.appendChild(el("div", "logo", "Picturestation"));
  var msg = el("div", "wait", t("Connecting…"));
  node.appendChild(msg);
  var timer = null, alive = true;
  function retry() { msg.textContent = t("Network error, trying again…"); timer = setTimeout(go, 5000); }
  function go() {
    var g = API.current();
    if (!g) { STATE.pendingBase = ""; UI.reset(setupScreen()); return; }
    STATE.pendingBase = g.base;
    if (!g.sid) { UI.reset(pairScreen()); return; }
    API.call("info.php", "SYNO.PhotoStation.Info", "getinfo", {}, function (e, d) {
      if (!alive) return;
      if (e) { if (!apiFailed(e)) retry(); return; }
      STATE.title = d.title || STATE.title;
      STATE.noTimeline = !!d.disable_timeline;
      STATE.sortBy = d.sort_by || "filename";
      STATE.sortDir = d.sort_direction || "asc";
      g.title = STATE.title;
      API.save();
      API.call("auth.php", "SYNO.PhotoStation.Auth", "checkauth", {}, function (e2, a) {
        if (!alive) return;
        if (e2) { if (!apiFailed(e2)) retry(); return; }
        if (!a.username) {
          API.setSid("");
          API.save();
          UI.reset(pairScreen(t("The session has ended, a new code is needed.")));
          return;
        }
        STATE.user = a.username;
        g.user = STATE.user;
        API.save();
        UI.reset(browseScreen(null));
      });
    });
  }
  return {
    node: node,
    enter: go,
    leave: function () { alive = false; if (timer) clearTimeout(timer); },
    onKey: function (code) {
      if (code === KEY.BACK || code === KEY.ESC) { changeAddress(); return true; }
      return false;
    }
  };
}

// ---------------- collections: smart albums, people, tags, places ----------------
// The lists behind the Collections, as the web gallery keeps them (one minute, per gallery).
var COLL = null;
function getCollections(fresh, cb) {
  if (COLL && !fresh && COLL.base === API.server && Date.now() - COLL.t < 60000) return cb(null, COLL);
  var out = { smart: [], tags: [], places: [], people: [], t: 0, base: API.server }, left = 4, fail = null;
  function part(key, script, api, params, field) {
    API.call(script, api, "list", params, function (e, d) {
      // a list the gallery does not offer (people turned off) stays empty; a lost session or network fails all
      if (e && e.code !== "api") fail = e;
      else if (!e) out[key] = d[field] || [];
      if (--left) return;
      if (fail) return cb(fail);
      out.t = Date.now();
      COLL = out;
      cb(null, out);
    });
  }
  part("smart", "smart_album.php", "SYNO.PhotoStation.SmartAlbum", {}, "smart_albums");
  part("tags", "tag.php", "SYNO.PhotoStation.Tag", { type: "desc", limit: 5000 }, "tags");
  part("places", "tag.php", "SYNO.PhotoStation.Tag", { type: "geo", limit: 5000 }, "tags");
  part("people", "tag.php", "SYNO.PhotoStation.Tag", { type: "people", limit: 5000 }, "tags");
}
function collCount(it) { return (it.info && it.info.count) || 0; }
function byCount(a, b) { return collCount(b) - collCount(a); }
// a tile of the Collections (People, Tags, Places, a country): it shows the cover of its biggest entry
function collTile(kind, title, of, cc) {
  var cover = null;
  for (var i = 0; i < of.length; i++) {
    if (of[i].thumbnail_status !== "default" && (!cover || collCount(of[i]) > collCount(cover))) cover = of[i];
  }
  return { type: "coll", kind: kind, name: title, cc: cc || "", cover: cover };
}
// One page of the Collections as entries. The root: the smart albums, then People, Tags and Places;
// tags by name; places by country and then by the number of photos.
function collectionPage(where, c) {
  var i, out = [];
  if (where.coll === "people") return c.people.slice();
  if (where.coll === "tags") {
    return c.tags.slice().sort(function (a, b) { return String(a.name).localeCompare(String(b.name)); });
  }
  if (where.coll === "places" && !where.cc) {
    var groups = {}, order = [];
    for (i = 0; i < c.places.length; i++) {
      var p = c.places[i], cc = (p.info && p.info.cc) || "";
      if (!groups[cc]) { groups[cc] = { cc: cc, name: (p.info && p.info.country) || cc, items: [], count: 0 }; order.push(groups[cc]); }
      groups[cc].items.push(p);
      groups[cc].count += collCount(p);
    }
    order.sort(function (a, b) { return b.count - a.count; });
    for (i = 0; i < order.length; i++) out.push(collTile("places", order[i].name, order[i].items, order[i].cc));
    return out;
  }
  if (where.coll === "places") {
    var list = [];
    for (i = 0; i < c.places.length; i++) if (((c.places[i].info && c.places[i].info.cc) || "") === where.cc) list.push(c.places[i]);
    list.sort(byCount);
    for (i = 0; i < list.length; i++) {
      // inside a country the tile says only the place ("Donovaly", not "Donovaly, Slovakia")
      out.push({ id: list[i].id, type: list[i].type, name: String(list[i].name).split(", ")[0],
        thumbnail_status: list[i].thumbnail_status, additional: list[i].additional, info: { count: collCount(list[i]) } });
    }
    return out;
  }
  out = c.smart.slice();
  if (c.people.length) out.push(collTile("people", t("People"), c.people));
  out.push(collTile("tags", t("Tags"), c.tags));
  if (c.places.length) out.push(collTile("places", t("Places"), c.places));
  return out;
}

// ---------------- albums and photos ----------------
// where: null = root of the gallery, {latest: true} = newest photos, an album item, {coll: "root" | "people" |
// "tags" | "places", cc, country} = a page of the Collections, {group: item} = the photos of a tag, person,
// place or smart album
function browseScreen(where) {
  var node = el("div", "screen");
  var head = el("div", "head");
  var title = el("div", "title");
  var count = el("div", "count");
  head.appendChild(title);
  head.appendChild(count);
  node.appendChild(head);
  var wrap = el("div", "gridwrap");
  var grid = el("div", "grid");
  wrap.appendChild(grid);
  node.appendChild(wrap);
  var msg = el("div", "message", t("Loading…"));
  node.appendChild(msg);

  var isRoot = !where, latest = !!(where && where.latest);
  var coll = (where && where.coll) || "", group = (where && where.group) || null;
  title.textContent = isRoot ? (STATE.title || "Picturestation")
    : latest ? t("Latest photos")
    : group ? itemTitle(group)
    : coll === "people" ? t("People")
    : coll === "tags" ? t("Tags")
    : coll === "places" ? (where.country || t("Places"))
    : coll ? t("Collections")
    : itemTitle(where);

  var entries = [];      // {kind, item, tile, img, src, media}
  var media = [];        // photos and videos in order, for the viewer
  var mediaIndex = [];   // media index -> entries index
  var total = 0, loaded = 0, loading = false, focus = -1, scrollRow = 0, alive = true, pendingMore = null, failed = false;

  function duration(item) {
    var s = Math.round((item.info && item.info.duration) || 0);
    return s ? Math.floor(s / 60) + ":" + (s % 60 < 10 ? "0" : "") + (s % 60) : "video";
  }

  function drawTileHeart(ent) {
    var s = bestOf(ent.item);
    if (!s) { if (ent.heart) { ent.tile.removeChild(ent.heart); ent.heart = null; } return; }
    if (!ent.heart) { ent.heart = el("div", "heart"); ent.heart.innerHTML = HEART; ent.tile.appendChild(ent.heart); }
    ent.heart.className = heartClass("heart", s);
  }

  function addEntry(kind, item) {
    var i = entries.length;
    var tile = el("div", "tile " + kind);
    tile.style.left = (i % COLS) * STEP + "px";
    tile.style.top = Math.floor(i / COLS) * STEP + "px";
    var ent = { kind: kind, item: item, tile: tile, img: null, src: "" };
    if (kind === "latest" || kind === "settings" || kind === "gallery" || kind === "collections") {
      tile.className += " special" + (kind === "gallery" ? " gallery" : "");
      tile.appendChild(el("div", "glyph" + (kind === "settings" ? " gear" : (kind === "collections" ? " stack" : ""))));
      var label = kind === "latest" ? t("Latest photos") : (kind === "settings" ? t("Settings")
        : (kind === "collections" ? t("Collections")
        : (item.title || item.base.replace(/^https:\/\//, ""))));   // another paired gallery
      tile.appendChild(el("div", null, label));
    } else {
      var shown = kind === "coll" ? item.cover : item;   // a Collections tile shows the cover of its biggest entry
      if (shown && shown.thumbnail_status && shown.thumbnail_status !== "default") ent.src = API.thumb(shown, "small");
      else tile.appendChild(el("div", "ph"));
      if (kind === "album" || kind === "group" || kind === "coll") tile.appendChild(el("div", "cap", itemTitle(item)));
      if (kind === "video") tile.appendChild(el("div", "badge", duration(item)));
      if (kind === "photo" && item.info && item.info.live) tile.appendChild(el("div", "badge", "LIVE"));
      if (kind === "photo" || kind === "video") drawTileHeart(ent);
    }
    if (kind === "photo" || kind === "video") { ent.media = media.length; mediaIndex.push(i); media.push(item); }
    tile.addEventListener("mouseover", function () { setFocusIdx(i); }, false);
    tile.addEventListener("click", function () { setFocusIdx(i); activate(); }, false);
    entries.push(ent);
    grid.appendChild(tile);
  }

  function load() {
    if (loading || failed) return;
    loading = true;
    var cb = function (e, d) {
      loading = false;
      if (!alive) return;
      if (e) {
        if (apiFailed(e)) return;
        if (e.code === "network") { msg.textContent = t("Network error, trying again…"); msg.removeAttribute("hidden"); setTimeout(load, 5000); return; }
        failed = true;
        msg.textContent = e.code === "api" && e.error === 418 ? t("This album needs a password.") : t("The photo could not be loaded.");
        msg.removeAttribute("hidden");
        return;
      }
      var items = d.items || [];
      if (loaded === 0 && isRoot && !STATE.noTimeline) addEntry("latest", null);
      if (loaded === 0 && isRoot) addEntry("collections", null);
      if (loaded === 0 && isRoot) {
        for (var gi = 0; gi < API.galleries.length; gi++) {
          if (gi !== API.active) addEntry("gallery", { index: gi, title: API.galleries[gi].title, base: API.galleries[gi].base });
        }
      }
      for (var i = 0; i < items.length; i++) {
        var ty = items[i].type;
        addEntry(ty === "album" ? "album" : ty === "video" ? "video" : ty === "coll" ? "coll"
          : (ty === "tag" || ty === "smart") ? "group" : "photo", items[i]);
      }
      loaded += items.length;
      total = Math.max(d.total || 0, loaded);
      if (loaded >= total && isRoot) addEntry("settings", null);
      msg.setAttribute("hidden", "");
      if (!entries.length) { msg.textContent = t("No photos here."); msg.removeAttribute("hidden"); }
      count.textContent = tn(total, "{n} item", "{n} items");
      if (focus < 0 && entries.length) setFocusIdx(0);
      loadVisible();
      if (pendingMore) { var f = pendingMore; pendingMore = null; f(); }
    };
    if (coll) {
      getCollections(coll === "root", function (e, c) {
        if (e) return cb(e);
        var page = collectionPage(where, c);
        cb(null, { items: page, total: page.length });
      });
    } else if (latest || group) {
      var q = { type: "photo,video", offset: loaded, limit: PAGE,
        sort_by: "takendate", sort_direction: "desc", additional: "thumb_size,video_codec" };
      if (group) q[String(group.id).indexOf("smart_") === 0 ? "filter_smart" : "filter_tag"] = group.id;
      API.call("photo.php", "SYNO.PhotoStation.Photo", "list", q, cb);
    } else {
      API.call("album.php", "SYNO.PhotoStation.Album", "list", { id: isRoot ? null : where.id, type: "album,photo,video",
        offset: loaded, limit: PAGE, sort_by: STATE.sortBy, sort_direction: STATE.sortDir,
        additional: "thumb_size,video_codec" }, cb);
    }
  }

  // Live Photo: when the focus rests on its tile, the motion plays once, muted. The short wait keeps a quick run
  // over the grid from downloading many clips; only one plays at a time.
  var liveTimer = null, liveVid = null, paused = false;   // paused: another screen (the viewer) is on top
  function stopLive() {
    if (liveTimer) { clearTimeout(liveTimer); liveTimer = null; }
    if (liveVid) {
      try { liveVid.pause(); liveVid.removeAttribute("src"); liveVid.load(); } catch (e) { /* gone */ }
      if (liveVid.parentNode) liveVid.parentNode.removeChild(liveVid);
      liveVid = null;
    }
  }
  function startLive(e) {
    stopLive();
    if (paused || !e || e.kind !== "photo" || !e.item.info || !e.item.info.live) return;
    liveTimer = setTimeout(function () {
      liveTimer = null;
      var v = el("video", "live");
      v.muted = true;
      v.setAttribute("muted", "");
      v.setAttribute("autoplay", "");
      v.addEventListener("playing", function () { v.className = "live on"; }, false);
      v.addEventListener("ended", stopLive, false);
      v.addEventListener("error", stopLive, false);
      v.src = API.video({ id: e.item.info.live });
      e.tile.appendChild(v);
      liveVid = v;
    }, 300);
  }

  function setFocusIdx(i) {
    if (i < 0 || i >= entries.length || i === focus) return;
    if (focus >= 0) setFocus(entries[focus].tile, false);
    focus = i;
    setFocus(entries[i].tile, true);
    startLive(entries[i]);
    var row = Math.floor(i / COLS);
    if (row < scrollRow) scrollRow = row;
    else if (row > scrollRow + ROWS_VISIBLE - 1) scrollRow = row - ROWS_VISIBLE + 1;
    var y = -scrollRow * STEP;
    grid.style.webkitTransform = "translateY(" + y + "px)";
    grid.style.transform = "translateY(" + y + "px)";
    loadVisible();
    if (loaded < total && i >= entries.length - COLS * 2) load();
  }

  // thumbnails only around the visible rows; far away ones are dropped again (the TV has little memory)
  function loadVisible() {
    var first = Math.max(0, (scrollRow - 1) * COLS), last = Math.min(entries.length, (scrollRow + ROWS_VISIBLE + 1) * COLS);
    var far = COLS * 6;
    for (var i = 0; i < entries.length; i++) {
      var e = entries[i];
      if (!e.src) continue;
      if (i >= first && i < last) {
        if (!e.img) {
          e.img = el("img");
          e.img.onerror = function () { this.style.visibility = "hidden"; };
          e.img.src = e.src;
          e.tile.insertBefore(e.img, e.tile.firstChild);
        }
      } else if (e.img && (i < first - far || i >= last + far)) {
        e.tile.removeChild(e.img);
        e.img = null;
      }
    }
  }

  function activate() {
    var e = entries[focus];
    if (!e) return;
    stopLive();
    if (e.kind === "latest") UI.push(browseScreen({ latest: true }));
    else if (e.kind === "collections") UI.push(browseScreen({ coll: "root" }));
    else if (e.kind === "coll") UI.push(browseScreen({ coll: e.item.kind, cc: e.item.cc, country: e.item.cc ? e.item.name : "" }));
    else if (e.kind === "group") UI.push(browseScreen({ group: e.item }));
    else if (e.kind === "gallery") switchGallery(e.item.index);
    else if (e.kind === "settings") UI.push(settingsScreen());
    else if (e.kind === "album") UI.push(browseScreen(e.item));
    else UI.push(viewerScreen(self, e.media, false));
  }

  var self = {
    node: node,
    media: media,
    enter: load,
    leave: function () { alive = false; stopLive(); },
    pause: function () { paused = true; stopLive(); },
    resume: function () { paused = false; },
    hasMore: function () { return loaded < total; },
    more: function (cb) { if (loaded < total && alive) { pendingMore = cb; load(); } else cb(); },
    focusMedia: function (m) { if (mediaIndex[m] !== undefined) setFocusIdx(mediaIndex[m]); },
    bestChanged: function (m) { if (mediaIndex[m] !== undefined) drawTileHeart(entries[mediaIndex[m]]); },
    onKey: function (code) {
      if (!entries.length) return false;
      if (code === KEY.LEFT) { setFocusIdx(focus - 1); return true; }
      if (code === KEY.RIGHT) { setFocusIdx(focus + 1); return true; }
      if (code === KEY.UP) { if (focus >= COLS) setFocusIdx(focus - COLS); return true; }
      if (code === KEY.DOWN) { setFocusIdx(Math.min(entries.length - 1, focus + COLS)); return true; }
      if (code === KEY.CH_UP) { setFocusIdx(Math.max(0, focus - COLS * ROWS_VISIBLE)); return true; }
      if (code === KEY.CH_DOWN) { setFocusIdx(Math.min(entries.length - 1, focus + COLS * ROWS_VISIBLE)); return true; }
      if (code === KEY.OK) { activate(); return true; }
      if ((code === KEY.PLAY || code === KEY.RED) && media.length) {  // the Magic Remote has no Play key
        var m = entries[focus].media;
        UI.push(viewerScreen(self, m === undefined ? 0 : m, true));
        return true;
      }
      return false;
    }
  };
  return self;
}

// ---------------- viewer and slideshow ----------------
function viewerScreen(browse, index, autoplay) {
  var node = el("div", "screen viewer");
  var stage = el("div");
  node.appendChild(stage);
  var spinner = el("div", "loading");
  node.appendChild(spinner);
  var counter = el("div", "corner counter");
  node.appendChild(counter);
  var playTag = el("div", "corner play hide");  // a play triangle while the slideshow runs, two bars when paused
  playTag.appendChild(el("span", "tri"));
  playTag.appendChild(el("span", "bars"));
  node.appendChild(playTag);
  var heart = el("div", "corner heart");   // the Best Foto heart, toggled with the yellow button
  heart.innerHTML = HEART;
  node.appendChild(heart);
  var heartHidden = false, bestBusy = false;
  function drawHeart() { heart.className = heartClass("corner heart", bestOf(list[cur])) + (heartHidden ? " hide" : ""); }
  function toggleBest() {
    var item = list[cur], at = cur;
    if (!item || bestBusy) return;
    var was = bestOf(item);
    bestBusy = true;
    API.call("best.php", "SYNO.PhotoStation.Best", "set", { id: item.id, value: was ? 0 : 1 }, function (e, d) {
      bestBusy = false;
      if (!alive) return;
      if (e) {
        UI.toast(e.error === 496 ? t("Only the administrator can take a photo out of Best Foto.")
          : (e.error === 497 ? t("Too many suggestions are waiting.") : t("Best Foto could not be saved.")), 4000);
        return;
      }
      item.info.best = d.best || 0;
      if (details[item.id]) details[item.id].best = item.info.best;
      browse.bestChanged(at);
      showOverlay();
      UI.toast(d.synology === "failed" || d.synology === "missing" ? t("Saved here, but not written to Synology Photos.")
        : (d.best === 2 ? t("Sent to the administrator for approval.")
        : (d.best === 1 ? t("Added to Best Foto.") : (was === 2 ? t("Suggestion taken back.") : t("Removed from Best Foto.")))));
    });
  }
  var tagTimer = null;
  function showTag(state, ms) {
    // state: "playing" | "paused" | "" ; ms > 0 hides it again after that time
    if (tagTimer) { clearTimeout(tagTimer); tagTimer = null; }
    playTag.className = "corner play" + (state ? " " + state : " hide");
    if (state && ms) tagTimer = setTimeout(function () { playTag.className = "corner play hide"; }, ms);
  }
  var ov = el("div", "ov");
  var name = el("div", "name"), meta = el("div", "meta"), who = el("div", "who");
  ov.appendChild(name);
  ov.appendChild(meta);
  ov.appendChild(who);  // people on the photo (from Synology Photos) and the place
  var details = {};
  function fetchDetails(i, item) {
    function apply(info) {
      if (cur !== i) return;
      var parts = [];
      if (info.people && info.people.length) parts.push(info.people.map(function (p) { return p.name; }).join(", "));
      if (info.place) parts.push(info.place);
      who.textContent = parts.join("   ·   ");
    }
    if (details[item.id]) { apply(details[item.id]); return; }
    API.call("photo.php", "SYNO.PhotoStation.Photo", "getinfo", { id: item.id, additional: "tags" }, function (e, d) {
      if (e || !d || !d[0] || !d[0].info) return;
      details[item.id] = d[0].info;
      apply(d[0].info);
    });
  }
  ov.appendChild(el("div", "hint", t("OK: details · Red: slideshow · Green: pause · Yellow: Best Foto · Blue: info · Back: close")));
  node.appendChild(ov);

  // Info panel (blue button): what the phone app shows under Info, read only. It stays open while moving
  // between photos; up and down scroll it, Blue or Back close it.
  var panel = el("div", "info hide"), panelOpen = false;
  node.appendChild(panel);
  function fmtSize(n) {
    n = Number(n) || 0;
    if (n <= 0) return "";
    if (n >= 1073741824) return (n / 1073741824).toFixed(2) + " GB";
    if (n >= 1048576) return (n / 1048576).toFixed(1) + " MB";
    return Math.max(1, Math.round(n / 1024)) + " kB";
  }
  function val(o, k) {
    var v = o && o[k];
    if (v === undefined || v === null) return "";
    v = String(v).replace(/^\s+|\s+$/g, "");
    return (v === "0" || v === "null") ? "" : v;
  }
  function join2(a, b) { return a && b ? (b.indexOf(a) === 0 ? b : a + " " + b) : (a || b); }
  function names(arr) {
    var out = [], i;
    for (i = 0; arr && i < arr.length; i++) if (arr[i] && arr[i].name) out.push(arr[i].name);
    return out.join(", ");
  }
  function fillPanel() {
    var item = list[cur], at = cur;
    if (!item) return;
    panel.innerHTML = "";
    panel.scrollTop = 0;
    panel.appendChild(el("div", "title", itemTitle(item)));
    var body = el("div");
    body.appendChild(el("div", "note", t("Loading…")));
    panel.appendChild(body);
    function row(k, v, cls) {
      if (!v) return;
      var r = el("div", "r" + (cls ? " " + cls : ""));
      r.appendChild(el("div", "k", k));
      r.appendChild(el("div", "v", v));
      body.appendChild(r);
    }
    API.call("photo.php", "SYNO.PhotoStation.Photo", "getinfo", { id: item.id, additional: "photo_exif,video_codec,tags" }, function (e, d) {
      if (!alive || !panelOpen || cur !== at) return;
      body.innerHTML = "";
      var it = d && (d.items ? d.items[0] : d[0]);
      if (e || !it) { body.appendChild(el("div", "note", t("The details could not be loaded."))); return; }
      var info = it.info || {}, add = it.additional || {}, ex = add.photo_exif || {}, vc = add.video_codec || {};
      row(t("Date"), info.takendate ? fmtDate(info.takendate) : "");
      var rx = Number(info.resolutionx) || 0, ry = Number(info.resolutiony) || 0;
      row(t("Dimensions"), rx > 0 && ry > 0 ? rx + " × " + ry : "");
      row(t("Size"), fmtSize(info.size));
      if (it.type === "video") {
        var ms = Number(info.duration) || 0;
        row(t("Length"), ms > 0 ? Math.floor(ms / 60000) + ":" + ("0" + Math.floor(ms / 1000) % 60).slice(-2) : "");
        row(t("Format"), [val(vc, "vcodec"), val(vc, "acodec")].filter(function (x) { return x; }).join(" / "));
      }
      row(t("Camera"), join2(val(ex, "camera"), val(ex, "camera_model")));
      row(t("Lens"), val(ex, "lens"));
      row(t("Exposure"), val(ex, "exposure"));
      row(t("Aperture"), val(ex, "aperture"));
      row("ISO", val(ex, "iso"));
      row(t("Focal length"), val(ex, "focal_length"));
      var loc = String(add.file_location || "").replace(/^\/+|\/+$/g, ""), cut = loc.lastIndexOf("/");
      row(t("Album"), cut > 0 ? loc.slice(0, cut) : "");
      row(t("Place"), val(info, "place"));
      row(t("In the photo"), names(info.people), "who");
      row(t("Tags"), names(info.tags));
      row(t("Description"), val(info, "description"));
      API.call("comment.php", "SYNO.PhotoStation.Comment", "list", { id: item.id }, function (e2, d2) {
        if (!alive || !panelOpen || cur !== at) return;
        var cs = (!e2 && d2 && d2.comments) || [], i;
        if (!cs.length) return;
        body.appendChild(el("div", "sub", t("Comments")));
        for (i = 0; i < cs.length; i++) {
          var c = el("div", "c");
          c.appendChild(el("div", "by", (cs[i].name || "") + "   " + String(cs[i].date || "").slice(0, 16)));
          c.appendChild(el("div", "tx", cs[i].comment || ""));
          body.appendChild(c);
        }
      });
    });
  }
  function setPanel(on) {
    panelOpen = on;
    panel.className = on ? "info" : "info hide";
    if (on) { if (hideTimer) clearTimeout(hideTimer); hideOverlay(); fillPanel(); }
    else panel.innerHTML = "";
  }

  var list = browse.media;
  var cur = -1, playing = false, timer = null, hideTimer = null, alive = true, current = null, preloads = [];
  var firstShow = true, liveV = null, imgReady = false;   // imgReady: the photo under the motion has loaded

  // Live Photo: the motion plays once over the photo when the viewer moves to it (arrows, slideshow), muted;
  // the photo opened from the grid only goes full screen (its motion played in the grid already)
  function stopLiveV() {
    if (!liveV) return;
    try { liveV.pause(); liveV.removeAttribute("src"); liveV.load(); } catch (e) { /* gone */ }
    if (liveV.parentNode) liveV.parentNode.removeChild(liveV);
    liveV = null;
  }
  function playLiveV(item) {
    stopLiveV();
    var v = el("video", "full live");
    v.muted = true;
    v.setAttribute("muted", "");
    v.setAttribute("autoplay", "");
    v.addEventListener("playing", function () { v.className = "full live on"; }, false);
    v.addEventListener("ended", liveDone, false);
    v.addEventListener("error", liveDone, false);
    v.src = API.video({ id: item.info.live });
    stage.appendChild(v);
    liveV = v;
  }

  // the motion has played: the slideshow zoom and interval of the photo start now (the clip is not zoomed)
  function liveDone() {
    stopLiveV();
    if (imgReady && current && current.tagName === "IMG") { zoomStart(current); schedule(); }
  }

  function clearStage() {
    if (timer) { clearTimeout(timer); timer = null; }
    imgReady = false;
    stopLiveV();
    if (current) {
      if (current.tagName === "VIDEO") { try { current.pause(); current.removeAttribute("src"); current.load(); } catch (e) { /* gone */ } }
      if (current.parentNode) current.parentNode.removeChild(current);
      current = null;
    }
  }

  function preload(i) {
    if (i < 0 || i >= list.length || list[i].type === "video") return;
    var im = new Image();
    im.src = API.thumb(list[i], "large");
    preloads.push(im);
    if (preloads.length > 4) preloads.shift();
  }

  function schedule() {
    if (timer) clearTimeout(timer);
    timer = null;
    if (!playing || !alive || document.hidden) return;
    timer = setTimeout(function () { show(cur + 1); }, STATE.interval * 1000);
  }

  function show(i) {
    if (!alive) return;
    if (i < 0) i = list.length - 1;
    if (i >= list.length) {
      if (browse.hasMore()) { browse.more(function () { show(i < list.length ? i : 0); }); return; }
      i = 0;
    }
    cur = i;
    var item = list[i];
    clearStage();
    spinner.removeAttribute("hidden");
    if (item.type === "video") {
      var v = el("video", "full");
      v.setAttribute("autoplay", "");
      v.addEventListener("playing", function () { spinner.setAttribute("hidden", ""); }, false);
      v.addEventListener("ended", function () { if (playing) show(cur + 1); }, false);
      v.addEventListener("error", function () {
        spinner.setAttribute("hidden", "");
        UI.toast(t("The video could not be played."));
        if (playing) timer = setTimeout(function () { show(cur + 1); }, 2000);
      }, false);
      v.src = API.video(item);
      stage.appendChild(v);
      current = v;
      var vc = item.additional && item.additional.video_codec;
      if (vc && (vc.rotation === 90 || vc.rotation === 180 || vc.rotation === 270) && vc.tv_version !== "ready") {
        UI.toast(t("The upright copy of this video is being prepared; playing the original for now."), 6000);
      }
    } else {
      var im = el("img", "full");
      im.onload = function () {
        spinner.setAttribute("hidden", "");
        imgReady = true;
        if (!liveV) { zoomStart(im); schedule(); }   // with a motion playing: when it has played (liveDone)
      };
      im.onerror = function () {
        spinner.setAttribute("hidden", "");
        UI.toast(t("The photo could not be loaded."));
        schedule();
      };
      im.src = API.thumb(item, "large");
      stage.appendChild(im);
      current = im;
      if (!firstShow && item.info && item.info.live) playLiveV(item);
      preload(i + 1);
      preload(i - 1);
    }
    firstShow = false;
    counter.textContent = (i + 1) + " / " + list.length + (browse.hasMore() ? "+" : "");
    name.textContent = itemTitle(item);
    meta.textContent = fmtDate(item.info && item.info.takendate);
    who.textContent = "";
    fetchDetails(i, item);
    if (panelOpen) fillPanel(); else showOverlay();
    browse.focusMedia(i);
  }

  function showOverlay() {
    setFocus(ov, false);
    ov.className = "ov";
    counter.className = "corner counter";
    heartHidden = false;
    drawHeart();
    if (hideTimer) clearTimeout(hideTimer);
    hideTimer = setTimeout(hideOverlay, 3500);
  }
  function hideOverlay() {
    ov.className = "ov hide";
    counter.className = "corner counter hide";
    heartHidden = true;
    drawHeart();
  }
  function toggleOverlay() {
    if (ov.className.indexOf("hide") >= 0) showOverlay(); else { if (hideTimer) clearTimeout(hideTimer); hideOverlay(); }
  }

  // slideshow zoom: the photo grows slowly from fitting the screen to filling it (a portrait photo ends
  // edge to edge) over the slide's time; a pause holds the zoom, the next photo starts fitted again
  function coverScale(im) {
    var w = im.naturalWidth, h = im.naturalHeight;
    if (!w || !h) return 1;
    return Math.max(1920 / w, 1080 / h) / Math.min(1920 / w, 1080 / h);
  }
  function currentScale(im) {
    var cs = window.getComputedStyle(im);
    var m = /matrix\(([^,]+),/.exec(cs.webkitTransform || cs.transform || "");
    return m ? parseFloat(m[1]) : 1;
  }
  function zoomStart(im) {
    if (!playing || !im || im.tagName !== "IMG") return;
    var k = coverScale(im);
    if (k < 1.02) return;
    var a = currentScale(im);
    if (a >= k) return;
    var secs = STATE.interval * (k - a) / (k - 1);
    im.style.webkitTransition = "-webkit-transform " + secs + "s linear";
    im.style.transition = "transform " + secs + "s linear";
    void im.offsetWidth;  // a reflow, so the transition runs from the scale shown now
    im.style.webkitTransform = "scale(" + k + ")";
    im.style.transform = "scale(" + k + ")";
  }
  function zoomHold(im) {
    if (!im || im.tagName !== "IMG") return;
    var a = currentScale(im);
    im.style.webkitTransition = "none";
    im.style.transition = "none";
    im.style.webkitTransform = "scale(" + a + ")";
    im.style.transform = "scale(" + a + ")";
  }

  function setPlaying(on) {
    var was = playing;
    playing = on;
    var video = current && current.tagName === "VIDEO";
    if (video) { if (on) current.play(); else current.pause(); }
    else if (on) zoomStart(current); else zoomHold(current);
    if (on) showTag("playing", 0);
    else if (video) showTag("paused", 0);          // the frozen frame stays marked
    else if (was) showTag("paused", 3000);         // a stopped slideshow of photos: brief note
    else showTag("", 0);
    if (on) schedule(); else if (timer) { clearTimeout(timer); timer = null; }
  }

  function seek(delta) {
    if (current && current.tagName === "VIDEO") {
      try { current.currentTime = Math.max(0, current.currentTime + delta); } catch (e) { /* not seekable */ }
      return true;
    }
    return false;
  }

  // the Magic Remote pointer: left third = previous, right third = next, middle = details; wheel = next/previous
  heart.addEventListener("click", function (e) { e.stopPropagation(); toggleBest(); }, false);
  panel.addEventListener("click", function (e) { e.stopPropagation(); }, false);
  node.addEventListener("click", function (e) {
    if (panelOpen) { setPanel(false); return; }
    if (e.clientX < 500) show(cur - 1); else if (e.clientX > 1420) show(cur + 1); else toggleOverlay();
  }, false);
  node.addEventListener("mousemove", function () { if (!panelOpen && ov.className.indexOf("hide") >= 0) showOverlay(); }, false);
  panel.addEventListener("wheel", function (e) { panel.scrollTop += e.deltaY > 0 ? 240 : -240; e.preventDefault(); e.stopPropagation(); }, false);
  node.addEventListener("wheel", function (e) { show(cur + (e.deltaY > 0 ? 1 : -1)); e.preventDefault(); }, false);
  function onVisibility() { if (!document.hidden) schedule(); }
  document.addEventListener("visibilitychange", onVisibility, false);

  return {
    node: node,
    enter: function () { show(index); if (autoplay) setPlaying(true); },
    leave: function () {
      alive = false;
      clearStage();
      if (hideTimer) clearTimeout(hideTimer);
      document.removeEventListener("visibilitychange", onVisibility, false);
    },
    onKey: function (code) {
      if (code === KEY.BLUE || code === 457) { setPanel(!panelOpen); return true; }
      if (panelOpen) {
        if (code === KEY.BACK || code === KEY.ESC) { setPanel(false); return true; }
        if (code === KEY.UP) { panel.scrollTop -= 240; return true; }
        if (code === KEY.DOWN) { panel.scrollTop += 240; return true; }
        if (code === KEY.OK) { setPanel(false); return true; }
      }
      if (code === KEY.LEFT || code === KEY.REW && !seek(-10)) { show(cur - 1); return true; }
      if (code === KEY.RIGHT || code === KEY.FF && !seek(10)) { show(cur + 1); return true; }
      if (code === KEY.REW || code === KEY.FF) return true;
      if (code === KEY.OK) {
        if (current && current.tagName === "VIDEO") {
          if (current.paused) { current.play(); showTag(playing ? "playing" : "", 0); }
          else { current.pause(); showTag("paused", 0); }
        }
        toggleOverlay();
        return true;
      }
      if (code === KEY.PLAY || code === KEY.RED) { setPlaying(!playing); return true; }
      if (code === KEY.PAUSE || code === KEY.STOP || code === KEY.GREEN) { setPlaying(false); return true; }
      if (code === KEY.UP || code === KEY.DOWN) { toggleOverlay(); return true; }
      if (code === KEY.YELLOW) { toggleBest(); return true; }
      return false;
    }
  };
}

// ---------------- settings ----------------
function settingsScreen() {
  var node = el("div", "screen center");
  node.appendChild(el("div", "logo", t("Settings")));
  var rows = el("div", "rows");
  function row(label, value, act) {
    var r = el("div", "row" + (act ? " act" : ""));
    r.appendChild(el("div", "k", label));
    r.appendChild(el("div", "v", value));
    rows.appendChild(r);
    return r;
  }
  function intervalText() { return tn(STATE.interval, "{n} second", "{n} seconds"); }
  var focusNodes = [], acts = [];   // one row and one action per entry, in order
  function add(label, value, act, fn) {
    var r = row(label, value, act);
    focusNodes.push(r);
    acts.push(fn || null);
    return r;
  }
  // the paired galleries: OK twice on a row removes that gallery (the server forgets the TV there)
  var armed = -1;
  function galleryRow(gi) {
    var g = API.galleries[gi];
    var r = add(g.title || g.base.replace(/^https:\/\//, ""), (g.user ? g.user + " · " : "") + t("Remove"), true, function () {
      if (armed === gi) { armed = -1; removeGallery(gi); }
      else { armed = gi; r.lastChild.textContent = t("Press OK again to remove"); }
    });
    if (gi === API.active) r.className += " active";
  }
  for (var gi = 0; gi < API.galleries.length; gi++) galleryRow(gi);
  add(t("Add gallery"), "", true, function () { STATE.pendingBase = ""; UI.push(setupScreen()); });
  var rInt = add(t("Slideshow interval"), "◀ " + intervalText() + " ▶", true, function () { changeInterval(1); });
  add(t("App version"), APP_VERSION, false, null);
  node.appendChild(rows);

  function changeInterval(d) {
    var k = INTERVALS.indexOf(STATE.interval);
    if (k < 0) k = 2;
    k = (k + d + INTERVALS.length) % INTERVALS.length;
    STATE.interval = INTERVALS[k];
    store("ps_interval", STATE.interval);
    rInt.lastChild.textContent = "◀ " + intervalText() + " ▶";
  }
  var focus = new FocusList(focusNodes, function (i) { if (acts[i]) acts[i](); });
  focus.pointer();
  return {
    node: node,
    onKey: function (code) {
      if (focusNodes[focus.index] === rInt && (code === KEY.LEFT || code === KEY.RIGHT)) { changeInterval(code === KEY.RIGHT ? 1 : -1); return true; }
      return focus.key(code);
    }
  };
}

// ---------------- Developer Mode ----------------
// The app is installed through LG's Developer Mode, which ends after 1000 hours and then removes the app.
// Launching the Developer Mode app with extend=true (what `ares-launch com.palmdts.devmode -p extend=true`
// does) renews the session in the background; the Picturestation app stays on screen. At most once a day.
function extendDevMode() {
  var KEY_EXT = "ps_devmode_extended", now = Date.now(), last = 0;
  try { last = parseInt(localStorage.getItem(KEY_EXT) || "0", 10) || 0; } catch (e) { /* no storage: try anyway */ }
  if (now - last < 24 * 3600 * 1000 || typeof PalmServiceBridge === "undefined") return;
  try {
    var bridge = new PalmServiceBridge();
    bridge.onservicecallback = function (msg) {
      var ok = false;
      try { ok = JSON.parse(msg).returnValue === true; } catch (e) { /* not JSON */ }
      if (ok) { try { localStorage.setItem(KEY_EXT, String(now)); } catch (e) { /* ignore */ } }
    };
    bridge.call("luna://com.webos.applicationManager/launch",
      JSON.stringify({ id: "com.palmdts.devmode", params: { extend: true } }));
  } catch (e) { /* not on a TV, or the call is not allowed: nothing to do */ }
}

// ---------------- start ----------------
function main() {
  extendDevMode();
  initLang();
  UI.init();
  API.load();
  loadPrefs();
  if (!API.galleries.length) UI.push(setupScreen());
  else UI.push(startScreen());   // a gallery without a session goes on to the pairing code
}
document.addEventListener("DOMContentLoaded", main, false);
