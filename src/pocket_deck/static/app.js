const TOKEN_STORAGE_KEY = "pocket_deck_token";
const BENTO_PAGE_SIZE = 12;
const VOL_THROTTLE_MS = 100;
const WS_BACKOFF_MIN_MS = 1000;
const WS_BACKOFF_MAX_MS = 15000;

let deckConfig = null;
let activeButtons = [];
let currentProfileId = "";
let currentContextMode = "auto";
let currentPage = 0;
let totalPages = 1;
let isDraggingFader = false;
let toastTimer = null;
let audioSupported = true;
let mediaSupported = true;
let languageSupported = true;
let autoProfileSupported = true;
let sfxEnabled = true;
let sfxAudioCtx = null;
let wsReconnectDelay = WS_BACKOFF_MIN_MS;

function playClick(freq = 210) {
  if (!sfxEnabled) return;
  try {
    if (!sfxAudioCtx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (Ctx) sfxAudioCtx = new Ctx();
    }
    if (!sfxAudioCtx) return;
    if (sfxAudioCtx.state === "suspended") sfxAudioCtx.resume();
    const now = sfxAudioCtx.currentTime;
    const osc = sfxAudioCtx.createOscillator();
    const gain = sfxAudioCtx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, now);
    osc.frequency.exponentialRampToValueAtTime(55, now + 0.036);
    gain.gain.setValueAtTime(0.08, now);
    gain.gain.exponentialRampToValueAtTime(0.001, now + 0.04);
    osc.connect(gain);
    gain.connect(sfxAudioCtx.destination);
    osc.start(now);
    osc.stop(now + 0.045);
  } catch {}
}

function toggleClickSfx() {
  sfxEnabled = !sfxEnabled;
  const btn = document.getElementById("sfx-btn");
  if (btn) {
    btn.classList.toggle("is-on", sfxEnabled);
    btn.textContent = `Click SFX: ${sfxEnabled ? "ON" : "OFF"}`;
  }
  if (sfxEnabled) playClick(260);
}

function vibrate(ms = 12) {
  if (navigator.vibrate) {
    try { navigator.vibrate(ms); } catch {}
  }
}

function safeIconName(name, fallback = "zap") {
  const clean = String(name || "").trim().toLowerCase();
  return /^[a-z0-9-]+$/.test(clean) ? clean : fallback;
}

function hexToRgbTriplet(hex) {
  const clean = (hex || "#38bdf8").replace("#", "");
  const full = clean.length === 3 ? clean.split("").map((c) => c + c).join("") : clean;
  const num = parseInt(full, 16);
  if (Number.isNaN(num)) return "56, 189, 248";
  return `${(num >> 16) & 255}, ${(num >> 8) & 255}, ${num & 255}`;
}

function bootstrapTokenFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const urlToken = params.get("token");
  if (urlToken) {
    localStorage.setItem(TOKEN_STORAGE_KEY, urlToken.trim());
    window.history.replaceState({}, document.title, window.location.pathname);
  }
}

function getAuthToken() {
  return localStorage.getItem(TOKEN_STORAGE_KEY) || "";
}

function isAuthModalOpen() {
  const dialog = document.getElementById("auth-modal");
  return Boolean(dialog && dialog.open);
}

function openAuthModal() {
  const dialog = document.getElementById("auth-modal");
  const input = document.getElementById("token-input");
  if (!dialog || !input) return;
  input.value = getAuthToken();
  if (!dialog.open) {
    if (typeof dialog.showModal === "function") {
      dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
  }
  input.focus();
  input.select();
}

function closeAuthModal() {
  const dialog = document.getElementById("auth-modal");
  if (!dialog || !dialog.open) return;
  if (typeof dialog.close === "function") {
    dialog.close();
  } else {
    dialog.removeAttribute("open");
  }
}

function savePairingToken() {
  const val = document.getElementById("token-input").value.trim();
  if (!val) return;
  localStorage.setItem(TOKEN_STORAGE_KEY, val);
  closeAuthModal();
  window.location.reload();
}

async function apiFetch(url, options = {}) {
  const token = getAuthToken();
  const headers = {
    ...(options.headers || {}),
    Authorization: `Bearer ${token}`,
    "X-PocketDeck-Client": "1",
  };
  const res = await fetch(url, { ...options, headers });
  if (res.status === 401) {
    openAuthModal();
    throw new Error("Unauthorized");
  }
  return res;
}

function showToast(msg, isErr = false) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.toggle("is-err", isErr);
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1600);
}

