/*
 * The echo test of the test call (ADR 0136 point 3).
 *
 * Owns: one block of the device check, shown only on the test call's page. The participant presses a
 * button, the microphone of the check is recorded for the seconds the markup names, the recording is
 * played back to the speaker chosen in the check, and the participant says whether they heard
 * themself. "Not well" shows what to look at. It is record-then-play-back on purpose: a live loop
 * through the speakers makes feedback.
 *
 * Never: it makes no request of any kind, loads no file, stores nothing and writes no text of its own
 * (every word is the server's markup, read by key out of `app.texts` or shown and hidden as blocks).
 * The recording is held in memory only: it is played through the page's audio context, so no address
 * is made for it, and it is dropped when the test is run again or the page goes. It changes what the
 * page shows only through the elements of its block, and it needs call-sound.js and call-devices.js
 * (loaded before it) for the audio context, the chosen speaker and the live microphone tracks.
 */
(function () {
  "use strict";

  var app = (window.openplannerCall = window.openplannerCall || {});

  var block;
  var seconds = 5;
  var steps = {}; // the blocks of the test: idle, recording, playing, question, heard, trouble, unsupported, nomic
  var startButton;
  var output; // the audio element that plays the recording to the chosen speaker
  var session = 0; // moves when a test starts or the check ends; an older answer is dropped
  var timer = 0;
  var recorder = null;
  var destination = null; // the stream the recording is played into; made in the click (see prepare)
  var supported = false;

  // One step shows at a time. Focus that was inside the block (the button just pressed goes away
  // with its step) moves to the new step, so a keyboard or screen reader participant is never left on nothing.
  function show(name) {
    var held = block.contains(document.activeElement);
    Object.keys(steps).forEach(function (key) {
      steps[key].hidden = key !== name;
    });
    if (held) steps[name].focus();
  }

  function stopRecorder() {
    window.clearTimeout(timer);
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
      } catch (ignored) {
        // already stopped
      }
    }
    recorder = null;
  }

  function reset() {
    session += 1;
    stopRecorder();
    if (output) {
      output.pause();
      output.srcObject = null;
    }
    destination = null;
    show("idle");
  }

  // The speaker chosen in the check, if the browser allows choosing one. Answers whether it is in use:
  // a speaker that was unplugged or refused would play the recording elsewhere than the participant chose.
  function useSpeaker() {
    var id = app.choice.speaker;
    if (id && output.setSinkId) {
      return output.setSinkId(id).then(
        function () {
          return true;
        },
        function () {
          return false;
        }
      );
    }
    return Promise.resolve(true);
  }

  // In the participant's click: the audio element starts on a silent stream. A browser that wants a
  // gesture for sound lets it keep playing when the recording is fed into that stream seconds on.
  function prepare() {
    destination = app.sound.context().createMediaStreamDestination();
    output.srcObject = destination.stream;
    output.play().catch(function () {});
  }

  // The recording, decoded and played through the page's audio context to the audio element, as the
  // test sound is.
  function play(bytes, mine) {
    var ctx = app.sound.context();
    return ctx.decodeAudioData(bytes).then(function (buffer) {
      if (mine !== session || !destination) return;
      var source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(destination);
      var finished = false;
      function finish() {
        if (finished || mine !== session) return;
        finished = true;
        show("question");
        app.say("say_echo_question");
        steps.question.querySelector("button").focus();
      }
      source.onended = finish;
      // A browser whose audio graph does not run (no sound device) never reports the end of the
      // recording; the question then follows after the recording's length, so the page never waits for ever.
      window.setTimeout(finish, (buffer.duration + 2) * 1000);
      show("playing");
      app.say("say_echo_playing");
      return useSpeaker().then(function (chosen) {
        if (mine !== session) return;
        if (!chosen) {
          finished = true;
          show("trouble");
          app.say("say_echo_trouble");
          return;
        }
        source.start();
        return output.play().catch(function () {
          // The browser refused to play the recording: the question would ask about a sound that never came.
          if (mine !== session) return;
          finished = true;
          source.onended = null;
          try {
            source.stop();
          } catch (ignored) {
            // not started
          }
          show("trouble");
          app.say("say_echo_trouble");
        });
      });
    });
  }

  function failed(mine) {
    if (mine !== session) return;
    show("unsupported");
    app.say("say_echo_unsupported");
  }

  function begin() {
    reset();
    if (!supported) {
      show("unsupported");
      app.say("say_echo_unsupported");
      return;
    }
    if (!app.devices.microphone().length) {
      show("nomic");
      app.say("say_echo_nomic");
      return;
    }
    var mine = session;
    var chunks = [];
    try {
      prepare();
    } catch (ignored) {
      failed(mine);
      return;
    }
    try {
      recorder = new window.MediaRecorder(new MediaStream(app.devices.microphone()));
    } catch (ignored) {
      failed(mine);
      return;
    }
    recorder.ondataavailable = function (event) {
      if (event.data && event.data.size) chunks.push(event.data);
    };
    recorder.onstop = function () {
      if (mine !== session) return;
      if (!chunks.length) {
        // Nothing was recorded: the microphone gave no sound at all, which is not a browser that cannot record.
        show("trouble");
        app.say("say_echo_trouble");
        return;
      }
      var blob = new Blob(chunks, { type: chunks[0].type });
      blob
        .arrayBuffer()
        .then(function (bytes) {
          return play(bytes, mine);
        })
        .catch(function () {
          failed(mine);
        });
    };
    show("recording");
    app.say("say_echo_recording");
    recorder.start();
    timer = window.setTimeout(stopRecorder, seconds * 1000);
  }

  function answer(heard) {
    show(heard ? "heard" : "trouble");
    app.say(heard ? "say_echo_heard" : "say_echo_trouble");
    steps[heard ? "heard" : "trouble"].focus();
  }

  // The page's state moved: the block belongs to the check, and a test that was running when the
  // check ended is stopped. A microphone that went away while the test was waiting for its answer
  // leaves the answer standing; pressing the button again says what is missing.
  function sync(state) {
    var inCheck = state.screen === "check";
    block.hidden = !inCheck;
    if (!inCheck) reset();
  }

  function init() {
    block = app.$("[data-call-echo]");
    if (!block) return;
    seconds = parseInt(block.dataset.callEchoSeconds, 10) || seconds;
    ["idle", "recording", "playing", "question", "heard", "trouble", "unsupported", "nomic"].forEach(
      function (name) {
        steps[name] = block.querySelector('[data-call-echo-step="' + name + '"]');
      }
    );
    startButton = block.querySelector("[data-call-echo-start]");
    output = block.querySelector("[data-call-echo-audio]");
    supported = Boolean(window.MediaRecorder && app.AudioContextClass);
    startButton.addEventListener("click", begin);
    block.querySelectorAll("[data-call-echo-again]").forEach(function (button) {
      button.addEventListener("click", begin);
    });
    block.querySelector("[data-call-echo-yes]").addEventListener("click", function () {
      answer(true);
    });
    block.querySelector("[data-call-echo-no]").addEventListener("click", function () {
      answer(false);
    });
    // A browser that cannot record says so at once; the rest of the check still works.
    show(supported ? "idle" : "unsupported");
  }

  app.echo = { init: init, sync: sync, reset: reset };
})();
