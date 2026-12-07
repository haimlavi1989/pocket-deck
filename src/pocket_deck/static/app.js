(() => {
  "use strict";

  const TOKEN_STORAGE_KEY = "pocket_deck_token";
  const GRID_SLOTS = 12;
  const WS_BACKOFF_MIN_MS = 1000;
  const WS_BACKOFF_MAX_MS = 15000;
  const VOLUME_THROTTLE_MS = 100;
  const HOLD_DURATION_MS = 320;
  const STATE_POLL_MS = 3000;
  const MEDIA_SYNC_LOCK_MS = 1000;

  let deckConfig = { buttons: [], profiles: {} };
  let activeProfileKey = "default";
  let contextMode = "auto";
  let audioSupported = true;
  let currentVolume = 50;
  let isMuted = false;
  let isStreamLive = false;
  let mediaSupported = true;
  let mediaHasSession = true;
  let mediaToggleInFlight = false;
  let mediaExpectedLive = null;
  let mediaLockUntil = 0;
  let lastServerIsPlaying = null;
  let mediaLockTimer = null;
  let wsReconnectTimer = null;
  let isDraggingFader = false;
  let sfxAudioCtx = null;
  let wsReconnectDelay = WS_BACKOFF_MIN_MS;
  let wsInstance = null;
  let toastTimer = null;
  let statePollTimer = null;

  const keycapEls = [];
  let currentSlotButtons = new Array(GRID_SLOTS).fill(null);

  /* ========================================================================
     1. WEB AUDIO SYNTHESIZED MECHANICAL SFX
     ======================================================================== */
  function getAudioCtx() {
    try {
      if (!sfxAudioCtx) {
        const Ctx = window.AudioContext || window.webkitAudioContext;
        if (Ctx) sfxAudioCtx = new Ctx();
      }
      if (sfxAudioCtx && sfxAudioCtx.state === "suspended") {
        sfxAudioCtx.resume().catch(() => {});
      }
      return sfxAudioCtx;
    } catch {
      return null;
    }
  }

  function sfxThock(freq = 165, vol = 0.09) {
    const ctx = getAudioCtx();
    if (!ctx) return;
    const t = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(freq, t);
    osc.frequency.exponentialRampToValueAtTime(48, t + 0.032);
    gain.gain.setValueAtTime(vol, t);
    gain.gain.exponentialRampToValueAtTime(0.001, t + 0.036);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t);
    osc.stop(t + 0.04);
  }

  function sfxRelease() {
    sfxThock(240, 0.032);
  }

  function sfxDoubleThock() {
    sfxThock(190, 0.09);
    setTimeout(() => sfxThock(250, 0.08), 55);
  }

  function sfxTick(isFine = false) {
    const ctx = getAudioCtx();
    if (!ctx) return;
    const t = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(isFine ? 520 : 340, t);
    gain.gain.setValueAtTime(0.028, t);
    gain.gain.exponentialRampToValueAtTime(0.001, t + 0.016);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t);
    osc.stop(t + 0.02);
  }

  function vibrate(ms = 10) {
    if (navigator.vibrate) {
      try {
        navigator.vibrate(ms);
      } catch {}
    }
  }

  /* ========================================================================
     2. AUTH, PAIRING DIALOG & API FETCH
     ======================================================================== */
  function isValidWsSubprotocolToken(token) {
    return /^[A-Za-z0-9._~-]+$/.test(token);
  }

  function bootstrapTokenFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const urlToken = params.get("token");
    if (urlToken && urlToken.trim()) {
      localStorage.setItem(TOKEN_STORAGE_KEY, urlToken.trim());
      params.delete("token");
      const clean = params.toString();
      const nextUrl = `${window.location.pathname}${clean ? `?${clean}` : ""}${window.location.hash}`;
      window.history.replaceState({}, "", nextUrl);
    }
  }

  function getAuthToken() {
    return (localStorage.getItem(TOKEN_STORAGE_KEY) || "").trim();
  }

  function isAuthModalOpen() {
    const dialog = document.getElementById("auth-modal");
    return Boolean(dialog && dialog.open);
  }

  function openAuthModal() {
    const dialog = document.getElementById("auth-modal");
    const input = document.getElementById("token-input");
    if (!dialog) return;
    if (input) input.value = getAuthToken();
    if (!dialog.open) {
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open", "");
    }
    input?.focus();
  }

  function closeAuthModal() {
    const dialog = document.getElementById("auth-modal");
    if (dialog && dialog.open) {
      if (typeof dialog.close === "function") dialog.close();
      else dialog.removeAttribute("open");
    }
  }

  function savePairingToken() {
    const input = document.getElementById("token-input");
    const token = (input?.value || "").trim();
    if (!token) {
      showToast("Token cannot be empty", true);
      return;
    }
    if (!isValidWsSubprotocolToken(token)) {
      showToast("Invalid token characters", true);
      return;
    }
    localStorage.setItem(TOKEN_STORAGE_KEY, token);
    closeAuthModal();
    loadConfigAndConnect();
  }

  async function apiFetch(url, options = {}) {
    const token = getAuthToken();
    const headers = {
      "X-PocketDeck-Client": "1",
      ...(options.headers || {}),
    };
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(url, { ...options, headers });
    if (res.status === 401) {
      openAuthModal();
      throw new Error("Unauthorized");
    }
    return res;
  }

  function showToast(msg, isErr = false) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.toggle("err", isErr);
    el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2000);
  }

  function safeIconName(name, fallback = "zap") {
    if (typeof name === "string" && /^[a-z0-9-]+$/.test(name)) return name;
    return fallback;
  }

  function setLucideIcon(container, iconName) {
    if (!container) return;
    const target = safeIconName(iconName);
    if (container.dataset.icon === target && container.firstElementChild) return;
    container.dataset.icon = target;
    container.innerHTML = "";
    const i = document.createElement("i");
    i.setAttribute("data-lucide", target);
    container.appendChild(i);
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons({ nodes: [container] });
    }
  }

  /* ========================================================================
     3. TELEMETRY DRAWER & CLOCK
     ======================================================================== */
  function toFiniteNumber(val) {
    if (typeof val === "number" && Number.isFinite(val)) return val;
    if (typeof val === "string" && val.trim() !== "") {
      const parsed = Number(val);
      if (Number.isFinite(parsed)) return parsed;
    }
    return null;
  }

  function applyTelemetryState(tel) {
    if (!tel) return;
    const cpuVal = toFiniteNumber(tel.cpu_percent ?? tel.cpu ?? tel.cpu_pct);
    if (cpuVal !== null) {
      const cpuStat = document.getElementById("cpu-stat");
      const cpuBar = document.getElementById("cpu-bar-fill");
      if (cpuStat) cpuStat.textContent = `${Math.round(cpuVal)}%`;
      if (cpuBar) cpuBar.style.width = `${Math.min(100, Math.max(0, cpuVal))}%`;
    }
    const ramVal = toFiniteNumber(tel.ram_percent ?? tel.ram ?? tel.memory ?? tel.mem);
    if (ramVal !== null) {
      const ramStat = document.getElementById("ram-stat");
      const ramBar = document.getElementById("ram-bar-fill");
      if (ramStat) ramStat.textContent = `${Math.round(ramVal)}%`;
      if (ramBar) ramBar.style.width = `${Math.min(100, Math.max(0, ramVal))}%`;
    }
  }

  function applyStatePayload(stateData) {
    if (!stateData || typeof stateData !== "object") return;
    if (stateData.audio) applyAudioState(stateData.audio);
    if (stateData.media) applyMediaState(stateData.media);
    if (stateData.telemetry) applyTelemetryState(stateData.telemetry);
    if (stateData.context) applyContextState(stateData.context);
    if (stateData.language) applyLanguageState(stateData.language);
  }

  async function refreshStateFromServer() {
    try {
      const res = await apiFetch("/api/state");
      if (!res.ok) return;
      const stateData = await res.json().catch(() => null);
      applyStatePayload(stateData);
    } catch {}
  }

  function setTelemetryDrawerOpen(open) {
    const drawer = document.getElementById("telemetry-drawer");
    const btn = document.getElementById("btn-telemetry");
    const backdrop = document.getElementById("drawer-backdrop");
    if (!drawer) return;
    drawer.classList.toggle("open", open);
    drawer.setAttribute("aria-hidden", open ? "false" : "true");
    btn?.setAttribute("aria-expanded", open ? "true" : "false");
    backdrop?.classList.toggle("is-open", open);

    if (open) {
      refreshStateFromServer();
      if (!statePollTimer) {
        statePollTimer = setInterval(refreshStateFromServer, STATE_POLL_MS);
      }
    } else if (statePollTimer) {
      clearInterval(statePollTimer);
      statePollTimer = null;
    }
  }

  function toggleTelemetryDrawer() {
    const drawer = document.getElementById("telemetry-drawer");
    const next = !drawer?.classList.contains("open");
    sfxThock(next ? 200 : 155, 0.055);
    setTelemetryDrawerOpen(next);
  }

  function updateClock() {
    const d = new Date();
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    const ss = String(d.getSeconds()).padStart(2, "0");
    const clockEl = document.getElementById("clock");
    if (clockEl) clockEl.textContent = `${hh}:${mm}:${ss}`;
    const mini = document.getElementById("telemetry-cpu-mini");
    if (mini) mini.textContent = `${hh}:${mm}`;
  }

  /* ========================================================================
     4. 4x3 KEYCAPS + ICON COLOR + TAP/HOLD (320ms)
     ======================================================================== */
  function safeCssColor(val) {
    if (typeof val !== "string") return "";
    const trimmed = val.trim();
    if (/^#[0-9a-fA-F]{3,8}$/.test(trimmed)) return trimmed;
    if (/^(rgb|rgba|hsl|hsla)\([0-9a-zA-Z%,.\s/]+\)$/.test(trimmed)) return trimmed;
    if (/^[a-zA-Z]{2,24}$/.test(trimmed)) return trimmed;
    return "";
  }

  function applyKeycapColor(el, btnData) {
    const color = safeCssColor(btnData?.color || "");
    if (color) {
      el.style.setProperty("--key-color", color);
      el.dataset.keyColor = color;
    } else {
      el.style.removeProperty("--key-color");
      delete el.dataset.keyColor;
    }
  }

  function buildPhysicalKeycaps() {
    const deck = document.getElementById("grid");
    if (!deck) return;
    deck.innerHTML = "";
    keycapEls.length = 0;

    for (let idx = 0; idx < GRID_SLOTS; idx++) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "keycap";
      btn.dataset.slot = String(idx);

      const dot = document.createElement("span");
      dot.className = "key-dot";

      const oled = document.createElement("div");
      oled.className = "key-oled";

      const iconWrap = document.createElement("span");
      iconWrap.className = "key-icon";

      const labelEl = document.createElement("span");
      labelEl.className = "key-label";

      const subEl = document.createElement("span");
      subEl.className = "key-sub";

      oled.append(iconWrap, labelEl, subEl);

      const progress = document.createElement("span");
      progress.className = "hold-progress";

      btn.append(dot, oled, progress);
      attachDualActionHandlers(btn, idx);
      deck.appendChild(btn);
      keycapEls.push(btn);
    }
  }

  function getActiveButtons() {
    if (
      activeProfileKey &&
      activeProfileKey !== "default" &&
      deckConfig.profiles &&
      deckConfig.profiles[activeProfileKey]
    ) {
      return deckConfig.profiles[activeProfileKey].buttons || [];
    }
    return deckConfig.buttons || [];
  }

  function paintKeycapSlot(idx, btnData) {
    const el = keycapEls[idx];
    if (!el) return;
    currentSlotButtons[idx] = btnData || null;

    const iconWrap = el.querySelector(".key-icon");
    const labelEl = el.querySelector(".key-label");
    const subEl = el.querySelector(".key-sub");

    if (!btnData) {
      el.classList.add("is-empty");
      el.classList.remove("has-hold");
      el.dataset.holdSafety = "false";
      applyKeycapColor(el, null);
      if (iconWrap) {
        iconWrap.dataset.icon = "";
        iconWrap.innerHTML = "";
      }
      if (labelEl) labelEl.textContent = "";
      if (subEl) subEl.textContent = "";
      return;
    }

    el.classList.remove("is-empty");
    const hasHold = Boolean(btnData.hold_label || btnData.hold_type);
    el.classList.toggle("has-hold", hasHold);
    el.dataset.holdSafety = btnData.hold_only ? "true" : "false";
    applyKeycapColor(el, btnData);

    setLucideIcon(iconWrap, btnData.icon || "zap");
    if (labelEl) labelEl.textContent = btnData.label || "";
    if (subEl) {
      subEl.textContent = btnData.hold_label
        ? `HOLD · ${btnData.hold_label}`
        : btnData.sublabel || "";
    }
  }

  function renderProfileOLED(animate = true) {
    const buttons = getActiveButtons();
    const tabs = document.querySelectorAll("#deck-tabs .deck-tab");
    tabs.forEach((t) => t.classList.toggle("active", t.dataset.profile === activeProfileKey));

    if (!animate) {
      for (let i = 0; i < GRID_SLOTS; i++) paintKeycapSlot(i, buttons[i] || null);
      return;
    }

    keycapEls.forEach((btn) => btn.querySelector(".key-oled")?.classList.add("is-swapping"));
    setTimeout(() => {
      for (let i = 0; i < GRID_SLOTS; i++) paintKeycapSlot(i, buttons[i] || null);
      keycapEls.forEach((btn) => btn.querySelector(".key-oled")?.classList.remove("is-swapping"));
    }, 120);
  }

  function attachDualActionHandlers(btn, slotIdx) {
    let holdTimer = null;
    let holdFired = false;
    let isDown = false;

    btn.addEventListener("pointerdown", (e) => {
      const keyData = currentSlotButtons[slotIdx];
      if (!keyData) return;
      e.preventDefault();
      isDown = true;
      holdFired = false;

      btn.classList.add("is-pressed");
      sfxThock(165, 0.09);
      vibrate(10);

      if (keyData.hold_type || keyData.hold_label) {
        btn.classList.add("is-holding");
        holdTimer = setTimeout(() => {
          if (!isDown) return;
          holdFired = true;
          btn.classList.remove("is-holding");
          sfxDoubleThock();
          vibrate(18);
          trigger(keyData.id, keyData.hold_label || keyData.label, btn, "hold");
        }, HOLD_DURATION_MS);
      }
    });

    const endPress = (cancelled = false) => {
      if (!isDown) return;
      isDown = false;
      clearTimeout(holdTimer);
      btn.classList.remove("is-pressed", "is-holding");

      if (cancelled || holdFired) return;
      sfxRelease();

      const keyData = currentSlotButtons[slotIdx];
      if (!keyData) return;
      if (keyData.hold_only) {
        showToast(`Hold ${keyData.label} to confirm`);
        return;
      }
      trigger(keyData.id, keyData.label, btn, "tap");
    };

    btn.addEventListener("pointerup", () => endPress(false));
    btn.addEventListener("pointerleave", () => endPress(true));
    btn.addEventListener("pointercancel", () => endPress(true));
  }

  function flashTileAck(el, ok) {
    if (!el) return;
    const cls = ok ? "is-ack" : "is-ack-err";
    el.classList.add(cls);
    setTimeout(() => el.classList.remove(cls), 180);
  }

  async function trigger(id, label, el = null, mode = "tap") {
    try {
      const url = `/api/trigger/${encodeURIComponent(id)}?mode=${encodeURIComponent(mode)}`;
      const res = await apiFetch(url, { method: "POST" });
      if (res.status === 501) {
        const err = await res.json().catch(() => ({}));
        flashTileAck(el, false);
        showToast(err.detail || `${label} unsupported on this platform`, true);
        return null;
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        flashTileAck(el, false);
        showToast(err.detail || `${label} failed`, true);
        return null;
      }
      flashTileAck(el, true);
      return await res.json().catch(() => ({}));
    } catch (err) {
      if (err?.message !== "Unauthorized") {
        flashTileAck(el, false);
        showToast(`${label} error`, true);
      }
      return null;
    }
  }

  /* ========================================================================
     5. PROFILES, CONTEXT & HARDWARE STATE (UNIFIED: ON = GREEN, OFF = RED)
     ======================================================================== */
  function rebuildDeckTabs() {
    const nav = document.getElementById("deck-tabs");
    if (!nav) return;
    nav.innerHTML = "";

    const entries = [["default", "Default"]];
    if (deckConfig.profiles) {
      for (const [k, v] of Object.entries(deckConfig.profiles)) {
        entries.push([k, v.label || k]);
      }
    }

    for (const [key, label] of entries) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "deck-tab";
      btn.dataset.profile = key;
      btn.textContent = label;
      btn.classList.toggle("active", key === activeProfileKey);
      btn.addEventListener("click", () => selectProfile(key));
      nav.appendChild(btn);
    }
  }

  async function selectProfile(profileKey) {
    if (profileKey === activeProfileKey && contextMode === "manual") return;
    sfxThock(210, 0.06);
    activeProfileKey = profileKey;
    renderProfileOLED(true);
    try {
      await apiFetch(`/api/context/profile/${encodeURIComponent(profileKey)}`, { method: "POST" });
    } catch {}
  }

  async function toggleProfilePin() {
    const next = contextMode === "auto" ? activeProfileKey : "auto";
    sfxThock(185, 0.06);
    try {
      const res = await apiFetch(`/api/context/profile/${encodeURIComponent(next)}`, {
        method: "POST",
      });
      if (res.ok) {
        const data = await res.json();
        if (data.context) applyContextState(data.context);
      }
    } catch {}
  }

  function syncProfilePinIcon(isPinned) {
    setLucideIcon(
      document.getElementById("profile-icon-wrap"),
      isPinned ? "pin" : "pin-off"
    );
  }

  function applyContextState(ctx) {
    if (!ctx) return;
    contextMode = ctx.mode || "auto";
    const pill = document.getElementById("profile-pill");
    const label = document.getElementById("profile-label");
    const isAuto = contextMode === "auto";
    if (pill && label) {
      pill.classList.toggle("is-active", isAuto);
      pill.classList.toggle("is-pinned", !isAuto);
      label.textContent = isAuto ? "AUTO" : "PINNED";
    }
    syncProfilePinIcon(!isAuto);
    const appEl = document.getElementById("active-app-name");
    if (appEl) {
      const focusSource = ctx.title || ctx.process || "DESKTOP";
      appEl.textContent = String(focusSource).toUpperCase();
    }
    if (ctx.active_profile && ctx.active_profile !== activeProfileKey) {
      activeProfileKey = ctx.active_profile;
      renderProfileOLED(true);
    }
  }

  function setControlSupported(el, supported, reason) {
    if (!el) return;
    el.classList.toggle("control-unsupported", !supported);
    el.setAttribute("aria-disabled", supported ? "false" : "true");
    if (!supported && reason) el.title = reason;
  }

  /* Audio mute: ON (unmuted/live) = GREEN ("LIVE"), OFF (muted) = RED ("MUTED") */
  function syncMuteVisual(muted) {
    const isNowMuted = Boolean(muted);
    const isNowOn = !isNowMuted;
    const muteBtn = document.getElementById("btn-mute");
    const muteLbl = document.getElementById("mute-label");
    muteBtn?.classList.toggle("is-on", isNowOn);
    muteBtn?.classList.toggle("is-off", isNowMuted);
    muteBtn?.classList.toggle("muted-state", isNowMuted);
    setLucideIcon(document.getElementById("mute-icon-wrap"), isNowOn ? "volume-2" : "volume-x");
    if (muteLbl) muteLbl.textContent = isNowOn ? "LIVE" : "MUTED";
  }

  /* Media state: ON = GREEN ("LIVE" + play icon), OFF = RED ("MUTED" + pause icon) */
  function syncStreamButtonVisual(live) {
    isStreamLive = Boolean(live);
    const btn = document.getElementById("btn-play");
    const lbl = document.getElementById("play-label");
    if (!btn) return;
    btn.classList.toggle("is-on", isStreamLive);
    btn.classList.toggle("is-off", !isStreamLive);
    setLucideIcon(document.getElementById("play-icon-wrap"), isStreamLive ? "play" : "pause");
    if (lbl) lbl.textContent = isStreamLive ? "PLAYING" : "PAUSED";
  }

  function setFaderUI(pct, muted = false) {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    currentVolume = clamped;
    isMuted = Boolean(muted);
    const fill = document.getElementById("fader-fill");
    const val = document.getElementById("fader-val");
    const track = document.getElementById("fader-track");
    if (fill) fill.style.height = `${isMuted ? 0 : clamped}%`;
    if (val) val.textContent = isMuted ? "MUTED" : `${clamped}%`;
    if (track) {
      track.setAttribute("aria-valuenow", String(isMuted ? 0 : clamped));
      track.classList.toggle("muted-state", isMuted);
    }
    syncMuteVisual(isMuted);
    return clamped;
  }

  function applyAudioState(aud) {
    if (!aud) return;
    const supported = aud.supported !== false;
    audioSupported = supported;
    const reason = aud.reason || "Audio control unavailable on this platform";

    const faderTrack = document.getElementById("fader-track");
    const micBtn = document.getElementById("btn-mic");
    const outBtn = document.getElementById("btn-output");
    const muteBtn = document.getElementById("btn-mute");

    setControlSupported(faderTrack, supported, reason);
    setControlSupported(micBtn, supported, reason);
    setControlSupported(outBtn, supported, reason);
    setControlSupported(muteBtn, supported, reason);

    if (!supported) {
      const fill = document.getElementById("fader-fill");
      const val = document.getElementById("fader-val");
      const muteLbl = document.getElementById("mute-label");
      if (fill) fill.style.height = "0%";
      if (val) val.textContent = "N/A";
      if (muteLbl) muteLbl.textContent = "N/A";
      faderTrack?.classList.remove("muted-state");
      muteBtn?.classList.remove("is-on", "is-off");
      micBtn?.classList.remove("is-on", "is-off", "is-active");
      return;
    }

    const muted = Boolean(aud.muted);
    if (typeof aud.volume === "number" && !isDraggingFader) {
      setFaderUI(aud.volume, muted);
    } else {
      setFaderUI(currentVolume, muted);
    }

    const micLive = aud.mic_muted === false;
    if (micBtn) {
      micBtn.classList.toggle("is-on", micLive);
      micBtn.classList.toggle("is-off", !micLive);
      setLucideIcon(document.getElementById("mic-icon-wrap"), micLive ? "mic" : "mic-off");
      const badge = document.getElementById("mic-badge-text");
      if (badge) badge.textContent = micLive ? "LIVE" : "MUTED";
    }

    if (aud.output_device) {
      const outName = document.getElementById("output-name");
      if (outName) outName.textContent = String(aud.output_device).toUpperCase();
      outBtn?.classList.add("is-active");
    }
  }

  function extractStreamLiveFromMedia(med) {
    if (!med || typeof med !== "object") return null;
    if (typeof med.is_playing === "boolean") return med.is_playing;
    if (typeof med.playing === "boolean") return med.playing;
    if (typeof med.status === "string") {
      const s = med.status.trim().toLowerCase();
      if (s === "playing" || s === "live" || s === "on") return true;
      if (s === "paused" || s === "stopped" || s === "muted" || s === "off") return false;
    }
    if (typeof med.live === "boolean") return med.live;
    if (typeof med.muted === "boolean") return !med.muted;
    return null;
  }

  function applyMediaState(med) {
    if (!med) return;
    const playBtn = document.getElementById("btn-play");
    mediaSupported = med.supported !== false;
    mediaHasSession = med.has_session !== false;

    const activeControl = mediaSupported && mediaHasSession;
    const disabledReason = !mediaSupported
      ? med.reason || "Media control unavailable on this platform"
      : "No active media session";

    setControlSupported(playBtn, activeControl, disabledReason);
    if (!mediaSupported) {
      const lbl = document.getElementById("play-label");
      playBtn?.classList.remove("is-on", "is-off");
      if (lbl) lbl.textContent = "N/A";
      return;
    }
    if (activeControl && playBtn) {
      playBtn.title = "Media Status (Click to Toggle)";
    }

    const resolved = extractStreamLiveFromMedia(med);
    if (resolved === null) return;
    lastServerIsPlaying = resolved;

    if (mediaExpectedLive !== null && Date.now() < mediaLockUntil) {
      if (resolved === mediaExpectedLive) {
        mediaExpectedLive = null;
        mediaLockUntil = 0;
        if (mediaLockTimer) { clearTimeout(mediaLockTimer); mediaLockTimer = null; }
        syncStreamButtonVisual(resolved);
      }
      return;
    }

    mediaExpectedLive = null;
    mediaLockUntil = 0;
    if (mediaLockTimer) { clearTimeout(mediaLockTimer); mediaLockTimer = null; }
    syncStreamButtonVisual(resolved);
  }

  function applyLanguageState(lang) {
    if (!lang) return;
    const btn = document.getElementById("btn-lang");
    const supported = lang.supported !== false;
    setControlSupported(btn, supported, lang.reason || "Keyboard layout unavailable");
    if (lang.current) {
      const code = String(lang.current).trim().toUpperCase();
      if (btn) btn.classList.add("is-active");
      const badge = document.getElementById("lang-badge");
      if (badge) badge.textContent = code;
    }
  }

  /* ========================================================================
     6. STUDIO VERTICAL VOLUME FADER (FINE-SCRUB + SINGLE-FLIGHT THROTTLE)
     ======================================================================== */
  function setupVerticalFader() {
    const track = document.getElementById("fader-track");
    if (!track) return;

    let pendingVol = null;
    let inFlight = false;
    let throttleTimer = null;
    let lastSentVol = null;

    async function flushVolume() {
      if (inFlight || pendingVol === null) return;
      const target = pendingVol;
      pendingVol = null;
      if (target === lastSentVol) return;
      inFlight = true;
      lastSentVol = target;
      try {
        await apiFetch(`/api/volume/${encodeURIComponent(target)}`, { method: "POST" });
      } catch {
      } finally {
        inFlight = false;
        if (pendingVol !== null && pendingVol !== lastSentVol) {
          scheduleVolumeSend(pendingVol);
        }
      }
    }

    function scheduleVolumeSend(vol) {
      pendingVol = Math.max(0, Math.min(100, Math.round(vol)));
      if (throttleTimer) return;
      throttleTimer = setTimeout(() => {
        throttleTimer = null;
        flushVolume();
      }, VOLUME_THROTTLE_MS);
    }

    let startX = 0;
    let lastY = 0;
    let fineMode = false;
    let floatVol = currentVolume;
    let lastTickInt = currentVolume;

    track.addEventListener("pointerdown", (e) => {
      if (!audioSupported) return;
      track.setPointerCapture(e.pointerId);
      isDraggingFader = true;
      startX = e.clientX;
      lastY = e.clientY;
      fineMode = false;
      track.classList.add("is-dragging");

      const rect = track.getBoundingClientRect();
      const ratio = 1 - Math.min(1, Math.max(0, (e.clientY - rect.top) / rect.height));
      floatVol = Math.round(ratio * 100);
      lastTickInt = floatVol;
      const pct = setFaderUI(floatVol, false);
      scheduleVolumeSend(pct);
    });

    track.addEventListener("pointermove", (e) => {
      if (!isDraggingFader || !audioSupported) return;
      const rect = track.getBoundingClientRect();
      const dx = Math.abs(e.clientX - startX);
      const nowFine = dx > 26;
      if (nowFine !== fineMode) {
        fineMode = nowFine;
        track.classList.toggle("is-fine", fineMode);
        vibrate(8);
      }
      const dy = lastY - e.clientY;
      lastY = e.clientY;
      const sensitivity = fineMode ? 0.25 : 1.0;
      floatVol = Math.min(100, Math.max(0, floatVol + (dy / rect.height) * 100 * sensitivity));
      const rounded = setFaderUI(floatVol, false);
      const step = fineMode ? 1 : 5;
      if (Math.abs(rounded - lastTickInt) >= step) {
        lastTickInt = rounded;
        sfxTick(fineMode);
        vibrate(5);
      }
      scheduleVolumeSend(rounded);
    });

    const endDrag = (e) => {
      if (!isDraggingFader) return;
      isDraggingFader = false;
      fineMode = false;
      track.classList.remove("is-dragging", "is-fine");
      try {
        track.releasePointerCapture(e.pointerId);
      } catch {}
      const finalVol = setFaderUI(floatVol, false);
      pendingVol = finalVol;
      if (throttleTimer) {
        clearTimeout(throttleTimer);
        throttleTimer = null;
      }
      flushVolume();
    };

    track.addEventListener("pointerup", endDrag);
    track.addEventListener("pointercancel", endDrag);

    track.addEventListener(
      "wheel",
      (e) => {
        if (!audioSupported) return;
        e.preventDefault();
        const next = setFaderUI(currentVolume + (e.deltaY < 0 ? 4 : -4), false);
        sfxTick(false);
        scheduleVolumeSend(next);
      },
      { passive: false }
    );

    track.addEventListener("keydown", (e) => {
      if (!audioSupported) return;
      let next = null;
      if (e.key === "ArrowUp" || e.key === "ArrowRight") next = currentVolume + 5;
      else if (e.key === "ArrowDown" || e.key === "ArrowLeft") next = currentVolume - 5;
      else if (e.key === "PageUp") next = currentVolume + 10;
      else if (e.key === "PageDown") next = currentVolume - 10;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = 100;
      if (next !== null) {
        e.preventDefault();
        const clamped = setFaderUI(next, false);
        sfxTick(false);
        scheduleVolumeSend(clamped);
      }
    });
  }

  /* ========================================================================
     7. WEBSOCKET CONNECTION
     ======================================================================== */
  function connectWebSocket() {
    const token = getAuthToken();
    if (!token) {
      openAuthModal();
      return;
    }
    const beacon = document.getElementById("live-beacon");
    if (!isValidWsSubprotocolToken(token)) {
      beacon?.classList.add("offline");
      showToast("Invalid pairing token format", true);
      openAuthModal();
      return;
    }

    if (wsReconnectTimer) {
      clearTimeout(wsReconnectTimer);
      wsReconnectTimer = null;
    }

    if (wsInstance) {
      const prevWs = wsInstance;
      wsInstance = null;
      prevWs.onopen = null;
      prevWs.onmessage = null;
      prevWs.onclose = null;
      prevWs.onerror = null;
      try {
        prevWs.close();
      } catch {}
    }

    const proto = location.protocol === "https:" ? "wss" : "ws";
    let ws;
    try {
      ws = new WebSocket(`${proto}://${location.host}/ws`, [
        "pocket-deck",
        `pocket-deck.token.${token}`,
      ]);
    } catch {
      beacon?.classList.add("offline");
      return;
    }
    wsInstance = ws;

    ws.onopen = () => {
      if (ws !== wsInstance) return;
      beacon?.classList.remove("offline");
      wsReconnectDelay = WS_BACKOFF_MIN_MS;
    };

    ws.onmessage = (ev) => {
      if (ws !== wsInstance) return;
      let msg;
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg && msg.type === "state" && msg.data) {
        applyStatePayload(msg.data);
      }
    };

    ws.onclose = (ev) => {
      if (ws !== wsInstance) return;
      wsInstance = null;
      beacon?.classList.add("offline");
      if (ev.code === 4401 || ev.code === 1008) {
        openAuthModal();
        return;
      }
      const delay = wsReconnectDelay;
      wsReconnectDelay = Math.min(WS_BACKOFF_MAX_MS, wsReconnectDelay * 2);
      wsReconnectTimer = setTimeout(connectWebSocket, delay);
    };
  }

  /* ========================================================================
     8. STATIC BINDINGS, SHORTCUTS & INIT
     ======================================================================== */
  function setupBindings() {
    document.getElementById("profile-pill")?.addEventListener("click", toggleProfilePin);
    document.getElementById("btn-telemetry")?.addEventListener("click", toggleTelemetryDrawer);
    document.getElementById("drawer-backdrop")?.addEventListener("click", () => setTelemetryDrawerOpen(false));
    document.getElementById("btn-auth")?.addEventListener("click", openAuthModal);
    document.getElementById("btn-auth-cancel")?.addEventListener("click", closeAuthModal);
    document.getElementById("btn-auth-submit")?.addEventListener("click", savePairingToken);

    document.getElementById("token-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") savePairingToken();
    });

    document.getElementById("btn-fullscreen")?.addEventListener("click", () => {
      if (!document.fullscreenElement) document.documentElement.requestFullscreen?.().catch(() => {});
      else document.exitFullscreen?.().catch(() => {});
    });

    document.getElementById("btn-mic")?.addEventListener("click", async () => {
      if (!audioSupported) return;
      sfxThock(175, 0.08);
      vibrate(10);
      try {
        const res = await apiFetch("/api/audio/mic-mute", { method: "POST" });
        if (res.ok) {
          const data = await res.json();
          if (data.audio) applyAudioState(data.audio);
        }
      } catch {}
    });

    document.getElementById("btn-output")?.addEventListener("click", async () => {
      if (!audioSupported) return;
      sfxThock(190, 0.07);
      vibrate(10);
      try {
        const res = await apiFetch("/api/audio/switch-output", { method: "POST" });
        if (res.ok) {
          const data = await res.json();
          if (data.audio) applyAudioState(data.audio);
        }
      } catch {}
    });

    document.getElementById("btn-lang")?.addEventListener("click", async () => {
      sfxThock(200, 0.07);
      vibrate(10);
      try {
        const res = await apiFetch("/api/language/cycle", { method: "POST" });
        if (res.ok) {
          const data = await res.json();
          if (data.language) applyLanguageState(data.language);
        }
      } catch {}
    });

    document.getElementById("btn-mute")?.addEventListener("click", async () => {
      if (!audioSupported) return;
      sfxThock(160, 0.08);
      vibrate(10);
      const payload = await trigger("vol_mute", "Mute", document.getElementById("btn-mute"));
      if (payload?.audio) applyAudioState(payload.audio);
    });

    document.getElementById("btn-play")?.addEventListener("click", async () => {
      if (!mediaSupported || !mediaHasSession || mediaToggleInFlight) return;
      sfxThock(185, 0.08);
      vibrate(10);

      const btn = document.getElementById("btn-play");
      const prevLive = isStreamLive;
      const expectedNext = !prevLive;

      mediaToggleInFlight = true;
      mediaExpectedLive = expectedNext;
      mediaLockUntil = Date.now() + MEDIA_SYNC_LOCK_MS;
      if (mediaLockTimer) clearTimeout(mediaLockTimer);
      mediaLockTimer = setTimeout(() => {
        mediaLockTimer = null;
        mediaExpectedLive = null;
        mediaLockUntil = 0;
        if (lastServerIsPlaying !== null && mediaSupported) {
          syncStreamButtonVisual(lastServerIsPlaying);
        }
      }, MEDIA_SYNC_LOCK_MS);
      syncStreamButtonVisual(expectedNext);

      try {
        const payload = await trigger("media_play", expectedNext ? "Play" : "Pause", btn);
        if (payload === null) {
          mediaExpectedLive = null;
          mediaLockUntil = 0;
          if (mediaLockTimer) { clearTimeout(mediaLockTimer); mediaLockTimer = null; }
          syncStreamButtonVisual(prevLive);
          return;
        }
        if (payload.media) {
          const backendLive = extractStreamLiveFromMedia(payload.media);
          if (backendLive !== null) lastServerIsPlaying = backendLive;
          if (backendLive === expectedNext) {
            mediaExpectedLive = null;
            mediaLockUntil = 0;
            if (mediaLockTimer) { clearTimeout(mediaLockTimer); mediaLockTimer = null; }
          }
        }
      } finally {
        mediaToggleInFlight = false;
      }
    });

    window.addEventListener("keydown", (e) => {
      if (isAuthModalOpen()) return;
      if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;

      if (e.key === "t" || e.key === "T") {
        toggleTelemetryDrawer();
      } else if (e.key >= "1" && e.key <= "9") {
        const tabs = Array.from(document.querySelectorAll("#deck-tabs .deck-tab"));
        const target = tabs[Number(e.key) - 1];
        if (target?.dataset.profile) selectProfile(target.dataset.profile);
      }
    });
  }

  async function loadConfigAndConnect() {
    try {
      const res = await apiFetch("/api/config");
      if (res.ok) {
        deckConfig = await res.json();
        rebuildDeckTabs();
        renderProfileOLED(false);
      }
      connectWebSocket();
    } catch {}
  }

  function enableKeepAwake() {
    let wakeLockSentinel = null;
    let fallbackVideo = null;
    let fallbackAudioCtx = null;
    let fallbackTimer = null;
    let fallbackActive = false;

    const requestNativeLock = async () => {
      if (!("wakeLock" in navigator) || !navigator.wakeLock?.request) return false;
      if (wakeLockSentinel && !wakeLockSentinel.released) return true;
      try {
        wakeLockSentinel = await navigator.wakeLock.request("screen");
        wakeLockSentinel.addEventListener("release", () => {
          wakeLockSentinel = null;
        });
        return true;
      } catch {
        return false;
      }
    };

    const startMediaFallback = async () => {
      if (fallbackActive && fallbackVideo && !fallbackVideo.paused) return true;
      try {
        if (!fallbackVideo) {
          const canvas = document.createElement("canvas");
          canvas.width = 16;
          canvas.height = 16;
          const ctx = canvas.getContext("2d");
          let tick = 0;
          if (ctx) {
            ctx.fillStyle = "#000000";
            ctx.fillRect(0, 0, 16, 16);
            fallbackTimer = setInterval(() => {
              tick = (tick + 1) % 2;
              ctx.fillStyle = tick ? "#010101" : "#000000";
              ctx.fillRect(0, 0, 16, 16);
            }, 1000);
          }

          const stream = canvas.captureStream(1);
          const AudioCtx = window.AudioContext || window.webkitAudioContext;
          if (AudioCtx) {
            fallbackAudioCtx = new AudioCtx();
            if (fallbackAudioCtx.state === "suspended") {
              await fallbackAudioCtx.resume();
            }
            const osc = fallbackAudioCtx.createOscillator();
            const gain = fallbackAudioCtx.createGain();
            gain.gain.value = 0.0001;
            const dest = fallbackAudioCtx.createMediaStreamDestination();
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
          video.setAttribute("aria-hidden", "true");
          video.style.position = "fixed";
          video.style.bottom = "0";
          video.style.right = "0";
          video.style.width = "2px";
          video.style.height = "2px";
          video.style.opacity = "0.01";
          video.style.pointerEvents = "none";
          video.srcObject = stream;
          document.body.appendChild(video);
          fallbackVideo = video;
        } else if (fallbackAudioCtx && fallbackAudioCtx.state === "suspended") {
          await fallbackAudioCtx.resume();
        }

        await fallbackVideo.play();
        fallbackActive = true;
        return true;
      } catch {
        return false;
      }
    };

    const ensureAwake = async () => {
      if (document.visibilityState !== "visible") return;
      if (await requestNativeLock()) return;
      await startMediaFallback();
    };

    requestNativeLock();
    document.addEventListener("pointerdown", ensureAwake, { passive: true });
    document.addEventListener("touchend", ensureAwake, { passive: true });
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        ensureAwake();
      }
    });
    window.addEventListener("beforeunload", () => {
      if (fallbackTimer) clearInterval(fallbackTimer);
    });
  }

  async function init() {
    bootstrapTokenFromUrl();
    syncMuteVisual(isMuted);
    syncStreamButtonVisual(isStreamLive);
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
    }
    buildPhysicalKeycaps();
    setupBindings();
    setupVerticalFader();
    updateClock();
    setInterval(updateClock, 1000);
    enableKeepAwake();
    await loadConfigAndConnect();
  }

  init();
})();