function toggleFullscreen() {
  if (!document.fullscreenElement) {
    document.documentElement.requestFullscreen?.().catch(() => {});
  } else {
    document.exitFullscreen?.().catch(() => {});
  }
}

function setTelemetryDrawerOpen(open) {
  const drawer = document.getElementById("telemetry-drawer");
  const btn = document.getElementById("btn-telemetry");
  if (!drawer || !btn) return;
  drawer.classList.toggle("is-open", open);
  drawer.setAttribute("aria-hidden", open ? "false" : "true");
  btn.classList.toggle("is-open", open);
  btn.setAttribute("aria-expanded", open ? "true" : "false");
  playClick(open ? 220 : 180);
}

function toggleTelemetryDrawer() {
  const drawer = document.getElementById("telemetry-drawer");
  if (!drawer) return;
  setTelemetryDrawerOpen(!drawer.classList.contains("is-open"));
}

function updateClock() {
  const el = document.getElementById("clock");
  if (!el) return;
  el.textContent = new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

function setLucideIcon(container, iconName) {
  if (!container) return;
  const icon = document.createElement("i");
  icon.setAttribute("data-lucide", safeIconName(iconName));
  container.replaceChildren(icon);
  if (window.lucide) lucide.createIcons();
}

function setFaderUI(pct, muted = false) {
  const clamped = Math.max(0, Math.min(100, Math.round(pct)));
  const visHeight = muted ? 0 : clamped;
  document.getElementById("fader-fill").style.height = `${visHeight}%`;
  document.getElementById("fader-val").textContent = muted ? "MUTED" : `${clamped}%`;
  const track = document.getElementById("fader-track");
  if (track) track.setAttribute("aria-valuenow", String(visHeight));
  const volIcon = muted || clamped === 0 ? "volume-x" : clamped < 50 ? "volume-1" : "volume-2";
  setLucideIcon(document.getElementById("vol-icon-wrap"), volIcon);
  return clamped;
}

function setControlSupported(el, supported, unsupportedTitle) {
  if (!el) return;
  if ("disabled" in el) el.disabled = !supported;
  el.classList.toggle("control-unsupported", !supported);
  el.setAttribute("aria-disabled", supported ? "false" : "true");
  if (!supported && unsupportedTitle) {
    el.title = unsupportedTitle;
  }
}

function applyAudioState(aud) {
  if (!aud) return;
  const supported = aud.supported !== false;
  audioSupported = supported;
  const reason = "Audio control is not supported on this OS";

  const faderTrack = document.getElementById("fader-track");
  setControlSupported(faderTrack, supported, reason);
  setControlSupported(document.getElementById("btn-mic"), supported, reason);
  setControlSupported(document.getElementById("btn-output"), supported, reason);
  setControlSupported(document.getElementById("btn-mute"), supported, reason);
  setControlSupported(document.getElementById("btn-vol-up"), supported, reason);
  setControlSupported(document.getElementById("btn-vol-down"), supported, reason);

  if (!supported) {
    document.getElementById("fader-fill").style.height = "0%";
    document.getElementById("fader-val").textContent = "N/A";
    document.getElementById("btn-mute").classList.remove("active-mute");
    faderTrack.classList.remove("muted-state");
    document.getElementById("btn-mic").classList.remove("mic-muted");
    document.getElementById("mic-badge-text").textContent = "N/A";
    document.getElementById("output-name").textContent = "N/A";
    return;
  }

  const muted = Boolean(aud.muted);
  document.getElementById("btn-mute").classList.toggle("active-mute", muted);
  faderTrack.classList.toggle("muted-state", muted);
  if (typeof aud.volume === "number" && !isDraggingFader) {
    setFaderUI(aud.volume, muted);
  }

  const micMuted = Boolean(aud.mic_muted);
  document.getElementById("btn-mic").classList.toggle("mic-muted", micMuted);
  document.getElementById("mic-badge-text").textContent = micMuted ? "MUTED" : "LIVE";
  setLucideIcon(document.getElementById("mic-icon-wrap"), micMuted ? "mic-off" : "mic");

  if (aud.output_device) {
    const shortName = aud.output_device.split("(")[0].trim();
    document.getElementById("output-name").textContent = (shortName || aud.output_device).toUpperCase();
  }
}

function applyMediaState(med) {
  if (!med) return;
  const supported = med.supported !== false;
  mediaSupported = supported;
  const btn = document.getElementById("btn-play");
  const label = document.getElementById("play-label");
  const iconWrap = document.getElementById("play-icon-wrap");

  setControlSupported(btn, supported, "Media control is not supported on this OS");
  if (!supported) {
    btn.classList.remove("is-playing");
    label.textContent = "N/A";
    setLucideIcon(iconWrap, "play");
    return;
  }

  const playing = Boolean(med.is_playing);
  btn.classList.toggle("is-playing", playing);
  label.textContent = playing ? "Pause" : "Play";
  setLucideIcon(iconWrap, playing ? "pause" : "play");
}

function applyTelemetryState(tel) {
  if (!tel) return;
  const cpu = Math.max(0, Math.min(100, Math.round(Number(tel.cpu_percent ?? 0))));
  const ram = Math.max(0, Math.min(100, Math.round(Number(tel.ram_percent ?? 0))));

  const cpuClass = cpu >= 90 ? "load-crit" : cpu >= 75 ? "load-warn" : "";
  const ramClass = ram >= 90 ? "load-crit" : ram >= 75 ? "load-warn" : "";

  const cpuEl = document.getElementById("cpu-stat");
  const ramEl = document.getElementById("ram-stat");
  const cpuMini = document.getElementById("telemetry-cpu-mini");
  const cpuBar = document.getElementById("cpu-bar-fill");
  const ramBar = document.getElementById("ram-bar-fill");

  cpuEl.textContent = `${cpu}%`;
  ramEl.textContent = `${ram}%`;
  cpuMini.textContent = `CPU ${cpu}%`;

  cpuEl.className = cpuClass;
  ramEl.className = ramClass;

  cpuBar.style.width = `${cpu}%`;
  ramBar.style.width = `${ram}%`;
  cpuBar.className = `meter-fill meter-cpu ${cpuClass}`.trim();
  ramBar.className = `meter-fill meter-ram ${ramClass}`.trim();
}

function getProfileKeys() {
  if (!deckConfig) return ["default"];
  const extra = Object.keys(deckConfig.profiles || {}).filter((k) => k !== "default");
  return ["default", ...extra];
}

function rebuildDeckTabs() {
  const tabs = document.getElementById("deck-tabs");
  if (!tabs || !deckConfig) return;
  tabs.replaceChildren();

  const keys = getProfileKeys();
  keys.forEach((key) => {
    const profileObj = deckConfig.profiles?.[key];
    const label = key === "default" ? "Main" : (profileObj?.label || key);
    const tab = document.createElement("button");
    tab.type = "button";
    tab.className = "deck-tab";
    tab.dataset.profile = key;
    tab.textContent = label;
    tab.classList.toggle("active", key === currentProfileId);
    tab.addEventListener("click", () => selectProfile(key));
    tabs.appendChild(tab);
  });
}

async function selectProfile(profileKey) {
  if (!deckConfig) return;
  playClick(240);
  vibrate(10);
  const res = await apiFetch(`/api/context/profile/${encodeURIComponent(profileKey)}`, {
    method: "POST",
  }).catch(() => null);
  if (res && res.ok) {
    const data = await res.json();
    applyContextState(data.context);
    showToast(`PROFILE → ${profileKey.toUpperCase()}`);
  }
}

async function toggleProfilePin() {
  if (!deckConfig) return;
  if (autoProfileSupported) {
    const target = currentContextMode === "manual" ? "auto" : (currentProfileId || "default");
    await selectProfile(target);
    return;
  }
  const keys = getProfileKeys();
  const nextKey = keys[(keys.indexOf(currentProfileId) + 1) % keys.length];
  await selectProfile(nextKey);
}

function applyContextState(ctx) {
  if (!ctx || !deckConfig) return;
  const nextProfile = ctx.active_profile || "default";
  const nextMode = ctx.mode || "auto";
  autoProfileSupported = ctx.supported !== false;
  currentContextMode = nextMode;

  const keys = getProfileKeys();
  const profileIdx = Math.max(0, keys.indexOf(nextProfile));
  const indexTag = document.getElementById("deck-index-tag");
  if (indexTag) indexTag.textContent = `// ${String(profileIdx + 1).padStart(2, "0")}`;

  const profileObj = deckConfig.profiles?.[nextProfile];
  const displayLabel = (profileObj ? profileObj.label : "MAIN").toUpperCase();
  const prefix = nextMode === "manual" ? "PINNED" : autoProfileSupported ? "AUTO" : "STATIC";

  const pill = document.getElementById("profile-pill");
  document.getElementById("profile-label").textContent = `${prefix} · ${displayLabel}`;
  pill.title = autoProfileSupported
    ? "Tap to pin current profile or return to AUTO"
    : "Auto window detection unavailable on this OS - tap to switch profiles manually";
  pill.classList.toggle("manual-pinned", nextMode === "manual");

  const activeAppEl = document.getElementById("active-app-name");
  if (activeAppEl) {
    activeAppEl.textContent = ctx.active_process || displayLabel;
  }

  if (nextProfile !== currentProfileId) {
    const prevIdx = keys.indexOf(currentProfileId);
    const dir = prevIdx === -1 ? 0 : profileIdx > prevIdx ? 1 : -1;
    currentProfileId = nextProfile;
    activeButtons = profileObj ? profileObj.buttons : (deckConfig.buttons || []);
    totalPages = Math.max(1, Math.ceil(activeButtons.length / BENTO_PAGE_SIZE));
    rebuildDeckTabs();
    renderPage(0, dir);
  } else {
    document.querySelectorAll(".deck-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.profile === currentProfileId);
    });
  }
}

