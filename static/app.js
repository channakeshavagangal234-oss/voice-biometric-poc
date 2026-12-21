(() => {
  "use strict";

  const TARGET_SAMPLE_RATE = 16000;
  const MAX_RECORDING_SECONDS = 8;
  const MIN_RECORDING_SECONDS = 1.2;
  const MAX_FILE_BYTES = 15 * 1024 * 1024;

  const ICONS = {
    verified: '<svg viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></svg>',
    failed: '<svg viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    retry: '<svg viewBox="0 0 24 24"><path d="M4 4v6h6"/><path d="M20 20v-6h-6"/><path d="M5.5 15a8 8 0 0 0 13.2 2.8L20 14"/><path d="M18.5 9A8 8 0 0 0 5.3 6.2L4 10"/></svg>',
  };

  const state = {
    status: null,
    busy: false,
    isRecording: false,
    purpose: null,
    audioSession: null,
    lastGreeting: "",
  };

  const els = {};

  class RequestError extends Error {
    constructor(message, status) {
      super(message);
      this.name = "RequestError";
      this.status = status || 0;
    }
  }

  function cacheElements() {
    els.profileName = document.getElementById("profile-name");
    els.enrollBadge = document.getElementById("enroll-badge");
    els.enrollBadgeText = document.getElementById("enroll-badge-text");
    els.enrollDots = document.getElementById("enroll-dots");
    els.enrollProgressText = document.getElementById("enroll-progress-text");
    els.enrollConsent = document.getElementById("enroll-consent");
    els.enrollLive = document.getElementById("enroll-live");
    els.enrollRecorder = document.getElementById("enroll-recorder");
    els.enrollTimer = document.getElementById("enroll-timer");
    els.enrollRecord = document.getElementById("enroll-record");
    els.enrollRecordLabel = document.getElementById("enroll-record-label");
    els.enrollFile = document.getElementById("enroll-file");
    els.enrollFileWrap = document.getElementById("enroll-file-wrap");
    els.enrollNotice = document.getElementById("enroll-notice");
    els.enrollSuccess = document.getElementById("enroll-success");
    els.removeEnroll = document.getElementById("remove-enroll");

    els.verifyLocked = document.getElementById("verify-locked");
    els.verifyBody = document.getElementById("verify-body");
    els.verifyLive = document.getElementById("verify-live");
    els.verifyRecorder = document.getElementById("verify-recorder");
    els.verifyTimer = document.getElementById("verify-timer");
    els.verifyRecord = document.getElementById("verify-record");
    els.verifyRecordLabel = document.getElementById("verify-record-label");
    els.verifyFile = document.getElementById("verify-file");
    els.verifyFileWrap = document.getElementById("verify-file-wrap");
    els.verifyNotice = document.getElementById("verify-notice");
    els.verifyResult = document.getElementById("verify-result");
    els.resultIcon = document.getElementById("result-icon");
    els.resultKicker = document.getElementById("result-kicker");
    els.resultTitle = document.getElementById("result-title");
    els.resultText = document.getElementById("result-text");
    els.resultActions = document.getElementById("result-actions");
    els.replayGreeting = document.getElementById("replay-greeting");
  }

  function bindEvents() {
    els.enrollConsent.addEventListener("change", render);
    els.enrollLive.addEventListener("change", render);
    els.verifyLive.addEventListener("change", render);

    els.enrollRecord.addEventListener("click", () => toggleRecording("enroll"));
    els.verifyRecord.addEventListener("click", () => toggleRecording("verify"));

    els.enrollFile.addEventListener("change", (event) => handleFile(event, "enroll"));
    els.verifyFile.addEventListener("change", (event) => handleFile(event, "verify"));

    els.removeEnroll.addEventListener("click", removeEnrollment);
    els.replayGreeting.addEventListener("click", () => speakGreeting(state.lastGreeting));

    window.addEventListener("pagehide", () => {
      const session = state.audioSession;
      if (session) {
        state.audioSession = null;
        state.isRecording = false;
        closeAudioSession(session);
      }
    });
  }

  function prefersReducedMotion() {
    return Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function render() {
    const s = state.status;
    const recording = state.isRecording;
    const busy = state.busy;
    const enrollRecording = recording && state.purpose === "enroll";
    const verifyRecording = recording && state.purpose === "verify";

    els.enrollRecorder.hidden = !enrollRecording;
    els.verifyRecorder.hidden = !verifyRecording;

    if (!s) {
      els.enrollRecord.disabled = true;
      els.verifyRecord.disabled = true;
      els.enrollConsent.disabled = true;
      els.enrollLive.disabled = true;
      els.verifyLive.disabled = true;
      els.enrollFile.disabled = true;
      els.verifyFile.disabled = true;
      els.enrollFileWrap.classList.add("is-disabled");
      els.verifyFileWrap.classList.add("is-disabled");
      els.removeEnroll.disabled = true;
      els.enrollBadge.classList.remove("is-active");
      els.enrollBadgeText.textContent = "Server offline";
      return;
    }

    const enrolled = Boolean(s.enrolled);
    const required = Number(s.samples_required) || 3;
    const pending = enrolled ? required : Math.max(0, Number(s.pending_samples) || 0);

    els.profileName.textContent = s.user && s.user.name ? s.user.name : "User";
    els.enrollBadge.classList.toggle("is-active", enrolled);
    els.enrollBadgeText.textContent = enrolled
      ? "Voice enrolled"
      : pending > 0
        ? `Enrollment ${pending}/${required}`
        : "Not enrolled";

    Array.from(els.enrollDots.children).forEach((dot, index) => {
      dot.classList.toggle("is-done", index < pending);
      dot.classList.toggle("is-current", !enrolled && index === pending && pending < required);
    });
    els.enrollProgressText.textContent = enrolled
      ? `Enrollment complete · ${required} of ${required} samples`
      : `${pending} of ${required} samples accepted`;

    const enrollLocked = enrolled || busy || recording;
    els.enrollConsent.disabled = enrollLocked;
    els.enrollLive.disabled = enrollLocked;
    const canEnroll = !enrolled && els.enrollConsent.checked && els.enrollLive.checked && !busy && !recording;
    els.enrollRecord.disabled = !(enrollRecording || canEnroll);
    const enrollBusy = busy && state.purpose === "enroll" && !enrollRecording;
    els.enrollRecord.classList.toggle("is-recording", enrollRecording);
    els.enrollRecord.classList.toggle("is-busy", enrollBusy);
    if (enrollRecording) {
      els.enrollRecordLabel.textContent = "Stop and check";
    } else if (enrollBusy) {
      els.enrollRecordLabel.textContent = "Checking sample…";
    } else if (enrolled) {
      els.enrollRecordLabel.textContent = "Enrollment complete";
    } else {
      els.enrollRecordLabel.textContent = `Record sample ${Math.min(pending + 1, required)} of ${required}`;
    }
    els.enrollFile.disabled = !canEnroll;
    els.enrollFileWrap.classList.toggle("is-disabled", !canEnroll);
    els.removeEnroll.disabled = busy || recording;
    els.enrollSuccess.hidden = !enrolled;

    els.verifyLocked.hidden = enrolled;
    els.verifyBody.hidden = !enrolled;
    els.verifyLive.disabled = !enrolled || busy || recording;
    const canVerify = enrolled && els.verifyLive.checked && !busy && !recording;
    els.verifyRecord.disabled = !(verifyRecording || canVerify);
    const verifyBusy = busy && state.purpose === "verify" && !verifyRecording;
    els.verifyRecord.classList.toggle("is-recording", verifyRecording);
    els.verifyRecord.classList.toggle("is-busy", verifyBusy);
    if (verifyRecording) {
      els.verifyRecordLabel.textContent = "Stop and check";
    } else if (verifyBusy) {
      els.verifyRecordLabel.textContent = "Checking voice…";
    } else {
      els.verifyRecordLabel.textContent = "Record and verify";
    }
    els.verifyFile.disabled = !canVerify;
    els.verifyFileWrap.classList.toggle("is-disabled", !canVerify);

    if (!enrolled) {
      hideResult();
    }
  }

  async function refreshStatus() {
    const response = await fetch("/api/status", { cache: "no-store" });
    if (!response.ok) {
      throw new Error("Status request failed.");
    }
    state.status = await response.json();
    render();
  }

  function showNotice(which, message, tone) {
    const element = which === "enroll" ? els.enrollNotice : els.verifyNotice;
    element.textContent = message;
    element.dataset.tone = tone || "info";
    element.hidden = false;
  }

  function hideNotice(which) {
    const element = which === "enroll" ? els.enrollNotice : els.verifyNotice;
    element.hidden = true;
    element.textContent = "";
    delete element.dataset.tone;
  }

  function hideResult() {
    if (!els.verifyResult) {
      return;
    }
    els.verifyResult.hidden = true;
    els.verifyResult.className = "result";
    els.resultIcon.replaceChildren();
    els.resultKicker.textContent = "";
    els.resultTitle.textContent = "";
    els.resultText.textContent = "";
    els.resultActions.hidden = true;
    state.lastGreeting = "";
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }

  function setResult(kind, kicker, title, text) {
    els.verifyResult.className = `result ${kind}`;
    els.resultIcon.innerHTML = ICONS[kind] || ICONS.failed;
    els.resultKicker.textContent = kicker;
    els.resultTitle.textContent = title;
    els.resultText.textContent = text;
    els.resultActions.hidden = kind !== "verified";
    els.verifyResult.hidden = false;
    els.verifyResult.scrollIntoView({
      block: "nearest",
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
  }

  function speakGreeting(text) {
    if (!text || !("speechSynthesis" in window)) {
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "en-US";
      utterance.rate = 0.95;
      utterance.pitch = 1;
      window.speechSynthesis.speak(utterance);
    } catch (error) {
      // The greeting is already visible as text. Audio playback is optional.
    }
  }

  function micErrorMessage(error) {
    switch (error && error.name) {
      case "NotAllowedError":
      case "PermissionDeniedError":
      case "SecurityError":
        return "Microphone access is blocked. Allow it in your browser, or use an audio file instead.";
      case "NotFoundError":
      case "DevicesNotFoundError":
        return "No microphone was found. Use an audio file instead.";
      case "NotReadableError":
      case "TrackStartError":
        return "The microphone is busy in another app. Close that app, or use an audio file instead.";
      default:
        return "The microphone could not start. Use an audio file instead.";
    }
  }

  function toggleRecording(purpose) {
    if (state.isRecording) {
      stopRecording().catch(() => {
        showNotice(purpose, "The recording could not be stopped cleanly. Try again.", "error");
      });
      return;
    }
    if (state.busy) {
      return;
    }
    if (purpose === "enroll") {
      if (!els.enrollConsent.checked || !els.enrollLive.checked) {
        showNotice("enroll", "Tick both confirmations before recording.", "error");
        return;
      }
    } else {
      if (!state.status || !state.status.enrolled) {
        return;
      }
      if (!els.verifyLive.checked) {
        showNotice("verify", "Tick the live-voice confirmation before recording.", "error");
        return;
      }
    }
    startRecording(purpose).catch(() => {
      state.busy = false;
      state.isRecording = false;
      state.purpose = null;
      state.audioSession = null;
      render();
      showNotice(purpose, "The microphone could not start. Use an audio file instead.", "error");
    });
  }

  async function startRecording(purpose) {
    hideNotice(purpose);
    if (purpose === "verify") {
      hideResult();
    }

    state.busy = true;
    state.purpose = purpose;
    render();

    let stream = null;
    let context = null;
    try {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        const unsupported = new Error("Microphone capture is not available.");
        unsupported.name = "NotFoundError";
        throw unsupported;
      }
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: false,
          noiseSuppression: false,
          autoGainControl: false,
        },
        video: false,
      });
    } catch (error) {
      state.busy = false;
      state.purpose = null;
      render();
      showNotice(purpose, micErrorMessage(error), "error");
      return;
    }

    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx || !stream) {
        throw new Error("Audio capture is not available.");
      }
      context = new AudioCtx();
      if (context.state === "suspended") {
        await context.resume();
      }
      if (!context.audioWorklet) {
        throw new Error("Audio worklet is not available.");
      }
      await context.audioWorklet.addModule("/static/recorder-worklet.js");

      const source = context.createMediaStreamSource(stream);
      const worklet = new AudioWorkletNode(context, "poc-recorder");
      const sink = context.createGain();
      sink.gain.value = 0;
      const chunks = [];
      worklet.port.onmessage = (event) => {
        if (event.data instanceof Float32Array) {
          chunks.push(event.data);
        }
      };
      source.connect(worklet);
      worklet.connect(sink);
      sink.connect(context.destination);

      const session = {
        context,
        stream,
        source,
        worklet,
        sink,
        chunks,
        sampleRate: context.sampleRate,
        startedAt: performance.now(),
        intervalId: 0,
        timeoutId: 0,
        purpose,
      };
      state.audioSession = session;
      state.busy = false;
      state.isRecording = true;
      state.purpose = purpose;
      context = null;
      stream = null;
      render();

      const timerElement = purpose === "enroll" ? els.enrollTimer : els.verifyTimer;
      timerElement.textContent = "0.0s";
      session.intervalId = window.setInterval(() => {
        const elapsed = Math.min(MAX_RECORDING_SECONDS, (performance.now() - session.startedAt) / 1000);
        timerElement.textContent = `${elapsed.toFixed(1)}s`;
      }, 100);
      session.timeoutId = window.setTimeout(() => {
        if (state.audioSession === session) {
          stopRecording().catch(() => {});
        }
      }, MAX_RECORDING_SECONDS * 1000);
    } catch (error) {
      if (stream) {
        try {
          stream.getTracks().forEach((track) => track.stop());
        } catch (cleanupError) { /* ignore */ }
      }
      if (context) {
        try {
          await context.close();
        } catch (cleanupError) { /* ignore */ }
      }
      state.busy = false;
      state.isRecording = false;
      state.purpose = null;
      state.audioSession = null;
      render();
      showNotice(purpose, "Audio recording is not available in this browser. Use an audio file instead.", "error");
    }
  }

  async function closeAudioSession(session) {
    try {
      session.worklet.port.onmessage = null;
    } catch (error) { /* ignore */ }
    for (const node of [session.source, session.worklet, session.sink]) {
      try {
        node.disconnect();
      } catch (error) { /* ignore */ }
    }
    try {
      session.stream.getTracks().forEach((track) => track.stop());
    } catch (error) { /* ignore */ }
    try {
      await session.context.close();
    } catch (error) { /* ignore */ }
  }

  async function stopRecording() {
    const session = state.audioSession;
    if (!session) {
      return;
    }
    state.audioSession = null;
    window.clearInterval(session.intervalId);
    window.clearTimeout(session.timeoutId);
    const elapsed = (performance.now() - session.startedAt) / 1000;
    const purpose = session.purpose;
    state.isRecording = false;
    state.purpose = null;
    closeAudioSession(session);

    if (elapsed < MIN_RECORDING_SECONDS) {
      render();
      showNotice(purpose, "That was very short. Record the whole phrase, about 3 to 4 seconds.", "error");
      return;
    }

    const totalSamples = session.chunks.reduce((sum, chunk) => sum + chunk.length, 0);
    if (totalSamples < session.sampleRate * 0.5) {
      render();
      showNotice(purpose, "No audio was captured. Check your microphone and try again.", "error");
      return;
    }

    await runRequest(purpose, async () => {
      const merged = new Float32Array(totalSamples);
      let offset = 0;
      for (const chunk of session.chunks) {
        merged.set(chunk, offset);
        offset += chunk.length;
      }
      const wavBytes = await resampleToWav16k(merged, session.sampleRate);
      await submitAudio(purpose, wavBytes);
    });
  }

  async function runRequest(purpose, work) {
    if (state.busy) {
      return;
    }
    state.busy = true;
    state.purpose = purpose;
    hideNotice(purpose);
    render();
    try {
      await work();
    } catch (error) {
      const message = error instanceof RequestError
        ? error.message
        : "Something went wrong. No greeting was returned. Try again.";
      showNotice(purpose, message, "error");
      if (error instanceof RequestError && error.status === 409) {
        refreshStatus().catch(() => {});
      }
    } finally {
      state.busy = false;
      state.purpose = null;
      render();
    }
  }

  async function submitAudio(purpose, wavBytes) {
    if (!state.status || !state.status.user) {
      throw new RequestError("The profile is not ready. Reload the page and try again.", 0);
    }
    const headers = {
      "Content-Type": "audio/wav",
      "X-Live-Confirm": "yes",
    };
    let url;
    if (purpose === "enroll") {
      headers["X-Voice-Consent"] = "yes";
      url = "/api/enrollment/samples";
    } else {
      headers["X-Claimed-User"] = state.status.user.id;
      url = "/api/verify";
    }

    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers,
        body: wavBytes,
        cache: "no-store",
      });
    } catch (error) {
      throw new RequestError("The local server could not be reached. Check that app.py is still running.", 0);
    }

    let data = {};
    try {
      data = await response.json();
    } catch (error) { /* keep the fallback message */ }

    if (!response.ok) {
      const message = data && typeof data.message === "string"
        ? data.message
        : "The request failed. No greeting was returned.";
      throw new RequestError(message, response.status);
    }

    if (purpose === "enroll") {
      handleEnrollResult(data);
    } else {
      handleVerifyResult(data);
    }
  }

  function handleEnrollResult(data) {
    if (!state.status) {
      return;
    }
    const enrolled = Boolean(data.enrolled);
    state.status.enrolled = enrolled;
    state.status.pending_samples = Number.isFinite(Number(data.pending_samples))
      ? Number(data.pending_samples)
      : state.status.pending_samples;
    if (enrolled) {
      hideNotice("enroll");
    } else {
      const message = typeof data.message === "string"
        ? data.message
        : `Sample ${state.status.pending_samples} accepted.`;
      showNotice("enroll", message, "info");
    }
    render();
  }

  function handleVerifyResult(data) {
    hideNotice("verify");

    const verified = data && data.verified === true && data.result === "verified"
      && typeof data.reply_text === "string" && data.reply_text.length > 0;

    if (verified) {
      state.lastGreeting = data.reply_text;
      setResult(
        "verified",
        "Match · greeting returned",
        data.reply_text,
        "Your voice matched the enrolled template and the placeholder liveness check passed. No score is shown."
      );
      speakGreeting(data.reply_text);
      return;
    }

    if (data && data.result === "retry") {
      setResult(
        "retry",
        "Try again",
        "Let's try that again.",
        typeof data.message === "string" ? data.message : "I could not hear enough clear speech. Try again."
      );
      return;
    }

    if (data && data.result === "not_enrolled") {
      hideResult();
      showNotice(
        "verify",
        typeof data.message === "string" ? data.message : "Voice sign-in is not set up. Enroll a voice first.",
        "info"
      );
      refreshStatus().catch(() => {});
      return;
    }

    setResult(
      "failed",
      "No match",
      "Voice not verified.",
      "No greeting was returned. Try again, or use another sign-in method."
    );
  }

  async function handleFile(event, purpose) {
    const input = event.currentTarget;
    const file = input.files && input.files[0];
    input.value = "";
    if (!file || state.busy || state.isRecording) {
      return;
    }

    if (purpose === "enroll") {
      if (!state.status || state.status.enrolled) {
        return;
      }
      if (!els.enrollConsent.checked || !els.enrollLive.checked) {
        showNotice("enroll", "Tick both confirmations before choosing a file.", "error");
        return;
      }
    } else {
      if (!state.status || !state.status.enrolled) {
        return;
      }
      if (!els.verifyLive.checked) {
        showNotice("verify", "Tick the live-voice confirmation before choosing a file.", "error");
        return;
      }
    }

    if (file.size > MAX_FILE_BYTES) {
      showNotice(purpose, "That file is too large. Use a short recording, 12 seconds or less.", "error");
      return;
    }

    hideNotice(purpose);
    if (purpose === "verify") {
      hideResult();
    }

    await runRequest(purpose, async () => {
      let context = null;
      try {
        const arrayBuffer = await file.arrayBuffer();
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        if (!AudioCtx) {
          throw new Error("Audio decoding is not available.");
        }
        context = new AudioCtx();
        const decoded = await context.decodeAudioData(arrayBuffer.slice(0));
        const mono = mixToMono(decoded);
        const wavBytes = await resampleToWav16k(mono, decoded.sampleRate);
        try {
          await context.close();
        } catch (error) { /* ignore */ }
        context = null;
        await submitAudio(purpose, wavBytes);
      } catch (error) {
        if (context) {
          try {
            await context.close();
          } catch (cleanupError) { /* ignore */ }
        }
        if (error instanceof RequestError) {
          throw error;
        }
        throw new RequestError("That file could not be read as audio. Try a WAV file, or record with your microphone.", 0);
      }
    });
  }

  async function removeEnrollment() {
    if (state.busy || state.isRecording) {
      return;
    }
    state.busy = true;
    state.purpose = null;
    hideNotice("enroll");
    hideNotice("verify");
    render();
    try {
      const response = await fetch("/api/enrollment", { method: "DELETE", cache: "no-store" });
      let data = {};
      try {
        data = await response.json();
      } catch (error) { /* keep the fallback message */ }
      if (!response.ok) {
        throw new RequestError(
          data && typeof data.message === "string" ? data.message : "The enrollment could not be removed. Try again.",
          response.status
        );
      }
      if (state.status) {
        state.status.enrolled = false;
        state.status.pending_samples = 0;
      }
      hideResult();
      els.enrollConsent.checked = false;
      els.enrollLive.checked = false;
      els.verifyLive.checked = false;
      showNotice("enroll", "Enrollment removed. You can enroll again when you are ready.", "info");
    } catch (error) {
      showNotice(
        "enroll",
        error instanceof RequestError ? error.message : "The enrollment could not be removed. Try again.",
        "error"
      );
      refreshStatus().catch(() => {});
    } finally {
      state.busy = false;
      render();
    }
  }

  function mixToMono(audioBuffer) {
    const channels = audioBuffer.numberOfChannels;
    if (channels === 1) {
      return audioBuffer.getChannelData(0).slice();
    }
    const mono = new Float32Array(audioBuffer.length);
    for (let channel = 0; channel < channels; channel += 1) {
      const data = audioBuffer.getChannelData(channel);
      for (let i = 0; i < data.length; i += 1) {
        mono[i] += data[i] / channels;
      }
    }
    return mono;
  }

  async function resampleToWav16k(samples, sourceRate) {
    if (!samples || samples.length === 0) {
      return encodeWav(new Float32Array(0));
    }
    if (sourceRate === TARGET_SAMPLE_RATE) {
      return encodeWav(samples);
    }

    const targetLength = Math.max(1, Math.round(samples.length * TARGET_SAMPLE_RATE / sourceRate));
    const OfflineCtor = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    if (OfflineCtor) {
      const offline = new OfflineCtor(1, targetLength, TARGET_SAMPLE_RATE);
      const buffer = offline.createBuffer(1, samples.length, sourceRate);
      buffer.copyToChannel(samples, 0);
      const source = offline.createBufferSource();
      source.buffer = buffer;
      source.connect(offline.destination);
      source.start(0);
      const rendered = await offline.startRendering();
      return encodeWav(rendered.getChannelData(0));
    }

    const output = new Float32Array(targetLength);
    for (let i = 0; i < targetLength; i += 1) {
      const position = i * sourceRate / TARGET_SAMPLE_RATE;
      const lower = Math.min(Math.floor(position), samples.length - 1);
      const upper = Math.min(lower + 1, samples.length - 1);
      const fraction = position - Math.floor(position);
      output[i] = samples[lower] * (1 - fraction) + samples[upper] * fraction;
    }
    return encodeWav(output);
  }

  function encodeWav(samples) {
    const dataLength = samples.length * 2;
    const buffer = new ArrayBuffer(44 + dataLength);
    const view = new DataView(buffer);
    const writeText = (offset, text) => {
      for (let i = 0; i < text.length; i += 1) {
        view.setUint8(offset + i, text.charCodeAt(i));
      }
    };

    writeText(0, "RIFF");
    view.setUint32(4, 36 + dataLength, true);
    writeText(8, "WAVE");
    writeText(12, "fmt ");
    view.setUint32(16, 16, true);
    view.setUint16(20, 1, true);
    view.setUint16(22, 1, true);
    view.setUint32(24, TARGET_SAMPLE_RATE, true);
    view.setUint32(28, TARGET_SAMPLE_RATE * 2, true);
    view.setUint16(32, 2, true);
    view.setUint16(34, 16, true);
    writeText(36, "data");
    view.setUint32(40, dataLength, true);

    let offset = 44;
    for (let i = 0; i < samples.length; i += 1, offset += 2) {
      const sample = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(offset, sample < 0 ? sample * 0x8000 : sample * 0x7fff, true);
    }
    return new Uint8Array(buffer);
  }

  function init() {
    cacheElements();
    bindEvents();
    hideResult();
    refreshStatus().catch(() => {
      state.status = null;
      render();
      showNotice(
        "enroll",
        "The local server could not be reached. Start it with \"python app.py\", then reload this page.",
        "error"
      );
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
