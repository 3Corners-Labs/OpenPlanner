/* openplanner.nl (ADR 0087): progressive enhancement only. Without this file the page is
   complete. It adds the interactive booking demo, the stepping of the animated tour, the
   reveal of sections on scroll, the live release list and, on the release notes page, the
   notes of what was published after the page was built (ADR 0144). It sets no cookie and uses
   no storage; its one request is the public release list from api.github.com (ADR 0110). */
(function () {
  "use strict";
  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  document.documentElement.classList.add("is-js");

  /* ---- The animated tour ------------------------------------------------- */
  var tour = document.querySelector("[data-tour]");
  if (tour) {
    tour.classList.add("is-js");
    var scenes = tour.querySelectorAll("[data-scene]");
    var picks = tour.querySelectorAll("[data-tour-go]");
    var toggle = tour.querySelector("[data-tour-toggle]");
    var icon = tour.querySelector("[data-tour-icon]");
    var label = tour.querySelector("[data-tour-label]");
    var words = tour.querySelector("[data-tour-play]");
    var scene = tour.querySelector(".tour__scene");
    var progress = document.createElement("div");
    progress.className = "tour__progress";
    progress.innerHTML = "<i></i>";
    scene.appendChild(progress);
    var current = 0, timer = null, playing = false;

    function show(n) {
      current = (n + scenes.length) % scenes.length;
      scenes.forEach(function (s, i) { s.classList.toggle("is-active", i === current); });
      picks.forEach(function (p, i) { p.setAttribute("aria-pressed", i === current ? "true" : "false"); });
      var bar = progress.firstChild;
      bar.style.animation = "none";
      void bar.offsetWidth; // restart the progress bar
      bar.style.animation = "";
    }
    function play() {
      if (reduced) { return; }
      playing = true;
      tour.classList.add("is-playing");
      clearInterval(timer);
      timer = setInterval(function () { show(current + 1); }, 6000);
      toggle.setAttribute("aria-pressed", "true");
      icon.setAttribute("href", "#i-pause");
      label.textContent = words.getAttribute("data-tour-pause");
    }
    function pause() {
      playing = false;
      tour.classList.remove("is-playing");
      clearInterval(timer);
      toggle.setAttribute("aria-pressed", "false");
      icon.setAttribute("href", "#i-play");
      label.textContent = words.getAttribute("data-tour-play");
    }
    picks.forEach(function (p) {
      p.addEventListener("click", function () { show(Number(p.getAttribute("data-tour-go"))); if (playing) { play(); } });
    });
    toggle.hidden = reduced;
    toggle.addEventListener("click", function () { playing ? pause() : play(); });
    show(0);
    if (!reduced) {
      // Start when the tour scrolls into view, so the first scene is not missed.
      var seen = false;
      var tio = new IntersectionObserver(function (entries) {
        entries.forEach(function (e) {
          if (e.isIntersecting && !seen) { seen = true; play(); }
          if (!e.isIntersecting && playing) { pause(); seen = false; }
        });
      }, { threshold: 0.4 });
      tio.observe(tour);
    }
  }

  /* ---- The live release list (ADR 0110) ----------------------------------- */
  var REPO = "https://github.com/3Corners-Labs/OpenPlanner";
  var API = "https://api.github.com/repos/3Corners-Labs/OpenPlanner/releases";
  var PAGE = REPO + "/releases/";
  var ask = function (path) {
    var ctl = new AbortController();
    var timer = setTimeout(function () { ctl.abort(); }, 8000);
    return fetch(API + path, {
      credentials: "omit", referrerPolicy: "no-referrer", signal: ctl.signal,
      headers: { Accept: "application/vnd.github+json" }
    }).then(function (r) { clearTimeout(timer); return r.ok ? r.json() : Promise.reject(); });
  };
  var pick = function (item) {
    return item && !item.draft && item.published_at && typeof item.tag_name === "string" &&
      typeof item.html_url === "string" && item.html_url.indexOf(PAGE) === 0;
  };
  var releases = document.querySelector("[data-releases]");
  if (releases && window.fetch) {
    var link = function (r) {
      var a = document.createElement("a");
      a.href = r.url;
      a.textContent = r.tag;
      return a;
    };
    var fill = function (box, r) {
      if (!box || !r) { return; }
      var tag = box.querySelector(".tag");
      var keep = tag ? [tag] : [];
      box.textContent = "";
      keep.forEach(function (n) { box.appendChild(n); });
      var v = document.createElement("p");
      v.className = "release__version";
      v.appendChild(link(r));
      var d = document.createElement("p");
      d.className = "release__date";
      var t = document.createElement("time");
      t.setAttribute("datetime", r.date);
      t.textContent = r.date;
      d.appendChild(t);
      box.appendChild(v);
      box.appendChild(d);
    };
    Promise.all([ask("?per_page=30"), ask("/latest").catch(function () { return null; })])
      .then(function (got) {
        var seen = {};
        var all = (got[0] || []).concat(got[1] ? [got[1]] : []).filter(pick).map(function (i) {
          var at = String(i.published_at);
          return { tag: i.tag_name, at: at, date: at.slice(0, 10), url: i.html_url, pre: !!i.prerelease };
        }).filter(function (r) { return seen[r.tag] ? false : (seen[r.tag] = true); });
        // By the moment of publication: several candidates a day, and rc.99 is not after rc.104.
        all.sort(function (a, b) { return b.at < a.at ? -1 : (b.at > a.at ? 1 : 0); });
        if (!all.length) { return; }
        fill(releases.querySelector('[data-release="latest"]'), all.filter(function (r) { return !r.pre; })[0]);
        fill(releases.querySelector('[data-release="candidate"]'), all.filter(function (r) { return r.pre; })[0]);
        var list = releases.querySelector("[data-release-list]");
        if (list) {
          var label = list.getAttribute("data-prerelease");
          list.textContent = "";
          all.slice(0, 5).forEach(function (r) {
            var li = document.createElement("li");
            var t = document.createElement("time");
            t.setAttribute("datetime", r.date);
            t.textContent = r.date;
            li.appendChild(link(r));
            li.appendChild(document.createTextNode(" "));
            li.appendChild(t);
            if (r.pre) {
              var pre = document.createElement("span");
              pre.className = "tag";
              pre.textContent = label;
              li.appendChild(document.createTextNode(" "));
              li.appendChild(pre);
            }
            list.appendChild(li);
          });
        }
      })
      .catch(function () { /* the list built into the page stays */ });
  }

  /* ---- Release notes published after the page was built (ADR 0144) -------- */
  /* A release's text on GitHub opens with its notes as JSON in a comment
     (app/domain/release_notes.py, `announcement`). A version the page does not show yet
     is added from it, in its place by version, with text nodes only. */
  var notes = document.querySelector("[data-notes]");
  if (notes && window.fetch) {
    var labels = JSON.parse(notes.getAttribute("data-labels"));
    var toc = document.querySelector("[data-notes-toc]");
    var lang = document.documentElement.lang === "nl" ? "nl" : "en";
    var BLOCK = /<!-- openplanner-release-notes\/1 (\{.*\}) -->/;
    var VERSION = /^v(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:-rc\.(\d{1,4}))?$/;
    var DAY = /^\d{4}-\d{2}-\d{2}$/;
    var added = [];
    // The other language's page opens at the version the reader is at.
    var other = document.querySelector("a.lang");
    if (other) {
      other.addEventListener("click", function () {
        if (VERSION.test(window.location.hash.slice(1))) {
          other.href = other.getAttribute("href").split("#")[0] + window.location.hash;
        }
      });
    }
    // Sort key of a version: a release sorts above every candidate of its number.
    var rank = function (tag) {
      var m = VERSION.exec(tag);
      return m ? [+m[1], +m[2], +m[3], m[4] ? 0 : 1, m[4] ? +m[4] : 0] : null;
    };
    var above = function (a, b) {
      for (var i = 0; i < a.length; i++) { if (a[i] !== b[i]) { return a[i] > b[i]; } }
      return false;
    };
    var read = function (body) {
      var m = BLOCK.exec(typeof body === "string" ? body : "");
      if (!m) { return []; }
      try {
        return (JSON.parse(m[1]).notes || []).filter(function (n) {
          return n && Object.prototype.hasOwnProperty.call(labels.kinds, n.kind) &&
            typeof n.nl === "string" && typeof n.en === "string";
        });
      } catch (e) { return []; }
    };
    var el = function (name, text, cls) {
      var node = document.createElement(name);
      if (text) { node.textContent = text; }
      if (cls) { node.className = cls; }
      return node;
    };
    var anchor = function (href, text) {
      var a = el("a", text);
      a.href = href;
      return a;
    };
    var entry = function (r) {
      var id = r.tag;
      var label = r.tag.slice(1);
      var box = el("article", "", "entry");
      box.id = id;
      box.setAttribute("data-version", label);
      box.setAttribute("aria-labelledby", id + "-title");
      var h = el("h2");
      h.id = id + "-title";
      h.appendChild(anchor("#" + id, label));
      if (r.pre) { h.appendChild(document.createTextNode(" ")); h.appendChild(el("span", labels.candidate, "tag")); }
      var meta = el("p", "", "entry__meta");
      if (r.date) {
        var t = el("time", r.date);
        t.setAttribute("datetime", r.date);
        meta.appendChild(t);
        meta.appendChild(document.createTextNode(" \u00b7 "));
      }
      meta.appendChild(anchor(r.url, labels.github));
      box.appendChild(h);
      box.appendChild(meta);
      Object.keys(labels.kinds).forEach(function (kind) {
        var mine = r.notes.filter(function (n) { return n.kind === kind; });
        if (!mine.length) { return; }
        box.appendChild(el("h3", labels.kinds[kind], "entry__kind entry__kind--" + kind));
        var ul = el("ul");
        mine.forEach(function (n) {
          var li = el("li", n[lang]);
          if (typeof n.pr === "number" && n.pr > 0 && n.pr % 1 === 0) {
            var pr = anchor(REPO + "/pull/" + n.pr, "#" + n.pr);
            pr.className = "entry__pr";
            pr.setAttribute("aria-label", labels.pull + " " + n.pr);
            li.appendChild(document.createTextNode(" "));
            li.appendChild(pr);
          }
          ul.appendChild(li);
        });
        box.appendChild(ul);
      });
      return box;
    };
    // Before the first version on the page that is lower; after everything otherwise.
    var place = function (list, node, key, keyOf) {
      var later = null;
      Array.prototype.some.call(list.children, function (child) {
        var other = keyOf(child);
        if (other && above(key, other)) { later = child; return true; }
        return false;
      });
      list.insertBefore(node, later);
    };
    // A candidate of a version that is released has no heading of its own: its notes are
    // with the release. A link to it (the portal's, from before the release) goes there.
    var released = function (tag) {
      var m = VERSION.exec(tag);
      return m && m[4] ? "v" + m[1] + "." + m[2] + "." + m[3] : "";
    };
    var landed = false;
    var land = function () {
      var wanted = window.location.hash.slice(1);
      if (landed || !VERSION.test(wanted)) { return; }
      var target = document.getElementById(wanted) ||
        (released(wanted) ? document.getElementById(released(wanted)) : null);
      if (target && (added.indexOf(target.id) !== -1 || target.id !== wanted)) {
        landed = true;
        target.scrollIntoView();
      }
    };
    // The candidates the build still listed of a version that is released by now.
    var retire = function (tag) {
      Array.prototype.slice.call(notes.querySelectorAll("article[data-version]")).forEach(function (box) {
        if (released("v" + box.getAttribute("data-version")) !== tag) { return; }
        var item = toc && toc.querySelector('a[href="#' + box.id + '"]');
        if (item) { toc.removeChild(item.parentNode); }
        notes.removeChild(box);
      });
    };
    land();
    // The newest version the build listed: what it showed as waiting is in the first
    // candidate or release after it, and in no older one.
    var built = notes.querySelector("article[data-version]");
    var newest = built ? rank("v" + built.getAttribute("data-version")) : null;
    ask("?per_page=100").then(function (got) {
      var picked = (got || []).filter(pick);
      var out = {};
      picked.forEach(function (i) { if (!i.prerelease) { out[i.tag_name] = true; } });
      picked.forEach(function (i) {
        var key = rank(i.tag_name);
        var found = read(i.body);
        if (!key || !found.length || document.getElementById(i.tag_name)) { return; }
        var base = i.prerelease ? released(i.tag_name) : "";
        if (base && (out[base] || document.getElementById(base))) { return; }
        // The address is built here, not taken from the answer: the tag passed VERSION.
        var day = String(i.published_at).slice(0, 10);
        var r = {
          tag: i.tag_name,
          date: DAY.test(day) ? day : "",
          url: REPO + "/releases/tag/" + i.tag_name,
          pre: !!i.prerelease,
          notes: found
        };
        // What the build still listed as waiting is in a version by now: every merge gets
        // the next candidate, so a version newer than the build's newest carries it.
        if (!newest || above(key, newest)) {
          [".notice", "#unreleased"].forEach(function (stale) {
            var node = notes.querySelector(stale);
            if (node) { notes.removeChild(node); }
          });
          var waiting = toc && toc.querySelector('a[href="#unreleased"]');
          if (waiting) { toc.removeChild(waiting.parentNode); }
        }
        added.push(r.tag);
        if (!r.pre) { retire(r.tag); }
        place(notes, entry(r), key, function (child) {
          return child.getAttribute("data-version") ? rank("v" + child.getAttribute("data-version")) : null;
        });
        if (toc) {
          var li = el("li");
          li.appendChild(anchor("#" + r.tag, r.tag.slice(1)));
          place(toc, li, key, function (child) {
            var a = child.querySelector("a");
            return a ? rank(a.getAttribute("href").slice(1)) : null;
          });
        }
      });
      // A link from the portal names a version: go to it when it was added just now.
      land();
    }).catch(function () { /* the notes built into the page stay */ });
  }

  /* ---- The interactive booking demo ------------------------------------- */
  var demo = document.querySelector("[data-demo]");
  if (!demo) { return; }
  var t = JSON.parse(demo.getAttribute("data-i18n"));
  var frame = demo.querySelector("[data-demo-frame]");
  var panel = demo.querySelector("[data-demo-panel]");
  var steps = demo.querySelectorAll("[data-step]");
  var live = demo.querySelector("[data-demo-live]");
  frame.hidden = false;

  var state = { day: null, time: null };
  var days = nextDays(7);
  var times = ["09:00", "09:30", "10:00", "10:30", "11:00", "13:30", "14:00", "14:30", "15:00"];

  function nextDays(n) {
    var out = [], d = new Date();
    d.setHours(0, 0, 0, 0);
    for (var i = 0; i < n; i++) {
      var day = new Date(d.getTime() + i * 86400000);
      var dow = (day.getDay() + 6) % 7; // Monday = 0
      var free = dow > 4 ? 0 : ((day.getDate() * 7 + i * 3) % 8) + 1;
      out.push({ date: day, dow: dow, free: free, closed: dow > 4, today: i === 0 });
    }
    return out;
  }
  function fmt(s, vars) { return s.replace(/\{(\w+)\}/g, function (_, k) { return vars[k]; }); }
  function dayLabel(d) { return t.weekdays[d.dow] + " " + d.date.getDate() + " " + t.months[d.date.getMonth()]; }
  function setStep(name) {
    var passed = true;
    steps.forEach(function (li) {
      var is = li.getAttribute("data-step") === name;
      if (is) { li.setAttribute("aria-current", "step"); passed = false; } else { li.removeAttribute("aria-current"); }
      li.classList.toggle("is-done", passed && !is);
    });
  }
  function el(tag, attrs, children) {
    var e = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") { e.textContent = attrs[k]; } else if (k === "html") { e.innerHTML = attrs[k]; } else { e.setAttribute(k, attrs[k]); }
    });
    (children || []).forEach(function (c) { e.appendChild(c); });
    return e;
  }
  function render(name, focus) {
    setStep(name);
    panel.innerHTML = "";
    var h = el("h3", { text: t["step_" + name], tabindex: "-1" });
    panel.appendChild(h);
    if (name === "day") {
      var list = el("ul", { class: "demo__days" });
      days.forEach(function (d) {
        var status = d.closed ? t.closed : (d.free ? fmt(t.free, { n: d.free }) : t.full);
        var b = el("button", { type: "button", class: "demo__day" + (d.today ? " is-today" : "") }, [
          el("small", { text: t.weekdays[d.dow] }),
          document.createTextNode(" "),
          el("b", { text: String(d.date.getDate()) }),
          document.createTextNode(" "),
          el("small", { text: status })
        ]);
        // The visible words come first and unchanged, the month and "today" after them: the name
        // of a control must contain its visible text (WCAG 2.5.3, Label in Name).
        b.setAttribute("aria-label", t.weekdays[d.dow] + " " + d.date.getDate() + " " + status + ", " + t.months[d.date.getMonth()] + (d.today ? ", " + t.today : ""));
        if (!d.free) { b.disabled = true; }
        b.addEventListener("click", function () { state.day = d; live.textContent = fmt(t.announce_day, { day: dayLabel(d) }); render("time"); });
        list.appendChild(el("li", {}, [b]));
      });
      panel.appendChild(list);
    } else if (name === "time") {
      panel.appendChild(el("p", { class: "demo__summary", text: dayLabel(state.day) }));
      var slots = el("ul", { class: "demo__slots" });
      times.slice(0, Math.max(3, state.day.free)).forEach(function (tm) {
        var b = el("button", { type: "button", class: "demo__slot", text: tm });
        b.addEventListener("click", function () { state.time = tm; live.textContent = fmt(t.announce_time, { time: tm }); render("form"); });
        slots.appendChild(el("li", {}, [b]));
      });
      panel.appendChild(slots);
      panel.appendChild(nav("day"));
    } else if (name === "form") {
      panel.appendChild(el("p", { class: "demo__summary", text: dayLabel(state.day) + " · " + state.time }));
      var form = el("form", { novalidate: "" });
      form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        if (!form.checkValidity()) { form.reportValidity(); return; }
        live.textContent = fmt(t.announce_done, { day: dayLabel(state.day), time: state.time });
        render("done");
      });
      [["first_name", "text", "given-name"], ["last_name", "text", "family-name"], ["email", "email", "email"]].forEach(function (f, i) {
        var id = "demo-" + f[0];
        form.appendChild(el("label", { class: "demo__field", for: id }, [
          el("span", { text: t[f[0]] }),
          el("input", { id: id, type: f[1], autocomplete: f[2], required: "", name: f[0] })
        ]));
      });
      // The honeypot of the real form (CLAUDE.md, security baseline), shown here as it is there: invisible.
      form.appendChild(el("input", { type: "text", name: "website", tabindex: "-1", autocomplete: "off", "aria-hidden": "true", class: "demo__hp" }));
      var navRow = nav("time");
      navRow.appendChild(el("button", { type: "submit", class: "btn btn--primary", text: t.submit }));
      form.appendChild(navRow);
      panel.appendChild(form);
    } else {
      var done = el("div", { class: "demo__done" }, [
        el("p", { class: "demo__summary", text: dayLabel(state.day) + " · " + state.time }),
        el("p", { text: t.done_text }),
        el("ul", {}, [t.done_meeting, t.done_task, t.done_purge].map(function (s) {
          return el("li", { html: '<svg class="icon" aria-hidden="true"><use href="#i-check"/></svg>' }, [el("span", { text: s })]);
        }))
      ]);
      h.textContent = t.done_title;
      panel.appendChild(done);
      var again = el("button", { type: "button", class: "btn", text: t.restart });
      again.addEventListener("click", function () { state = { day: null, time: null }; render("day"); });
      panel.appendChild(again);
    }
    if (focus !== false) { h.focus({ preventScroll: true }); }
  }
  function nav(backTo) {
    var row = el("div", { class: "demo__nav" });
    var back = el("button", { type: "button", class: "btn btn--ghost", text: t.back });
    back.addEventListener("click", function () { render(backTo); });
    row.appendChild(back);
    return row;
  }
  render("day", false);
})();