function resolveTileLayout(button, indexInPage) {
  if (button.layout === "wide" || button.layout === "compact") {
    return button.layout;
  }
  return indexInPage <= 2 || indexInPage >= 9 ? "wide" : "compact";
}

function renderPage(pageIdx, dir = 0) {
  totalPages = Math.max(1, Math.ceil(activeButtons.length / BENTO_PAGE_SIZE));
  currentPage = ((pageIdx % totalPages) + totalPages) % totalPages;
  const slice = activeButtons.slice(currentPage * BENTO_PAGE_SIZE, (currentPage + 1) * BENTO_PAGE_SIZE);
  const grid = document.getElementById("grid");

  const build = () => {
    grid.replaceChildren();
    slice.forEach((b, idx) => {
      const accent = b.color || "#38BDF8";
      const layout = resolveTileLayout(b, idx);
      const el = document.createElement("button");
      el.type = "button";
      el.className = `tile tile-${layout}`;
      el.style.setProperty("--acc", accent);
      el.style.setProperty("--acc-rgb", hexToRgbTriplet(accent));

      if (layout === "wide" && (b.sublabel || b.type)) {
        const tag = document.createElement("span");
        tag.className = "tile-tag";
        tag.textContent = b.sublabel || b.type;
        el.appendChild(tag);
      }

      const iconBox = document.createElement("span");
      iconBox.className = "tile-icon";
      const icon = document.createElement("i");
      icon.setAttribute("data-lucide", safeIconName(b.icon));
      iconBox.appendChild(icon);

      const title = document.createElement("span");
      title.className = "tile-title";
      title.textContent = b.label || "";

      el.append(iconBox, title);

      el.addEventListener("pointerdown", () => el.classList.add("is-pressed"));
      const release = () => el.classList.remove("is-pressed");
      el.addEventListener("pointerup", release);
      el.addEventListener("pointerleave", release);
      el.addEventListener("pointercancel", release);
      el.addEventListener("click", () => trigger(b.id, b.label, el));

      grid.appendChild(el);
    });
    if (window.lucide) lucide.createIcons();
  };

  if (dir !== 0) {
    const cls = dir > 0 ? "slide-left" : "slide-right";
    grid.classList.add(cls);
    setTimeout(() => {
      build();
      grid.classList.remove(cls);
    }, 115);
  } else {
    build();
  }
}

