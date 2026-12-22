/*
 * The waiting room's clock on the participant's call page (ADR 0123 step 5e).
 *
 * Owns: while the page is in the lobby of an appointment (the markup carries its start), working out
 * the appointment's phase, to the minute: "soon" (it begins in n minutes), "started" (its start
 * has passed) or "late" (`data-call-lobby-late-minutes` minutes have passed since the start, an organisation
 * setting). The minutes are counted against the server's clock, not the device's: the markup
 * carries the server's time at rendering (`data-call-lobby-now`), and the difference with the
 * device's clock at loading is kept. It looks again every `TICK_MS` with one timer, and puts a change
 * into the state through `app.go` (`state.lobby`, `state.lobbyMinutes`); the moments the appointment
 * begins and runs late are each said once through the polite region (late also when the lobby opens
 * already late), a minute that passes is not.
 * It also draws its two parts: the line about when the appointment begins and the late notice with
 * the organisation's contact details.
 *
 * Never: it makes no request, moves no focus and stores nothing; it says nothing on entering the
 * lobby (the sentence of waiting is said then) and nothing for a direct call or the test call, which
 * have no start in the markup. Text is only ever set with textContent, out of the server's sentences.
 */
(function () {
  "use strict";

  var app = (window.openplannerCall = window.openplannerCall || {});

  var TICK_MS = 15000; // a quarter of a minute: the line is never more than that behind
  var MINUTE_MS = 60000;
  var SOON_MAX = 60; // further off than an hour, the time of the appointment in the details says enough

  var start = NaN; // the appointment's start, in the device's milliseconds
  var lateMs = 0;
  var skew = 0; // the server's clock less the device's
  var timer = 0;

  // The appointment's phase now and, before the start, the minutes left.
  function phaseNow() {
    var now = Date.now() + skew;
    if (now < start) return { lobby: "soon", lobbyMinutes: Math.ceil((start - now) / MINUTE_MS) };
    return { lobby: now - start >= lateMs ? "late" : "started", lobbyMinutes: 0 };
  }

  function look() {
    var state = app.state;
    if (state.screen !== "lobby") return;
    var next = phaseNow();
    if (next.lobby === state.lobby && next.lobbyMinutes === state.lobbyMinutes) return;
    var patch = { lobby: next.lobby, lobbyMinutes: next.lobbyMinutes };
    // Entering the lobby says nothing more, unless it is already late: the notice with the contact
    // details is then shown at once and said once. Each next change of phase is said once.
    if (next.lobby === "late" && state.lobby !== "late") {
      patch.say = "say_lobby_late";
    } else if (state.lobby && next.lobby !== state.lobby && next.lobby === "started") {
      patch.say = "say_lobby_started";
    }
    app.go("lobby", patch);
  }

  function stop() {
    window.clearInterval(timer);
    timer = 0;
  }

  function init() {
    var root = app.root;
    var startValue = Date.parse(root.dataset.callLobbyStart || "");
    var serverNow = Date.parse(root.dataset.callLobbyNow || "");
    if (isNaN(startValue) || isNaN(serverNow)) return;
    skew = serverNow - Date.now();
    start = startValue;
    lateMs = Number(root.dataset.callLobbyLateMinutes || "0") * MINUTE_MS;
  }

  function line(state) {
    if (state.lobby === "soon") {
      if (state.lobbyMinutes > SOON_MAX) return "";
      if (state.lobbyMinutes === 1) return app.texts.lobby_soon_one;
      return app.texts.lobby_soon.replace("{n}", String(state.lobbyMinutes));
    }
    return state.lobby ? app.texts.lobby_started : "";
  }

  // Called by `render`: the timer runs in the lobby only, and the two parts follow the state.
  function sync(state) {
    if (isNaN(start)) return;
    var here = state.screen === "lobby";
    if (here && !timer) {
      timer = window.setInterval(look, TICK_MS);
      if (!state.lobby) window.setTimeout(look, 0); // the first look, after this render
    } else if (!here && timer) {
      stop();
    }
    var clock = app.$("[data-call-lobby-clock]");
    var text = here ? line(state) : "";
    if (clock.textContent !== text) clock.textContent = text;
    clock.hidden = !text;
    app.$("[data-call-lobby-late]").hidden = !(here && state.lobby === "late");
  }

  app.lobby = { init: init, sync: sync };
})();
