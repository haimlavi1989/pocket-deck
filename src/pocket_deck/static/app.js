(() => {
  "use strict";

  const TOKEN_STORAGE_KEY = "pocket_deck_token";
  const EQ_MODE_STORAGE_KEY = "pocket_deck_eq_mode";
  const GRID_SLOTS = 12;
  // 3-6-3 Hardware Bento layout: Row 1 (3 wide), Row 2 (6 compact), Row 3 (3 wide)
  const SLOT_SPANS = [2, 2, 2, 1, 1, 1, 1, 1, 1, 2, 2, 2];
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
  const currentSlotButtons = new Array(GRID_SLOTS).fill(null);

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
     2. DECORATIVE 3-MODE AUDIO VISUALIZER (SYNTHETIC ANIMATION, 30FPS CAP)
     ======================================================================== */
  const EQ_MODES = ["SKYLINE", "WAVE", "MATRIX", "OFF"];
  const EQ_COLS = 24;
  const EQ_BAND_WEIGHTS = [
    0.46, 0.56, 0.68, 0.78, 0.72, 0.92, 0.98, 1.0, 0.94, 0.8, 0.7, 0.84, 0.72, 0.8, 0.86, 0.66,
    0.56, 0.6, 0.52, 0.48, 0.54, 0.46, 0.38, 0.34,
  ];
  const EQ_BAND_PHASES = [
    0.0, 0.5, 1.1, 1.8, 0.4, 1.4, 2.2, 0.8, 1.6, 2.4, 0.3, 1.0, 1.9, 0.7, 1.5, 2.6, 0.5, 1.3, 2.1,
    0.9, 1.7, 2.5, 0.6, 1.4,
  ];
  const eqBarLevels = new Float32Array(EQ_COLS);
  const eqMatrixGlow = new Float32Array(EQ_COLS);
  let eqWaveAmp = 0;
  let eqMode = "SKYLINE";
  let eqRafId = null;
  let eqLastTime = 0;
  let eqGrooveTime = 0;

  function loadEqMode() {
    try {
      const saved = localStorage.getItem(EQ_MODE_STORAGE_KEY);
      if (saved && EQ_MODES.includes(saved)) return saved;
    } catch {}
    return "SKYLINE";
  }

  function syncEqPillUI() {
    const pill = document.getElementById("eq-label");
    const txt = document.getElementById("eq-mode-text");
    if (txt) txt.textContent = `VIS · ${eqMode}`;
    if (pill) pill.classList.toggle("is-off", eqMode === "OFF");
  }

  function cycleEqMode() {
    const nextMode = EQ_MODES[(EQ_MODES.indexOf(eqMode) + 1) % EQ_MODES.length];
    const canvas = document.getElementById("eq-canvas");
    sfxThock(195, 0.06);
    vibrate(8);
    if (canvas) canvas.classList.add("is-switching");
    setTimeout(() => {
      eqMode = nextMode;
      try {
        localStorage.setItem(EQ_MODE_STORAGE_KEY, eqMode);
      } catch {}
      syncEqPillUI();
      showToast(`Visualizer → ${eqMode}`);
      eqLastTime = 0;
      notifyEqStateChanged();
      if (canvas) canvas.classList.remove("is-switching");
    }, 90);
  }

  function isEqActive() {
    return Boolean(
      eqMode !== "OFF" &&
        audioSupported &&
        mediaSupported &&
        isStreamLive &&
        !isMuted &&
        currentVolume > 0 &&
        !document.hidden,
    );
  }

  function notifyEqStateChanged() {
    syncEqPillUI();
    if (!eqRafId && !document.hidden) {
      eqLastTime = 0;
      eqRafId = requestAnimationFrame(drawEqFrame);
    }
  }

  function stopEqLoop() {
    if (eqRafId) {
      cancelAnimationFrame(eqRafId);
      eqRafId = null;
      eqLastTime = 0;
    }
  }

  function getEqSpectrumGradient(ctx, w) {
    const grad = ctx.createLinearGradient(0, 0, w, 0);
    grad.addColorStop(0.0, "#22D3EE");
    grad.addColorStop(0.32, "#34D399");
    grad.addColorStop(0.55, "#38BDF8");
    grad.addColorStop(0.68, "#3B82F6");
    grad.addColorStop(0.82, "#6366F1");
    grad.addColorStop(0.92, "#8B5CF6");
    grad.addColorStop(1.0, "#7C3AED");
    return grad;
  }

  function drawEqQuietBaseline(ctx, w, h) {
    const padX = 8;
    const innerW = w - padX * 2;
    const gap = 2;
    const barW = Math.max(2, (innerW - gap * (EQ_COLS - 1)) / EQ_COLS);
    const y = h - 2;
    ctx.fillStyle = "rgba(148, 163, 184, 0.18)";
    for (let i = 0; i < EQ_COLS; i++) {
      ctx.fillRect(padX + i * (barW + gap), y, barW, 2);
    }
  }

  function drawEqSkyline(ctx, w, h, active, ceilingPx) {
    const padX = 8;
    const innerW = w - padX * 2;
    const gap = 2;
    const barW = Math.max(2, (innerW - gap * (EQ_COLS - 1)) / EQ_COLS);
    const spectrumGrad = getEqSpectrumGradient(ctx, w);
    const maxDrawH = Math.max(2, ceilingPx - 2);

    for (let i = 0; i < EQ_COLS; i++) {
      const pxH = Math.min(maxDrawH, Math.max(2, eqBarLevels[i] * h));
      const x = padX + i * (barW + gap);
      const y = h - pxH;

      if (active) {
        ctx.save();
        ctx.fillStyle = spectrumGrad;
        ctx.globalAlpha = 0.55 + 0.45 * Math.min(1, pxH / Math.max(12, ceilingPx));
        ctx.beginPath();
        if (ctx.roundRect) {
          ctx.roundRect(x, y, barW, pxH, [1.5, 1.5, 0.5, 0.5]);
        } else {
          ctx.rect(x, y, barW, pxH);
        }
        ctx.fill();
        ctx.restore();

        if (pxH > 6) {
          const normX = i / (EQ_COLS - 1);
          ctx.fillStyle =
            normX > 0.2 && normX < 0.46 ? "rgba(167, 243, 208, 0.92)" : "rgba(248, 250, 252, 0.55)";
          ctx.fillRect(x, y, barW, 1.5);
        }
      } else {
        ctx.fillStyle = "rgba(148, 163, 184, 0.18)";
        ctx.fillRect(x, y, barW, pxH);
      }
    }
  }

  function drawEqWave(ctx, w, h, active, ceilingPx) {
    const usableH = Math.max(4, ceilingPx - 3);
    const maxAmp = usableH * 0.48 * eqWaveAmp;
    const midY = h - Math.max(3, usableH * 0.5);
    const segs = 28;
    const spectrumGrad = getEqSpectrumGradient(ctx, w);

    const layers = [
      { alpha: active ? 0.28 : 0.1, freq: 3.2, speed: 0.85, shift: 1.4, width: 1.5 },
      { alpha: active ? 0.94 : 0.2, freq: 4.2, speed: 1.1, shift: 0.0, width: 2.1 },
    ];

    for (const layer of layers) {
      ctx.save();
      ctx.globalAlpha = layer.alpha;
      ctx.beginPath();
      ctx.strokeStyle = active ? spectrumGrad : "#94A3B8";
      ctx.lineWidth = layer.width;
      ctx.lineCap = "round";

      let prevX = 0;
      let prevY = midY;
      ctx.moveTo(prevX, prevY);
      for (let s = 1; s <= segs; s++) {
        const t = s / segs;
        const x = t * w;
        const env = Math.sin(t * Math.PI);
        const rawY =
          midY +
          Math.sin(t * Math.PI * layer.freq + eqGrooveTime * layer.speed + layer.shift) *
            Math.cos(t * Math.PI * 1.15 - eqGrooveTime * 0.45) *
            env *
            maxAmp;
        const y = Math.min(h - 2, Math.max(h - usableH, rawY));
        ctx.quadraticCurveTo(prevX, prevY, (prevX + x) * 0.5, (prevY + y) * 0.5);
        prevX = x;
        prevY = y;
      }
      ctx.lineTo(w, midY);
      ctx.stroke();
      ctx.restore();
    }
  }

  function drawEqMatrix(ctx, w, h, active, ceilingPx) {
    const padX = 8;
    const innerW = w - padX * 2;
    const dot = 2.5;
    const rowStep = 4.5;
    const maxDrawH = Math.max(3, ceilingPx - 2);
    const maxRows = Math.max(1, Math.floor(maxDrawH / rowStep));
    const colStep = (innerW - dot) / (EQ_COLS - 1);
    const spectrumGrad = getEqSpectrumGradient(ctx, w);

    for (let c = 0; c < EQ_COLS; c++) {
      const x = Math.round(padX + c * colStep);
      const litRows = Math.min(maxRows, Math.round((eqBarLevels[c] * h) / rowStep));
      const glowRows = Math.min(maxRows, Math.round((eqMatrixGlow[c] * h) / rowStep));

      for (let r = 0; r < maxRows; r++) {
        const y = Math.round(h - dot - r * rowStep);
        if (r < litRows) {
          ctx.save();
          ctx.fillStyle = active ? spectrumGrad : "rgba(148, 163, 184, 0.18)";
          ctx.globalAlpha = active ? 0.55 + 0.45 * ((r + 1) / Math.max(1, litRows)) : 0.18;
          ctx.fillRect(x, y, dot, dot);
          ctx.restore();
        } else if (r < glowRows && active) {
          ctx.fillStyle = "rgba(148, 163, 184, 0.25)";
          ctx.fillRect(x, y, dot, dot);
        } else if (r === 0) {
          ctx.fillStyle = "rgba(148, 163, 184, 0.18)";
          ctx.fillRect(x, y, dot, dot);
        }
      }
    }
  }

  function drawEqFrame(now) {
    eqRafId = null;
    if (document.hidden) return;
    if (eqLastTime && now - eqLastTime < 33) {
      eqRafId = requestAnimationFrame(drawEqFrame);
      return;
    }

    const dt = eqLastTime ? Math.min(0.05, (now - eqLastTime) / 1000) : 0.033;
    eqLastTime = now;

    const canvas = document.getElementById("eq-canvas");
    if (!canvas) return;
    const w = canvas.clientWidth;
    const h = canvas.clientHeight;
    if (!w || !h) return;

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const targetW = Math.round(w * dpr);
    const targetH = Math.round(h * dpr);
    if (canvas.width !== targetW || canvas.height !== targetH) {
      canvas.width = targetW;
      canvas.height = targetH;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const reducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
    const volNorm = Math.max(0, Math.min(1, currentVolume / 100));
    const ceilingPx = volNorm * h;
    const active = isEqActive();

    if (active) {
      eqGrooveTime += reducedMotion ? 0 : dt * 3.0;
      eqWaveAmp += (1 - eqWaveAmp) * 0.1;

      const beatPhase = (eqGrooveTime * 1.47) % (Math.PI * 2);
      const kickPulse = Math.max(0, Math.sin(beatPhase)) ** 3;
      const offBeat = Math.max(0, Math.sin(beatPhase * 2 + 1.15)) ** 2 * 0.5;

      for (let i = 0; i < EQ_COLS; i++) {
        const weight = EQ_BAND_WEIGHTS[i];
        const ph = EQ_BAND_PHASES[i];
        const groove = reducedMotion
          ? 0.58
          : 0.28 +
            0.46 * (0.5 + 0.5 * Math.sin(eqGrooveTime * (0.9 + (i % 4) * 0.17) + ph)) ** 1.65 +
            (i > 3 && i < 12 ? kickPulse * 0.44 : offBeat * 0.36);

        const target = Math.min(1, groove * weight) * volNorm;
        const rate = target > eqBarLevels[i] ? 0.24 : 0.09;
        eqBarLevels[i] += (target - eqBarLevels[i]) * rate;

        if (eqBarLevels[i] >= eqMatrixGlow[i]) eqMatrixGlow[i] = eqBarLevels[i];
        else eqMatrixGlow[i] = Math.max(eqBarLevels[i], eqMatrixGlow[i] - 0.015);
      }
    } else {
      eqWaveAmp += (0 - eqWaveAmp) * 0.1;
      for (let i = 0; i < EQ_COLS; i++) {
        eqBarLevels[i] += (0 - eqBarLevels[i]) * 0.1;
        eqMatrixGlow[i] = Math.max(0, eqMatrixGlow[i] - 0.02);
      }
    }

    if (eqMode === "OFF") {
      let maxLvl = 0;
      for (let i = 0; i < EQ_COLS; i++) maxLvl = Math.max(maxLvl, eqBarLevels[i]);
      if (maxLvl > 0.01) drawEqSkyline(ctx, w, h, false, ceilingPx);
      else drawEqQuietBaseline(ctx, w, h);
    } else if (eqMode === "SKYLINE") {
      drawEqSkyline(ctx, w, h, active, ceilingPx);
    } else if (eqMode === "WAVE") {
      drawEqWave(ctx, w, h, active, ceilingPx);
    } else {
      drawEqMatrix(ctx, w, h, active, ceilingPx);
    }

    if (reducedMotion) return;

    let residual = eqWaveAmp;
    for (let i = 0; i < EQ_COLS; i++) {
      residual = Math.max(residual, eqBarLevels[i], eqMatrixGlow[i]);
    }
    if (active || residual > 0.004) {
      eqRafId = requestAnimationFrame(drawEqFrame);
    } else {
      eqLastTime = 0;
      ctx.clearRect(0, 0, w, h);
      drawEqQuietBaseline(ctx, w, h);
    }
  }

  /* ========================================================================
     3. AUTH, PAIRING DIALOG & API FETCH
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
     4. TELEMETRY DRAWER & CLOCK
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
     5. 3-6-3 BENTO KEYCAPS + ICON COLOR + TAP/HOLD (320ms)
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
      const span = SLOT_SPANS[idx] || 1;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `keycap span-${span}`;
      btn.dataset.slot = String(idx);

      const dot = document.createElement("span");
      dot.className = "key-dot";

      const oled = document.createElement("div");
      oled.className = "key-oled";

      const iconWrap = document.createElement("span");
      iconWrap.className = "key-icon";

      const labelEl = document.createElement("span");
      labelEl.className = "key-label";

      oled.append(iconWrap, labelEl);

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

    if (!btnData) {
      el.classList.add("is-empty");
      el.classList.remove("has-hold");
      el.dataset.holdSafety = "false";
      el.removeAttribute("title");
      applyKeycapColor(el, null);
      if (iconWrap) {
        iconWrap.dataset.icon = "";
        iconWrap.innerHTML = "";
      }
      if (labelEl) labelEl.textContent = "";
      return;
    }

    el.classList.remove("is-empty");
    const hasHold = Boolean(btnData.hold_label || btnData.hold_type);
    el.classList.toggle("has-hold", hasHold);
    el.dataset.holdSafety = btnData.hold_only ? "true" : "false";
    el.title = hasHold
      ? `${btnData.label || ""} (Hold: ${btnData.hold_label || "Secondary"})`
      : btnData.label || "";
    applyKeycapColor(el, btnData);

    setLucideIcon(iconWrap, btnData.icon || "zap");
    if (labelEl) labelEl.textContent = btnData.label || "";
  }

  function renderProfileOLED(animate = true) {
    const buttons = getActiveButtons();
    const tabs = document.querySelectorAll("#deck-tabs .deck-tab");
    tabs.forEach((t) => {
      t.classList.toggle("active", t.dataset.profile === activeProfileKey);
    });

    if (!animate) {
      for (let i = 0; i < GRID_SLOTS; i++) paintKeycapSlot(i, buttons[i] || null);
      return;
    }

    keycapEls.forEach((btn) => {
      btn.querySelector(".key-oled")?.classList.add("is-swapping");
    });
    setTimeout(() => {
      for (let i = 0; i < GRID_SLOTS; i++) paintKeycapSlot(i, buttons[i] || null);
      keycapEls.forEach((btn) => {
        btn.querySelector(".key-oled")?.classList.remove("is-swapping");
      });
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
     6. PROFILES, CONTEXT & HARDWARE STATE (QUIET HIERARCHY + ACTION LABELS)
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
    setLucideIcon(document.getElementById("profile-icon-wrap"), isPinned ? "pin" : "pin-off");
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

  function formatAudioDeviceName(rawName) {
    const raw = String(rawName || "").trim();
    if (!raw) return "OUTPUT";
    const stripped = raw
      .replace(/\s*\([^)]*\)\s*/g, " ")
      .replace(/\s+/g, " ")
      .trim();
    const candidate = stripped || raw;
    const lower = candidate.toLowerCase();
    if (lower.includes("headphone") || lower.includes("headset") || lower.includes("earphone")) {
      return "HEADPHONES";
    }
    if (lower.includes("speaker")) {
      return "SPEAKERS";
    }
    if (lower.includes("hdmi") || lower.includes("displayport") || lower.includes("monitor")) {
      return "HDMI MONITOR";
    }
    return candidate.toUpperCase();
  }

  /* Action-oriented mute button: active audio -> quiet "Mute"; muted -> crimson "Unmute" */
  function syncMuteVisual(muted) {
    const isNowMuted = Boolean(muted);
    const muteBtn = document.getElementById("btn-mute");
    const muteLbl = document.getElementById("mute-label");
    muteBtn?.classList.toggle("is-muted-state", isNowMuted);
    setLucideIcon(document.getElementById("mute-icon-wrap"), isNowMuted ? "volume-x" : "volume-2");
    if (muteLbl) muteLbl.textContent = isNowMuted ? "Unmute" : "Mute";
  }

  /* Action-oriented media button: playing -> "Pause"; paused -> amber "Play" */
  function syncStreamButtonVisual(live) {
    isStreamLive = Boolean(live);
    const btn = document.getElementById("btn-play");
    const lbl = document.getElementById("play-label");
    if (!btn) return;
    btn.classList.toggle("is-paused-state", !isStreamLive);
    setLucideIcon(document.getElementById("play-icon-wrap"), isStreamLive ? "pause" : "play");
    if (lbl) lbl.textContent = isStreamLive ? "Pause" : "Play";
    notifyEqStateChanged();
  }

  function setFaderUI(pct, muted = false) {
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    currentVolume = clamped;
    isMuted = Boolean(muted);
    const fill = document.getElementById("fader-fill");
    const val = document.getElementById("fader-val");
    const track = document.getElementById("fader-track");
    if (fill) fill.style.height = `${isMuted ? 0 : clamped}%`;
    if (val) val.textContent = `${clamped}%`;
    if (track) {
      track.setAttribute("aria-valuenow", String(isMuted ? 0 : clamped));
      track.classList.toggle("muted-state", isMuted);
    }
    syncMuteVisual(isMuted);
    notifyEqStateChanged();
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
      muteBtn?.classList.remove("is-muted-state");
      micBtn?.classList.remove("is-on", "is-off");
      notifyEqStateChanged();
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
      const rawDevice = String(aud.output_device).trim();
      const outName = document.getElementById("output-name");
      if (outName) outName.textContent = formatAudioDeviceName(rawDevice);
      if (outBtn) outBtn.title = `Switch Audio Output (${rawDevice})`;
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

    const activeControl = mediaSupported;
    const disabledReason = med.reason || "Media control unavailable on this platform";

    setControlSupported(playBtn, activeControl, disabledReason);
    if (!mediaSupported) {
      const lbl = document.getElementById("play-label");
      if (lbl) lbl.textContent = "N/A";
      isStreamLive = false;
      notifyEqStateChanged();
      return;
    }
    if (activeControl && playBtn) {
      playBtn.title = "Play / Pause Media";
    }

    const resolved = extractStreamLiveFromMedia(med);
    if (resolved === null) return;
    lastServerIsPlaying = resolved;

    if (mediaExpectedLive !== null && Date.now() < mediaLockUntil) {
      if (resolved === mediaExpectedLive) {
        mediaExpectedLive = null;
        mediaLockUntil = 0;
        if (mediaLockTimer) {
          clearTimeout(mediaLockTimer);
          mediaLockTimer = null;
        }
        syncStreamButtonVisual(resolved);
      }
      return;
    }

    mediaExpectedLive = null;
    mediaLockUntil = 0;
    if (mediaLockTimer) {
      clearTimeout(mediaLockTimer);
      mediaLockTimer = null;
    }
    syncStreamButtonVisual(resolved);
  }

  function applyLanguageState(lang) {
    if (!lang) return;
    const btn = document.getElementById("btn-lang");
    const supported = lang.supported !== false;
    setControlSupported(btn, supported, lang.reason || "Keyboard layout unavailable");
    if (lang.current) {
      const code = String(lang.current).trim().toUpperCase();
      const isNonEnglish = code !== "" && !code.startsWith("EN");
      if (btn) btn.classList.toggle("is-non-en", isNonEnglish);
      const badge = document.getElementById("lang-badge");
      if (badge) badge.textContent = code;
    }
  }

  /* ========================================================================
     7. STUDIO VERTICAL VOLUME FADER (FINE-SCRUB + SINGLE-FLIGHT THROTTLE)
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
      { passive: false },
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
     8. WEBSOCKET CONNECTION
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
     9. STATIC BINDINGS, SHORTCUTS & INIT
     ======================================================================== */
  function setupBindings() {
    document.getElementById("profile-pill")?.addEventListener("click", toggleProfilePin);
    document.getElementById("btn-telemetry")?.addEventListener("click", toggleTelemetryDrawer);
    document
      .getElementById("drawer-backdrop")
      ?.addEventListener("click", () => setTelemetryDrawerOpen(false));
    document.getElementById("btn-auth")?.addEventListener("click", openAuthModal);
    document.getElementById("btn-auth-cancel")?.addEventListener("click", closeAuthModal);
    document.getElementById("btn-auth-submit")?.addEventListener("click", savePairingToken);
    document.getElementById("eq-label")?.addEventListener("click", cycleEqMode);

    document.getElementById("token-input")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") savePairingToken();
    });

    document.getElementById("btn-fullscreen")?.addEventListener("click", () => {
      if (!document.fullscreenElement)
        document.documentElement.requestFullscreen?.().catch(() => {});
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
      if (!mediaSupported || mediaToggleInFlight) return;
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
          if (mediaLockTimer) {
            clearTimeout(mediaLockTimer);
            mediaLockTimer = null;
          }
          syncStreamButtonVisual(prevLive);
          return;
        }
        if (payload.media) {
          const backendLive = extractStreamLiveFromMedia(payload.media);
          if (backendLive !== null) lastServerIsPlaying = backendLive;
          if (backendLive === expectedNext) {
            mediaExpectedLive = null;
            mediaLockUntil = 0;
            if (mediaLockTimer) {
              clearTimeout(mediaLockTimer);
              mediaLockTimer = null;
            }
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

    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        stopEqLoop();
      } else {
        eqLastTime = 0;
        notifyEqStateChanged();
      }
    });

    window.addEventListener("resize", () => {
      eqLastTime = 0;
      notifyEqStateChanged();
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

    const shouldUseMediaFallback = () => {
      const host = window.location.hostname;
      if (host === "localhost" || host === "127.0.0.1" || host === "::1") return false;
      const coarse = window.matchMedia?.("(pointer: coarse)")?.matches;
      const touchPoints = navigator.maxTouchPoints > 0;
      const mobileUa = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "");
      return Boolean(coarse || (touchPoints && mobileUa));
    };

    const startMediaFallback = async () => {
      if (!shouldUseMediaFallback()) return false;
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
            dest.stream.getAudioTracks().forEach((track) => {
              stream.addTrack(track);
            });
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

    const ensureAwakeOnGesture = async () => {
      if (document.visibilityState !== "visible") return;
      if (await requestNativeLock()) return;
      await startMediaFallback();
    };

    requestNativeLock();
    document.addEventListener("pointerdown", ensureAwakeOnGesture, { passive: true });
    document.addEventListener("touchend", ensureAwakeOnGesture, { passive: true });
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
    eqMode = loadEqMode();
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
    notifyEqStateChanged();
    await loadConfigAndConnect();
  }

  init();
})();