function isValidWsSubprotocolToken(token) {
  return /^[A-Za-z0-9._~-]+$/.test(token);
}

function openSocketWithFallback(proto, token) {
  const baseUrl = `${proto}://${location.host}/ws`;
  if (isValidWsSubprotocolToken(token)) {
    try {
      return new WebSocket(baseUrl, ["pocket-deck", `pocket-deck.token.${token}`]);
    } catch {}
  }
  return new WebSocket(`${baseUrl}?token=${encodeURIComponent(token)}`);
}

function connectWebSocket() {
  const token = getAuthToken();
  if (!token) {
    openAuthModal();
    return;
  }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const beacon = document.getElementById("live-beacon");
  let ws;
  try {
    ws = openSocketWithFallback(proto, token);
  } catch {
    beacon?.classList.add("offline");
    showToast("WebSocket connection failed", true);
    const delay = wsReconnectDelay;
    wsReconnectDelay = Math.min(WS_BACKOFF_MAX_MS, wsReconnectDelay * 2);
    setTimeout(connectWebSocket, delay);
    return;
  }

  ws.onopen = () => {
    beacon.classList.remove("offline");
    wsReconnectDelay = WS_BACKOFF_MIN_MS;
  };
  ws.onmessage = (ev) => {
    let msg;
    try {
      msg = JSON.parse(ev.data);
    } catch {
      return;
    }
    if (msg && msg.type === "state" && msg.data) {
      if (msg.data.audio) applyAudioState(msg.data.audio);
      if (msg.data.media) applyMediaState(msg.data.media);
      if (msg.data.telemetry) applyTelemetryState(msg.data.telemetry);
      if (msg.data.context) applyContextState(msg.data.context);
      if (msg.data.language) applyLanguageState(msg.data.language);
    }
  };
  ws.onclose = (ev) => {
    beacon.classList.add("offline");
    if (ev.code === 1008) {
      openAuthModal();
      return;
    }
    const delay = wsReconnectDelay;
    wsReconnectDelay = Math.min(WS_BACKOFF_MAX_MS, wsReconnectDelay * 2);
    setTimeout(connectWebSocket, delay);
  };
}

function flashTileAck(el, ok) {
  if (!el) return;
  const cls = ok ? "ack-ok" : "ack-err";
  el.classList.add(cls);
  setTimeout(() => el.classList.remove(cls), 200);
}

async function trigger(id, label, el) {
  if (el && el.disabled) return;
  playClick(205);
  vibrate(12);
  if (el) {
    el.classList.add("pressed");
    setTimeout(() => el.classList.remove("pressed"), 110);
  }
  try {
    const res = await apiFetch(`/api/trigger/${encodeURIComponent(id)}`, { method: "POST" });
    if (res.status === 501) {
      flashTileAck(el, false);
      showToast("Not supported on this OS", true);
      return;
    }
    if (!res.ok) throw new Error();
    const data = await res.json();
    flashTileAck(el, true);
    if (data.audio) applyAudioState(data.audio);
    if (data.media) {
      applyMediaState(data.media);
      showToast(data.media.is_playing ? "MEDIA → PLAYING" : "MEDIA → PAUSED");
      return;
    }
    showToast(label);
  } catch {
    flashTileAck(el, false);
    showToast(`FAILED → ${label}`, true);
  }
}

async function toggleMic() {
  if (!audioSupported) return;
  playClick(190);
  vibrate(12);
  const res = await apiFetch("/api/audio/mic-mute", { method: "POST" }).catch(() => null);
  if (!res) return;
  if (res.status === 501) {
    showToast("Not supported on this OS", true);
    return;
  }
  if (res.ok) {
    const data = await res.json();
    applyAudioState(data.audio);
    showToast(data.audio.mic_muted ? "MIC → MUTED" : "MIC → LIVE");
  }
}

async function switchOutput() {
  if (!audioSupported) return;
  playClick(215);
  vibrate(10);
  const res = await apiFetch("/api/audio/switch-output", { method: "POST" }).catch(() => null);
  if (!res) return;
  if (res.status === 501) {
    showToast("Not supported on this OS", true);
    return;
  }
  if (res.ok) {
    const data = await res.json();
    applyAudioState(data.audio);
    const shortName = (data.audio.output_device || "").split("(")[0].trim();
    showToast(`OUTPUT → ${shortName}`);
  }
}

function applyLanguageState(lang) {
  if (!lang) return;
  const supported = lang.supported !== false;
  languageSupported = supported;
  const btn = document.getElementById("btn-lang");
  const badge = document.getElementById("lang-badge");

  setControlSupported(btn, supported, "Keyboard layout switching is not supported on this OS");
  if (!supported) {
    badge.textContent = "N/A";
    btn.classList.remove("lang-alt");
    return;
  }
  if (!lang.current) return;
  const code = String(lang.current).toUpperCase();
  badge.textContent = code;
  btn.classList.toggle("lang-alt", code !== "EN");
}

async function cycleLanguage() {
  if (!languageSupported) return;
  playClick(225);
  vibrate(10);
  const res = await apiFetch("/api/language/cycle", { method: "POST" }).catch(() => null);
  if (!res) return;
  if (res.status === 501) {
    showToast("Not supported on this OS", true);
    return;
  }
  if (res.ok) {
    const data = await res.json();
    applyLanguageState(data.language);
    showToast(`KEYBOARD → ${data.language.current}`);
  }
}

function setupVerticalFader() {
  const track = document.getElementById("fader-track");
  if (!track) return;

  let lastSentAt = 0;
  let lastSentPct = null;
  let pendingPct = null;
  let trailingTimer = null;
  let inFlight = false;

  const flushPending = () => {
    if (inFlight || pendingPct === null) return;
    if (pendingPct === lastSentPct) {
      pendingPct = null;
      return;
    }
    const elapsed = Date.now() - lastSentAt;
    if (elapsed < VOL_THROTTLE_MS) {
      if (!trailingTimer) {
        trailingTimer = setTimeout(() => {
          trailingTimer = null;
          flushPending();
        }, VOL_THROTTLE_MS - elapsed);
      }
      return;
    }
    const pctToSend = pendingPct;
    pendingPct = null;
    inFlight = true;
    lastSentAt = Date.now();
    lastSentPct = pctToSend;
    apiFetch(`/api/volume/${pctToSend}`, { method: "POST" })
      .catch(() => {})
      .finally(() => {
        inFlight = false;
        if (pendingPct !== null && pendingPct !== lastSentPct) {
          flushPending();
        }
      });
  };

  const scheduleVolume = (pct) => {
    if (pct === lastSentPct && pendingPct === null) return;
    pendingPct = pct;
    flushPending();
  };

  const updateFromPointer = (clientY) => {
    const rect = track.getBoundingClientRect();
    const ratio = (rect.bottom - clientY) / rect.height;
    const pct = setFaderUI(ratio * 100, false);
    track.classList.remove("muted-state");
    scheduleVolume(pct);
  };

  track.addEventListener("pointerdown", (e) => {
    if (!audioSupported) return;
    isDraggingFader = true;
    lastSentPct = null;
    track.classList.add("is-dragging");
    track.setPointerCapture(e.pointerId);
    vibrate(10);
    updateFromPointer(e.clientY);
  });
  track.addEventListener("pointermove", (e) => {
    if (isDraggingFader) updateFromPointer(e.clientY);
  });
  const endDrag = () => {
    if (!isDraggingFader) return;
    isDraggingFader = false;
    track.classList.remove("is-dragging");
    if (pendingPct !== null && pendingPct !== lastSentPct) {
      clearTimeout(trailingTimer);
      trailingTimer = null;
      lastSentAt = 0;
      flushPending();
    }
    playClick(230);
  };
  track.addEventListener("pointerup", endDrag);
  track.addEventListener("pointercancel", endDrag);

  track.addEventListener(
    "wheel",
    (e) => {
      if (!audioSupported) return;
      e.preventDefault();
      trigger(e.deltaY < 0 ? "vol_up" : "vol_down", e.deltaY < 0 ? "Vol +" : "Vol -", null);
    },
    { passive: false }
  );

  track.addEventListener("keydown", (e) => {
    if (!audioSupported) return;
    const current = Number(track.getAttribute("aria-valuenow") || 0);
    if (e.key === "ArrowUp" || e.key === "ArrowRight") {
      e.preventDefault();
      e.stopPropagation();
      trigger("vol_up", "Vol +", null);
    } else if (e.key === "ArrowDown" || e.key === "ArrowLeft") {
      e.preventDefault();
      e.stopPropagation();
      trigger("vol_down", "Vol -", null);
    } else if (e.key === "Home") {
      e.preventDefault();
      e.stopPropagation();
      const pct = setFaderUI(0, false);
      track.classList.remove("muted-state");
      scheduleVolume(pct);
    } else if (e.key === "End") {
      e.preventDefault();
      e.stopPropagation();
      const pct = setFaderUI(100, false);
      track.classList.remove("muted-state");
      scheduleVolume(pct);
    } else if (e.key === "PageUp") {
      e.preventDefault();
      e.stopPropagation();
      const pct = setFaderUI(current + 10, false);
      track.classList.remove("muted-state");
      scheduleVolume(pct);
    } else if (e.key === "PageDown") {
      e.preventDefault();
      e.stopPropagation();
      const pct = setFaderUI(current - 10, false);
      track.classList.remove("muted-state");
      scheduleVolume(pct);
    }
  });
}

function setupStaticBindings() {
  document.getElementById("profile-pill")?.addEventListener("click", toggleProfilePin);
  document.getElementById("btn-telemetry")?.addEventListener("click", toggleTelemetryDrawer);
  document.getElementById("btn-auth")?.addEventListener("click", openAuthModal);
  document.getElementById("btn-fullscreen")?.addEventListener("click", toggleFullscreen);
  document.getElementById("sfx-btn")?.addEventListener("click", toggleClickSfx);
  document.getElementById("btn-mic")?.addEventListener("click", toggleMic);
  document.getElementById("btn-output")?.addEventListener("click", switchOutput);
  document.getElementById("btn-lang")?.addEventListener("click", cycleLanguage);

  const volUp = document.getElementById("btn-vol-up");
  volUp?.addEventListener("click", () => trigger("vol_up", "Vol +", volUp));
  const volDown = document.getElementById("btn-vol-down");
  volDown?.addEventListener("click", () => trigger("vol_down", "Vol -", volDown));
  const muteBtn = document.getElementById("btn-mute");
  muteBtn?.addEventListener("click", () => trigger("vol_mute", "Mute", muteBtn));
  const playBtn = document.getElementById("btn-play");
  playBtn?.addEventListener("click", () => trigger("media_play", "Play / Pause", playBtn));

  document.getElementById("btn-auth-cancel")?.addEventListener("click", closeAuthModal);
  document.getElementById("btn-auth-submit")?.addEventListener("click", savePairingToken);
  document.getElementById("token-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      savePairingToken();
    }
  });
}

function setupGesturesAndShortcuts() {
  const frame = document.getElementById("matrix-frame");
  let gridStartX = 0;
  let gridStartY = 0;

  frame.addEventListener(
    "touchstart",
    (e) => {
      gridStartX = e.changedTouches[0].screenX;
      gridStartY = e.changedTouches[0].screenY;
    },
    { passive: true }
  );

  frame.addEventListener(
    "touchend",
    (e) => {
      const dx = e.changedTouches[0].screenX - gridStartX;
      const dy = e.changedTouches[0].screenY - gridStartY;
      if (Math.abs(dx) < 54 || Math.abs(dx) < Math.abs(dy) * 1.3) return;

      if (totalPages > 1) {
        renderPage(dx < 0 ? currentPage + 1 : currentPage - 1, dx < 0 ? 1 : -1);
        return;
      }
      const keys = getProfileKeys();
      if (keys.length > 1) {
        const idx = keys.indexOf(currentProfileId);
        const nextIdx = (idx + (dx < 0 ? 1 : -1) + keys.length) % keys.length;
        selectProfile(keys[nextIdx]);
      }
    },
    { passive: true }
  );

  const header = document.getElementById("top-header");
  let headerStartY = 0;
  header.addEventListener("touchstart", (e) => { headerStartY = e.changedTouches[0].screenY; }, { passive: true });
  header.addEventListener("touchend", (e) => {
    if (e.changedTouches[0].screenY - headerStartY > 30) setTelemetryDrawerOpen(true);
  }, { passive: true });

  const drawer = document.getElementById("telemetry-drawer");
  let drawerStartY = 0;
  drawer.addEventListener("touchstart", (e) => { drawerStartY = e.changedTouches[0].screenY; }, { passive: true });
  drawer.addEventListener("touchend", (e) => {
    if (drawerStartY - e.changedTouches[0].screenY > 30) setTelemetryDrawerOpen(false);
  }, { passive: true });

  window.addEventListener("keydown", (e) => {
    if (isAuthModalOpen()) return;
    if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
    if (e.key === "t" || e.key === "T") {
      toggleTelemetryDrawer();
    } else if (e.key === "ArrowUp") {
      if (!audioSupported) return;
      e.preventDefault();
      trigger("vol_up", "Vol +", null);
    } else if (e.key === "ArrowDown") {
      if (!audioSupported) return;
      e.preventDefault();
      trigger("vol_down", "Vol -", null);
    } else if (/^[1-9]$/.test(e.key)) {
      const keys = getProfileKeys();
      const idx = Number(e.key) - 1;
      if (idx < keys.length) selectProfile(keys[idx]);
    }
  });
}

function setAwakeBadge(active) {
  const badge = document.getElementById("awake-badge");
  if (badge) badge.classList.toggle("is-hidden", !active);
}

function enableAndroidKeepAwake() {
  let lockEngaged = false;

  const requestNativeLock = async () => {
    if (!("wakeLock" in navigator)) return false;
    try {
      await navigator.wakeLock.request("screen");
      lockEngaged = true;
      setAwakeBadge(true);
      return true;
    } catch {
      return false;
    }
  };

  const startMediaStreamLock = async () => {
    if (lockEngaged) return;
    if (await requestNativeLock()) return;

    try {
      const canvas = document.createElement("canvas");
      canvas.width = 16;
      canvas.height = 16;
      const ctx = canvas.getContext("2d");
      let tick = 0;
      setInterval(() => {
        tick = (tick + 1) % 2;
        ctx.fillStyle = tick ? "#010101" : "#000000";
        ctx.fillRect(0, 0, 16, 16);
      }, 1000);

      const stream = canvas.captureStream(1);
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        const audioCtx = new AudioCtx();
        if (audioCtx.state === "suspended") await audioCtx.resume();
        const osc = audioCtx.createOscillator();
        const gain = audioCtx.createGain();
        gain.gain.value = 0.0001;
        const dest = audioCtx.createMediaStreamDestination();
        osc.connect(gain);
        gain.connect(dest);
        osc.start();
        dest.stream.getAudioTracks().forEach((track) => stream.addTrack(track));
      }

      const video = document.createElement("video");
      video.muted = false;
      video.loop = true;
      video.playsInline = true;
      video.setAttribute("playsinline", "");
      video.className = "keep-awake-video";
      video.srcObject = stream;
      document.body.appendChild(video);

      await video.play();
      lockEngaged = true;
      setAwakeBadge(true);
    } catch {}
  };

  requestNativeLock();
  document.addEventListener("touchend", startMediaStreamLock, { passive: true });
  document.addEventListener("click", startMediaStreamLock, { passive: true });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      lockEngaged = false;
      startMediaStreamLock();
    }
  });
}

async function init() {
  bootstrapTokenFromUrl();
  updateClock();
  setInterval(updateClock, 1000);
  setupStaticBindings();
  setupVerticalFader();
  setupGesturesAndShortcuts();

  if (!getAuthToken()) {
    openAuthModal();
    if (window.lucide) lucide.createIcons();
    return;
  }

  try {
    const [cfgRes, stateRes] = await Promise.all([apiFetch("/api/config"), apiFetch("/api/state")]);
    deckConfig = await cfgRes.json();
    const st = await stateRes.json();

    if (st.audio) applyAudioState(st.audio);
    if (st.media) applyMediaState(st.media);
    if (st.telemetry) applyTelemetryState(st.telemetry);
    if (st.language) applyLanguageState(st.language);

    applyContextState(st.context || { active_profile: "default", mode: "auto" });
    if (!currentProfileId) {
      currentProfileId = "default";
      activeButtons = deckConfig.buttons || [];
      rebuildDeckTabs();
      renderPage(0);
    }

    connectWebSocket();
    enableAndroidKeepAwake();
  } catch {
    if (window.lucide) lucide.createIcons();
  }
}

init();
