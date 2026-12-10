/* ZESCO DLR Digital Twin - dashboard controller (vanilla JS) */
"use strict";

const REFRESH_MS = 3000;

// Prototype (benchtop) limits - keep in sync with prototype_limits.py
const LIMITS = {
  staticA: 12.0,
  tripA: 12.0,
  warnA: 10.0,
  tempWarn: 50.0,
  tempPrealarm: 65.0,
  tempCrit: 75.0,
  sagWarn: 0.08,
  sagCrit: 0.14,
  clrWarn: 0.32,
  clrCrit: 0.26,
};

// ---- browser alarm (Web Audio, no asset required) ----
let audioCtx = null;
let soundEnabled = localStorage.getItem("dlrSound") !== "off";
let alertLevel = "ok";
let lastAlertAt = 0;
const ALERT_REPEAT_MS = { warning: 15000, critical: 8000, offline: 20000 };

const state = {
  history: [],
  latest: null,
  events: [],
  forecast: null,
  ai: { insights: [], risk: null, forecast: null, anomalies: [], site: null },
  map: null,
  mapRoute: [],
  lineLayer: null,
  startMarker: null,
  endMarker: null,
  drawnLineId: null,
  lines: [],
  activeLineId: null,
  activeRating: null,
  simStreamTimer: null,
  simLineName: null,
};

const els = {
  liveBadge: document.getElementById("liveBadge"),
  liveText: document.getElementById("liveText"),
  soundToggle: document.getElementById("soundToggle"),
  soundIcon: document.getElementById("soundIcon"),
  soundLabel: document.getElementById("soundLabel"),
  clock: document.getElementById("clock"),
  statusBanner: document.getElementById("statusBanner"),
  statusMessage: document.getElementById("statusMessage"),
  mCurrent: document.getElementById("mCurrent"),
  mCurrentSub: document.getElementById("mCurrentSub"),
  mCurrentCard: document.getElementById("mCurrentCard"),
  loadBarFill: document.getElementById("loadBarFill"),
  mStatic: document.getElementById("mStatic"),
  mDynamic: document.getElementById("mDynamic"),
  mDynamicSub: document.getElementById("mDynamicSub"),
  mTemp: document.getElementById("mTemp"),
  mTempSub: document.getElementById("mTempSub"),
  mAmbient: document.getElementById("mAmbient"),
  mAmbientSub: document.getElementById("mAmbientSub"),
  mHumidity: document.getElementById("mHumidity"),
  mHumiditySub: document.getElementById("mHumiditySub"),
  mSag: document.getElementById("mSag"),
  mClearance: document.getElementById("mClearance"),
  mVoltage: document.getElementById("mVoltage"),
  mVoltageSub: document.getElementById("mVoltageSub"),
  mPower: document.getElementById("mPower"),
  mPowerSub: document.getElementById("mPowerSub"),
  mEnergy: document.getElementById("mEnergy"),
  mPf: document.getElementById("mPf"),
  mPfSub: document.getElementById("mPfSub"),
  devStatus: document.getElementById("devStatus"),
  devDeviceId: document.getElementById("devDeviceId"),
  devLastSeen: document.getElementById("devLastSeen"),
  devVoltage: document.getElementById("devVoltage"),
  devAmbient: document.getElementById("devAmbient"),
  devHumidity: document.getElementById("devHumidity"),
  devPower: document.getElementById("devPower"),
  devEnergy: document.getElementById("devEnergy"),
  devPf: document.getElementById("devPf"),
  devRelay: document.getElementById("devRelay"),
  c1Status: document.getElementById("c1Status"),
  c1Sag: document.getElementById("c1Sag"),
  c1Clr: document.getElementById("c1Clr"),
  eventList: document.getElementById("eventList"),
  footerStatus: document.getElementById("footerStatus"),
  dataSource: document.getElementById("dataSource"),
  riskFill: document.getElementById("riskFill"),
  riskBand: document.getElementById("riskBand"),
  riskScore: document.getElementById("riskScore"),
  insightList: document.getElementById("insightList"),
  chatBody: document.getElementById("chatBody"),
  chatInput: document.getElementById("chatInput"),
  chatSend: document.getElementById("chatSend"),
  openinfraLink: document.getElementById("openinfraLink"),
  mapCorridor: document.getElementById("mapCorridor"),
  lineSelect: document.getElementById("lineSelect"),
  lineMeta: document.getElementById("lineMeta"),
  lineConductor: document.getElementById("lineConductor"),
  lineVoltage: document.getElementById("lineVoltage"),
  lineLength: document.getElementById("lineLength"),
  lineStatic: document.getElementById("lineStatic"),
  btnLineApply: document.getElementById("btnLineApply"),
  netSummary: document.getElementById("netSummary"),
  netTotalLines: document.getElementById("netTotalLines"),
  netTotalKm: document.getElementById("netTotalKm"),
  netTotalTowers: document.getElementById("netTotalTowers"),
  netStatusInService: document.getElementById("netStatusInService"),
  netStatusPending: document.getElementById("netStatusPending"),
  voltageToggles: document.getElementById("voltageToggles"),
  networkTableWrap: document.getElementById("networkTableWrap"),
  networkLoading: document.getElementById("networkLoading"),
  simPhaseA: document.getElementById("simPhaseA"),
  simPhaseAV: document.getElementById("simPhaseAV"),
  simPhaseB: document.getElementById("simPhaseB"),
  simPhaseBV: document.getElementById("simPhaseBV"),
  simPhaseC: document.getElementById("simPhaseC"),
  simPhaseCV: document.getElementById("simPhaseCV"),
  simVA: document.getElementById("simVA"),
  simVB: document.getElementById("simVB"),
  simVC: document.getElementById("simVC"),
  simVVA: document.getElementById("simVVA"),
  simVVB: document.getElementById("simVVB"),
  simVVC: document.getElementById("simVVC"),
  simLineMeta: document.getElementById("simLineMeta"),
  simAmbient: document.getElementById("simAmbient"),
  simAmbientV: document.getElementById("simAmbientV"),
  simWind: document.getElementById("simWind"),
  simWindV: document.getElementById("simWindV"),
  btnSimSend: document.getElementById("btnSimSend"),
  btnSimStream: document.getElementById("btnSimStream"),
  simIA: document.getElementById("simIA"),
  simIB: document.getElementById("simIB"),
  simIC: document.getElementById("simIC"),
  simP: document.getElementById("simP"),
  simV: document.getElementById("simV"),
  simT: document.getElementById("simT"),
  simDyn: document.getElementById("simDyn"),
  simStatus: document.getElementById("simStatus"),
  simSag: document.getElementById("simSag"),
};

const charts = {};

/* ----------------------- fetch helpers ----------------------- */
async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(url + " -> " + res.status);
  return res.json();
}

/* ----------------------- charts ----------------------- */
Chart.defaults.color = "#8799bd";
Chart.defaults.borderColor = "rgba(255,255,255,0.06)";
Chart.defaults.font.family = '"Segoe UI", Roboto, sans-serif';

function baseOptions(extra) {
  return Object.assign(
    {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { labels: { boxWidth: 12, usePointStyle: true } } },
    },
    extra || {}
  );
}

function initCharts() {
  charts.capacity = new Chart(document.getElementById("capacityChart"), {
    type: "line",
    data: {
      labels: [],
      datasets: [
        { label: "Actual Load", data: [], borderColor: "#f7c948", backgroundColor: "rgba(247,201,72,0.15)", fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2.5 },
        { label: "Static Limit", data: [], borderColor: "#e63946", borderDash: [6, 4], pointRadius: 0, borderWidth: 2 },
        { label: "Dynamic Limit (DLR)", data: [], borderColor: "#2ecc71", pointRadius: 0, borderWidth: 2.5, tension: 0.3 },
      ],
    },
    options: baseOptions({ scales: { y: { title: { display: true, text: "Amperes (A)" }, suggestedMin: 0 } } }),
  });

  charts.thermal = new Chart(document.getElementById("thermalChart"), {
    type: "line",
    data: {
      labels: [],
      datasets: [
        { label: "Conductor Temp", data: [], borderColor: "#ff7849", tension: 0.3, pointRadius: 0, borderWidth: 2.5, yAxisID: "y" },
        { label: "Ambient Temp", data: [], borderColor: "#38bdf8", tension: 0.3, spanGaps: true, pointRadius: 0, borderWidth: 2.5, yAxisID: "y" },
        { label: "Wind Speed", data: [], borderColor: "#b794f4", borderDash: [2, 3], pointRadius: 0, borderWidth: 1.5, yAxisID: "y2" },
      ],
    },
    options: baseOptions({
      scales: {
        y: { title: { display: true, text: "Temperature (deg C)" } },
        y2: { position: "right", title: { display: true, text: "Wind (m/s)" }, grid: { drawOnChartArea: false } },
      },
    }),
  });

  charts.sag = new Chart(document.getElementById("sagChart"), {
    type: "line",
    data: {
      labels: [],
      datasets: [
        { label: "Sag", data: [], borderColor: "#38bdf8", fill: true, backgroundColor: "rgba(56,189,248,0.12)", tension: 0.3, pointRadius: 0, borderWidth: 2.5 },
        { label: "Ground Clearance", data: [], borderColor: "#2ecc71", tension: 0.3, pointRadius: 0, borderWidth: 2.5 },
        { label: "Min Clearance", data: [], borderColor: "#e63946", borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5 },
      ],
    },
    options: baseOptions({ scales: { y: { title: { display: true, text: "Meters (m)" }, suggestedMin: 0 } } }),
  });

  charts.forecast = new Chart(document.getElementById("forecastChart"), {
    type: "line",
    data: {
      labels: [],
      datasets: [
        { label: "Forecast Dynamic Rating", data: [], borderColor: "#2ecc71", fill: true, backgroundColor: "rgba(46,204,113,0.14)", tension: 0.3, pointRadius: 2, borderWidth: 2.5, yAxisID: "y" },
        { label: "Static Rating", data: [], borderColor: "#e63946", borderDash: [6, 4], pointRadius: 0, borderWidth: 2, yAxisID: "y" },
        { label: "Ambient", data: [], borderColor: "#38bdf8", tension: 0.3, spanGaps: true, pointRadius: 0, borderWidth: 2.5, yAxisID: "y2" },
        { label: "Wind Speed", data: [], borderColor: "#a78bfa", borderDash: [3, 3], pointRadius: 0, borderWidth: 1.5, yAxisID: "y3" },
      ],
    },
    options: baseOptions({
      scales: {
        y: { title: { display: true, text: "Amperes (A)" }, suggestedMin: 0 },
        y2: { position: "right", title: { display: true, text: "Ambient (deg C)" }, grid: { drawOnChartArea: false } },
        y3: { position: "right", title: { display: true, text: "Wind (m/s)" }, grid: { drawOnChartArea: false } },
      },
    }),
  });

  charts.aiForecast = new Chart(document.getElementById("aiForecastChart"), {
    type: "line",
    data: {
      labels: [],
      datasets: [
        { label: "Forecast Load", data: [], borderColor: "#f7c948", fill: true, backgroundColor: "rgba(247,201,72,0.12)", tension: 0.3, pointRadius: 2, borderWidth: 2.5, yAxisID: "y" },
        { label: "Forecast Dynamic Rating", data: [], borderColor: "#2ecc71", tension: 0.3, pointRadius: 2, borderWidth: 2.5, yAxisID: "y" },
        { label: "Static Rating", data: [], borderColor: "#e63946", borderDash: [6, 4], pointRadius: 0, borderWidth: 1.5, yAxisID: "y" },
        { label: "Forecast Temp", data: [], borderColor: "#ff7849", tension: 0.3, pointRadius: 2, borderWidth: 1.5, yAxisID: "y2" },
      ],
    },
    options: baseOptions({
      scales: {
        y: { title: { display: true, text: "Amperes (A)" }, suggestedMin: 0 },
        y2: { position: "right", title: { display: true, text: "Temperature (deg C)" }, grid: { drawOnChartArea: false } },
      },
    }),
  });
}

function updateCapacityChart() {
  const h = state.history;
  charts.capacity.data.labels = h.map((r) => (r.timestamp || "").slice(11, 19));
  charts.capacity.data.datasets[0].data = h.map((r) => r.current_load);
  charts.capacity.data.datasets[1].data = h.map((r) => r.static_rating);
  charts.capacity.data.datasets[2].data = h.map((r) => r.dynamic_rating);
  charts.capacity.update("none");
}

function updateThermalChart() {
  const h = state.history;
  charts.thermal.data.labels = h.map((r) => (r.timestamp || "").slice(11, 19));
  charts.thermal.data.datasets[0].data = h.map((r) => r.conductor_temp);
  charts.thermal.data.datasets[1].data = h.map((r) => r.ambient_temp);
  charts.thermal.data.datasets[2].data = h.map((r) => r.wind_speed);
  charts.thermal.update("none");
}

function updateSagChart() {
  const h = state.history;
  charts.sag.data.labels = h.map((r) => (r.timestamp || "").slice(11, 19));
  charts.sag.data.datasets[0].data = h.map((r) => r.sag_m);
  charts.sag.data.datasets[1].data = h.map((r) => r.clearance_m);
  charts.sag.data.datasets[2].data = h.map(() => 5.5);
  charts.sag.update("none");
}

function updateForecastChart(fc) {
  if (!fc) return;
  charts.forecast.data.labels = fc.hours;
  charts.forecast.data.datasets[0].data = fc.dynamic_rating;
  charts.forecast.data.datasets[1].data = fc.dynamic_rating.map(() => fc.static_rating);
  charts.forecast.data.datasets[2].data = fc.ambient;
  charts.forecast.data.datasets[3].data = fc.wind || fc.ambient.map(() => 0);
  charts.forecast.update("none");
  const badge = document.getElementById("forecastSource");
  if (badge) {
    badge.textContent = fc.source === "open-meteo" ? "Open-Meteo" : "Synthetic";
    badge.className = fc.source === "open-meteo" ? "source-badge real" : "source-badge synth";
  }
}

function updateAiForecastChart(fc) {
  if (!fc || !fc.labels) return;
  charts.aiForecast.data.labels = fc.labels;
  charts.aiForecast.data.datasets[0].data = fc.current_load;
  charts.aiForecast.data.datasets[1].data = fc.dynamic_rating;
  charts.aiForecast.data.datasets[2].data = fc.static_rating;
  charts.aiForecast.data.datasets[3].data = fc.conductor_temp;
  charts.aiForecast.update("none");
}

/* ----------------------- map ----------------------- */
const lineColors = {
  330: "#ff4d4d",
  220: "#3ddc84",
  132: "#b47fff",
  88: "#ffe14d",
  66: "#38bdf8",
};

function voltageColor(kv) {
  return lineColors[kv] || "#ffb020";
}

function initMap(site) {
  if (!window.L || !site) return;

  const pts = (site.route || []).map((p) => [p.lat, p.lon]);
  const color = voltageColor(site.voltage_kv);

  // First time: create the map and tile layers
  if (!state.map) {
    const map = L.map("map", { zoomControl: true }).setView(
      [site.lat, site.lon],
      site.zoom || 6
    );
    const osm = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors",
    });
    const infra = L.tileLayer(
      "https://tiles.openinframap.org/telecoms,power,petroleum,water/{z}/{x}/{y}.png",
      { maxZoom: 19, opacity: 0.75, attribution: "&copy; OpenInfraMap contributors" }
    );
    osm.addTo(map);
    infra.addTo(map);
    L.control
      .layers({ "Street": osm, "Power infrastructure": infra }, null, { position: "topright" })
      .addTo(map);
    state.map = map;
    state.lineLayer = L.layerGroup().addTo(map);
    state.startMarker = null;
    state.endMarker = null;
    state.dashDrawn = false;
  }

  // Recentre ONLY when the active line changed (keep user's pan otherwise)
  const lineChanged = state.drawnLineId !== site.line_id;
  state.drawnLineId = site.line_id;

  // Redraw the route polyline + endpoint markers for the active line
  state.lineLayer.clearLayers();
  if (pts.length >= 2) {
    L.polyline(pts, { color: color, weight: 4, opacity: 0.95 }).addTo(state.lineLayer);
  }

  const divIcon = (label) =>
    L.divIcon({
      className: "",
      html: '<div class="twin-marker" style="background:' + color + '">' + label + "</div>",
      iconSize: [26, 26],
      iconAnchor: [13, 13],
    });

  const popupHtml =
    "<b>" + site.name + "</b><br>Voltage: " + (site.voltage_kv || "?") + " kV" +
    "<br>Conductor: " + (site.conductor || "?") +
    "<br>Length: " + (site.length_km || "?") + " km" +
    "<br>Static rating: " + (site.static_rating_a || "?") + " A" +
    "<br>Span: " + site.span_m + " m";

  if (pts.length) {
    const first = pts[0];
    const last = pts[pts.length - 1];
    state.startMarker = L.marker(first, { icon: divIcon("A") })
      .addTo(state.lineLayer)
      .bindPopup(popupHtml);
    // Only add an end marker distinct from start for line routes
    if (pts.length >= 2) {
      state.endMarker = L.marker(last, { icon: divIcon("B") })
        .addTo(state.lineLayer)
        .bindPopup(popupHtml);
    }
  }

  // Recentre on the (possibly changed) route only when the line changed
  if (lineChanged) {
    state.map.setView([site.lat, site.lon], site.zoom || 6);
  }
  state.map.invalidateSize();
  state.mapRoute = pts;
}

/* ----------------------- metrics & status ----------------------- */
function setStatus(kind, message) {
  els.statusBanner.className = "status-banner " + kind;
  els.statusMessage.textContent = message;
}

/* ----------------------- alarm sound ----------------------- */
function ensureAudio() {
  if (!audioCtx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (AC) audioCtx = new AC();
  }
  if (audioCtx && audioCtx.state === "suspended") {
    audioCtx.resume();
  }
}

function tone(freq, duration, delay, type, volume) {
  const start = audioCtx.currentTime + delay;
  const osc = audioCtx.createOscillator();
  const gain = audioCtx.createGain();
  osc.type = type || "sine";
  osc.frequency.setValueAtTime(freq, start);
  gain.gain.setValueAtTime(0.0001, start);
  gain.gain.exponentialRampToValueAtTime(volume || 0.1, start + 0.01);
  gain.gain.exponentialRampToValueAtTime(0.0001, start + duration);
  osc.connect(gain);
  gain.connect(audioCtx.destination);
  osc.start(start);
  osc.stop(start + duration + 0.03);
}

function playAlarm(level) {
  if (!soundEnabled) return;
  ensureAudio();
  if (!audioCtx) return;

  if (level === "critical") {
    tone(1250, 0.14, 0.0, "square", 0.13);
    tone(1250, 0.14, 0.22, "square", 0.13);
    tone(1250, 0.14, 0.44, "square", 0.13);
  } else if (level === "warning") {
    tone(880, 0.20, 0.0, "square", 0.10);
  } else if (level === "offline") {
    tone(440, 0.18, 0.0, "sine", 0.10);
    tone(320, 0.24, 0.20, "sine", 0.10);
  }
}

function applyAlert(level) {
  const now = Date.now();
  const changed = level !== alertLevel;
  alertLevel = level;
  if (level === "ok") return;
  const repeat = ALERT_REPEAT_MS[level] || 15000;
  if (changed || now - lastAlertAt >= repeat) {
    lastAlertAt = now;
    playAlarm(level);
  }
}

function updateSoundButton() {
  if (!els.soundToggle) return;
  els.soundToggle.classList.toggle("muted", !soundEnabled);
  els.soundToggle.title = soundEnabled
    ? "Alarm sound on - click to mute"
    : "Alarm sound muted - click to enable";
  if (els.soundIcon) {
    els.soundIcon.className = soundEnabled ? "fa-solid fa-volume-high" : "fa-solid fa-volume-xmark";
  }
  if (els.soundLabel) {
    els.soundLabel.textContent = soundEnabled ? "Sound On" : "Muted";
  }
}

function toggleSound() {
  soundEnabled = !soundEnabled;
  localStorage.setItem("dlrSound", soundEnabled ? "on" : "off");
  updateSoundButton();
  if (soundEnabled) {
    ensureAudio();
    playAlarm("warning");
  }
}

function sensorValueText(value) {
  const n = value == null ? null : Number(value);
  return n != null && isFinite(n) ? n.toFixed(2) + " m" : "--";
}

function renderSensorBlock(idx, sag, clearance, status) {
  const stEl = els["c" + idx + "Status"];
  const sagEl = els["c" + idx + "Sag"];
  const clrEl = els["c" + idx + "Clr"];
  if (!stEl) return;

  const band = status || "UNKNOWN";
  stEl.textContent = band;
  stEl.className =
    band === "NORMAL" ? "accent-good"
    : band === "WARNING" ? "accent-warn"
    : band === "CRITICAL" ? "accent-bad"
    : "";
  if (sagEl) sagEl.textContent = sensorValueText(sag);
  if (clrEl) clrEl.textContent = sensorValueText(clearance);
}

function renderMetrics(rec, online = true) {
  if (!rec || typeof rec.current_load !== "number" || typeof rec.dynamic_rating !== "number") {
    setStatus("", "Waiting for live telemetry from the ESP32 sensor node...");
    if (!online) applyAlert("offline");
    return;
  }

  const current = rec.current_load;
  const temp = Number(rec.conductor_temp);
  const sag = rec.sag_m == null ? null : Number(rec.sag_m);
  const clearance = rec.clearance_m == null ? null : Number(rec.clearance_m);
  const loadPct = (current / LIMITS.tripA) * 100;

  els.mCurrent.textContent = current.toFixed(2) + " A";
  els.mCurrentSub.textContent =
    Math.round(loadPct) + "% of " + LIMITS.tripA + " A trip (static " +
    Number(rec.static_rating).toFixed(1) + " A)";
  if (els.loadBarFill) {
    els.loadBarFill.style.width = Math.min(100, loadPct) + "%";
    els.loadBarFill.className =
      "load-bar-fill " + (loadPct >= 100 ? "danger" : loadPct >= 80 ? "warn" : "good");
  }
  if (els.mCurrentCard) {
    els.mCurrentCard.classList.toggle("trip", current >= LIMITS.tripA);
  }

  els.mStatic.textContent = Number(rec.static_rating).toFixed(2) + " A";
  els.mDynamic.textContent = Number(rec.dynamic_rating).toFixed(2) + " A";
  const gain = rec.capacity_gain_pct;
  const sign = gain >= 0 ? "+" : "";
  els.mDynamicSub.textContent = sign + gain + "% capacity vs static";
  els.mDynamicSub.className = "metric-sub " + (gain >= 0 ? "accent-good" : "accent-warn");

  els.mTemp.textContent = temp.toFixed(1) + " deg C";
  const margin = LIMITS.tempCrit - temp;
  els.mTempSub.textContent = margin.toFixed(1) + " deg C margin to " + LIMITS.tempCrit + " C";
  els.mTempSub.className =
    "metric-sub " +
    (temp >= LIMITS.tempPrealarm ? "accent-bad" : temp >= LIMITS.tempWarn ? "accent-warn" : "");

  const ambient = rec.ambient_temp == null ? null : Number(rec.ambient_temp);
  if (els.mAmbient) {
    els.mAmbient.textContent =
      ambient != null && isFinite(ambient) ? ambient.toFixed(1) + " deg C" : "-- deg C";
  }
  if (els.mAmbientSub) {
    els.mAmbientSub.textContent =
      ambient != null && isFinite(ambient) ? "from ESP32 DHT22" : "waiting for sensor";
  }

  const humidity = rec.humidity == null ? null : Number(rec.humidity);
  if (els.mHumidity) {
    els.mHumidity.textContent =
      humidity != null && isFinite(humidity) ? humidity.toFixed(1) + " %" : "-- %";
  }
  if (els.mHumiditySub) {
    els.mHumiditySub.textContent =
      humidity != null && isFinite(humidity) ? "from ESP32 DHT22" : "waiting for sensor";
  }

  els.mSag.textContent = sag != null && isFinite(sag) ? sag.toFixed(2) + " m" : "-- m";
  els.mSag.className = "metric-value " + (sag >= LIMITS.sagCrit ? "accent-bad" : sag >= LIMITS.sagWarn ? "accent-warn" : "");
  els.mClearance.textContent = clearance != null && isFinite(clearance)
    ? "clearance " + clearance.toFixed(2) + " m"
    : "clearance --";
  els.mClearance.className =
    "metric-sub " +
    (clearance != null && isFinite(clearance) && clearance <= LIMITS.clrCrit
      ? "accent-bad"
      : clearance != null && isFinite(clearance) && clearance <= LIMITS.clrWarn
      ? "accent-warn"
      : "accent-good");

  renderSensorBlock(1, rec.sag1_m, rec.clearance1_m, rec.cond1_status);

  els.mVoltage.textContent = (rec.voltage_v || 0).toFixed(1) + " V";
  els.mPower.textContent = (rec.power_w || 0).toFixed(1) + " W";
  els.mEnergy.textContent = (rec.energy_kwh || 0).toFixed(3) + " kWh";
  els.mPf.textContent = (rec.pf || 0).toFixed(2);

  if (!online) {
    setStatus("", "ESP32 offline - no fresh telemetry. Showing the last received reading.");
    applyAlert("offline");
    return;
  }

  const status = rec.status || "OK";
  if (status === "CRITICAL") {
    const reasons = [];
    if (rec.relay_tripped) reasons.push("relay tripped");
    if (current > LIMITS.staticA) reasons.push("load above " + LIMITS.staticA + " A static");
    if (current > Number(rec.dynamic_rating)) reasons.push("load above DLR " + Number(rec.dynamic_rating).toFixed(1) + " A");
    if (temp > LIMITS.tempCrit) reasons.push("conductor above " + LIMITS.tempCrit + " C");
    if (sag != null && isFinite(sag) && sag >= LIMITS.sagCrit) reasons.push("sag " + sag.toFixed(2) + " m");
    if (clearance != null && isFinite(clearance) && clearance <= LIMITS.clrCrit) reasons.push("clearance " + clearance.toFixed(2) + " m");
    setStatus("", "CRITICAL: " + (reasons.join("; ") || "limit exceeded") + ". Reduce load immediately.");
    applyAlert("critical");
  } else if (status === "WARNING") {
    const reasons = [];
    if (current >= LIMITS.warnA) reasons.push("load " + current.toFixed(2) + " A near static limit");
    if (temp >= LIMITS.tempWarn) reasons.push("conductor " + temp.toFixed(1) + " C warming");
    if (sag != null && isFinite(sag) && sag >= LIMITS.sagWarn) reasons.push("sag " + sag.toFixed(2) + " m");
    if (clearance != null && isFinite(clearance) && clearance <= LIMITS.clrWarn) reasons.push("clearance " + clearance.toFixed(2) + " m");
    setStatus("warning", "WARNING: " + (reasons.join("; ") || "approaching a limit") + ".");
    applyAlert("warning");
  } else {
    setStatus("ok", "Normal - " + current.toFixed(2) + " A is within the " + LIMITS.staticA + " A static limit and " + LIMITS.tempCrit + " C thermal limit.");
    applyAlert("ok");
  }
}

function formatAge(seconds) {
  if (seconds == null) return "never";
  if (seconds < 60) return Math.round(seconds) + " s ago";
  if (seconds < 3600) return Math.round(seconds / 60) + " min ago";
  return Math.round(seconds / 3600) + " h ago";
}

function renderDeviceStatus(status) {
  if (!status) return;
  const rec = status.latest || {};
  const online = !!status.online;

  els.devStatus.textContent = online ? "Online" : "Offline";
  els.devStatus.className = online ? "accent-good" : "accent-bad";
  els.devDeviceId.textContent = status.device_id || "--";

  const stamp = (rec.timestamp || "").slice(11, 19);
  els.devLastSeen.textContent = stamp
    ? formatAge(status.age_seconds) + " (" + stamp + " UTC)"
    : "never";

  els.devVoltage.textContent = rec.voltage_v != null ? Number(rec.voltage_v).toFixed(1) + " V" : "--";
  els.devAmbient.textContent =
    rec.ambient_temp != null ? Number(rec.ambient_temp).toFixed(1) + " deg C" : "--";
  els.devHumidity.textContent = rec.humidity != null ? Number(rec.humidity).toFixed(1) + " %" : "--";
  els.devPower.textContent = rec.power_w != null ? Number(rec.power_w).toFixed(1) + " W" : "--";
  els.devEnergy.textContent = rec.energy_kwh != null ? Number(rec.energy_kwh).toFixed(3) + " kWh" : "--";
  els.devPf.textContent = rec.pf != null ? Number(rec.pf).toFixed(2) : "--";

  els.devRelay.textContent = rec.relay_tripped ? "TRIPPED" : "Closed";
  els.devRelay.className = rec.relay_tripped ? "accent-bad" : "accent-good";
}

function renderEvents(events) {
  els.eventList.innerHTML = "";
  if (!events.length) {
    els.eventList.innerHTML = '<li class="event-empty">No events yet</li>';
    return;
  }
  events.forEach((e) => {
    const li = document.createElement("li");
    li.className = "event-item " + (e.level || "info").toLowerCase();
    const t = document.createElement("span");
    t.className = "ev-time";
    t.textContent = (e.timestamp || "").slice(11, 19);
    const m = document.createElement("span");
    m.className = "ev-msg";
    m.textContent = e.message;
    li.appendChild(t);
    li.appendChild(m);
    els.eventList.appendChild(li);
  });
}

/* ----------------------- data loading ----------------------- */
async function loadAll() {
  try {
    const [latest, history, events, forecast, site, health, device] = await Promise.all([
      getJSON("/api/telemetry/latest"),
      getJSON("/api/telemetry/history?limit=60"),
      getJSON("/api/telemetry/events?limit=20"),
      getJSON("/api/forecast"),
      getJSON("/api/site"),
      getJSON("/api/health"),
      getJSON("/api/device/status"),
    ]);

    state.latest = latest;
    state.history = history;
    state.events = events;
    state.forecast = forecast;
    state.ai.site = site;
    state.activeRating =
      health.twin && (health.twin.line_static_rating_a || health.twin.static_rating_a);
    applySimLineLimits(health.twin);

    if (site && site.openinframap_url) {
      els.openinfraLink.href = site.openinframap_url;
    }
    if (els.mapCorridor && site && site.name) {
      const kv = site.voltage_kv ? site.voltage_kv + " kV" : "";
      els.mapCorridor.textContent =
        site.name + " " + kv + " corridor (" + (site.length_km || "?") + " km)";
    }

    renderMetrics(latest, device.online);
    renderDeviceStatus(device);
    renderEvents(events);
    updateCapacityChart();
    updateThermalChart();
    updateSagChart();
    updateForecastChart(forecast);
    initMap(site);

    if (state.lines && state.activeLineId) {
      renderLineMeta(state.activeLineId);
    }

    els.liveBadge.classList.toggle("offline", !device.online);
    els.liveText.textContent = device.online ? "ESP32 Live" : "ESP32 Offline";
    els.footerStatus.textContent = device.online
      ? "Receiving telemetry from ESP32"
      : "Backend online - waiting for ESP32";
  } catch (err) {
    els.liveBadge.classList.add("offline");
    els.liveText.textContent = "Offline";
    els.footerStatus.textContent = "Cannot reach backend - " + err.message;
    setStatus("", "Backend unreachable. Check that the Flask service is running.");
    applyAlert("offline");
  }
}

/* ----------------------- line selector ----------------------- */
async function loadLines() {
  try {
    const data = await getJSON("/api/lines");
    state.lines = data.lines || [];
    state.activeLineId = data.active_line;

    const sel = els.lineSelect;
    const prev = sel.value;
    sel.innerHTML = "";
    state.lines.forEach((ln) => {
      const opt = document.createElement("option");
      opt.value = ln.id;
      opt.textContent =
        ln.voltage_kv + " kV  /  " + ln.name + "  (" + ln.conductor + ")";
      sel.appendChild(opt);
    });
    if (prev && [...sel.options].some((o) => o.value === prev)) {
      sel.value = prev;
    } else {
      sel.value = state.activeLineId;
    }

    renderLineMeta(data.active_line);
    sel.addEventListener("change", () => {
      els.btnLineApply.disabled = sel.value === state.activeLineId;
    });
  } catch (err) {
    /* line registry is best-effort */
  }
}

function renderLineMeta(lineId) {
  const ln = (state.lines || []).find((x) => x.id === lineId);
  if (!ln) return;
  els.lineConductor.textContent = ln.conductor;
  els.lineVoltage.textContent = ln.voltage_kv + " kV";
  els.lineLength.textContent = (ln.length_km ? ln.length_km : "?") + " km";
  // Static rating from the active twin (health tells us the rating)
  els.lineStatic.textContent = (state.activeRating || "?") + " A";
}

async function applyLine() {
  const lineId = els.lineSelect.value;
  els.btnLineApply.disabled = true;
  try {
    const res = await fetch("/api/lines/active?line_id=" + encodeURIComponent(lineId), {
      method: "POST",
    });
    if (!res.ok) throw new Error("apply failed: " + res.status);
    await loadAll();
    setStatus("", "Active line set to: " + (els.lineSelect.selectedOptions[0] || {}).textContent);
    els.dataSource.textContent = "ESP32 sensor node (live)";
  } catch (err) {
    setStatus("", "Failed to apply line: " + err.message);
    els.btnLineApply.disabled = false;
  }
}

/* ----------------------- AI / analytics ----------------------- */
async function loadAi() {
  try {
    const [insights, risk, fc, anomalies] = await Promise.all([
      getJSON("/api/ai/insights"),
      getJSON("/api/ai/risk"),
      getJSON("/api/ai/forecast?horizon=60&step=5"),
      getJSON("/api/ai/anomalies"),
    ]);

    state.ai.insights = insights.insights || [];
    state.ai.risk = risk;
    state.ai.forecast = fc;
    state.ai.anomalies = anomalies.anomalies || [];

    renderRisk(risk);
    renderInsights();
    updateAiForecastChart(fc);
  } catch (err) {
    /* AI is best-effort - do not disturb the core dashboard */
  }
}

function renderRisk(risk) {
  if (!risk) return;
  els.riskFill.style.width = risk.score + "%";
  els.riskFill.style.background =
    risk.band === "HIGH" ? "#e63946" : risk.band === "MEDIUM" ? "#ffb020" : "#2ecc71";
  els.riskBand.textContent = risk.band + " RISK";
  els.riskBand.className = "risk-" + risk.band.toLowerCase();
  els.riskScore.textContent = risk.score + "/100 over next " + risk.horizon_min + " min";
}

const insightIcons = {
  ok: "fa-circle-check",
  info: "fa-circle-info",
  warning: "fa-triangle-exclamation",
  critical: "fa-circle-exclamation",
};

function renderInsights() {
  els.insightList.innerHTML = "";
  const items = state.ai.insights.slice();

  state.ai.anomalies.forEach((a) => {
    items.push({ level: a.level === "high" ? "critical" : "warning", text: a.text });
  });

  if (!items.length) {
    els.insightList.innerHTML = '<li class="event-empty">No insights yet</li>';
    return;
  }

  items.slice(0, 6).forEach((ins) => {
    const li = document.createElement("li");
    li.className = "insight-item " + ins.level;
    const icon = document.createElement("i");
    icon.className = "fa-solid " + (insightIcons[ins.level] || insightIcons.info);
    const span = document.createElement("span");
    span.textContent = ins.text;
    li.appendChild(icon);
    li.appendChild(span);
    els.insightList.appendChild(li);
  });
}

/* ----------------------- AI assistant chat ----------------------- */
function addChatMsg(text, who) {
  const el = document.createElement("div");
  el.className = "chat-msg " + who;
  el.textContent = text;
  els.chatBody.appendChild(el);
  els.chatBody.scrollTop = els.chatBody.scrollHeight;
  return el;
}

async function askAssistant(query) {
  const q = (query || "").trim();
  if (!q) return;
  addChatMsg(q, "user");
  const typing = addChatMsg("Thinking...", "bot typing");
  try {
    const res = await fetch("/api/ai/assistant", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: q }),
    });
    const data = await res.json();
    typing.textContent = data.answer;
    typing.classList.remove("typing");
  } catch (err) {
    typing.textContent = "Sorry, I could not reach the assistant service.";
    typing.classList.remove("typing");
  }
}

/* ----------------------- misc UI ----------------------- */
function updateClock() {
  const d = new Date();
  els.clock.textContent =
    d.toLocaleTimeString("en-GB", { hour12: false }) + "  " +
    d.toLocaleDateString("en-GB", { day: "2-digit", month: "short" });
}

/* ----------------------- national network section ----------------------- */

const NET_STATE = { voltage: null };

const voltageColors = {
  330: "#f43f5e",
  220: "#f59e0b",
  132: "#a855f7",
  88: "#06b6d4",
  66: "#3b82f6",
};

function statusBadge(status) {
  const cls =
    status === "In Service"
      ? "st-ok"
      : status === "Pending / Under construction"
      ? "st-pending"
      : status === "Energised (lower voltage)"
      ? "st-charged"
      : "st-commissioned";
  return '<span class="status-badge ' + cls + '">' + status + "</span>";
}

function renderNetworkSummary(totals, statusCounts) {
  els.netTotalLines.textContent = totals.count;
  els.netTotalKm.textContent = totals.total_km.toLocaleString() + " km";
  els.netTotalTowers.textContent = totals.towers.toLocaleString();
  els.netStatusInService.textContent = statusCounts["In Service"] || 0;
  els.netStatusPending.textContent =
    (statusCounts["Pending / Under construction"] || 0) +
    (statusCounts["Energised (lower voltage)"] || 0);
}

function renderVoltageToggles(levels) {
  const wrap = els.voltageToggles;
  wrap.innerHTML = "";
  levels.forEach((lv) => {
    const btn = document.createElement("button");
    btn.className = "volt-chip" + (lv.voltage_kv === NET_STATE.voltage ? " active" : "");
    btn.innerHTML =
      lv.voltage_kv +
      " kV <span class='volt-chip-count'>" +
      lv.count +
      "</span>";
    btn.style.setProperty("--vc", voltageColors[lv.voltage_kv] || "#8896b0");
    btn.addEventListener("click", () => {
      NET_STATE.voltage = lv.voltage_kv;
      renderVoltageToggles(levels);
      renderNetworkTable(lv.lines, lv.voltage_kv);
    });
    wrap.appendChild(btn);
  });
  if (NET_STATE.voltage === null && levels.length) {
    NET_STATE.voltage = levels[0].voltage_kv;
  }
}

function renderNetworkTable(lines, voltage) {
  const wrap = els.networkTableWrap;
  const header =
    '<div class="ntable-head">' +
    '<span class="col-from">From / Origin</span>' +
    '<span class="col-to">To / Destination</span>' +
    '<span class="col-volt">Voltage</span>' +
    '<span class="col-conductor">Conductor</span>' +
    '<span class="col-len">Length</span>' +
    '<span class="col-towers">Towers</span>' +
    '<span class="col-status">Status</span>' +
    "</div>";
  const rows = lines
    .map(function (ln) {
      const isActive = state.activeLineId === ln.id;
      const vc = voltageColors[ln.voltage_kv] || "#8896b0";
      return (
        '<div class="ntable-row' + (isActive ? " active" : "") + '">' +
        '<span class="col-from"><b>' + ln.origin + "</b></span>" +
        '<span class="col-to"><i class="fa-solid fa-arrow-right-long"></i> ' + ln.destination + "</span>" +
        '<span class="col-volt" style="--vc:' + vc + '">' + ln.voltage_kv + ' kV</span>' +
        '<span class="col-conductor">' + (ln.conductor || "&mdash;") + "</span>" +
        '<span class="col-len">' + (ln.length_km ? ln.length_km.toLocaleString() + " km" : "&mdash;") + "</span>" +
        '<span class="col-towers">' + (ln.towers ? ln.towers.toLocaleString() : "&mdash;") + "</span>" +
        '<span class="col-status">' + statusBadge(ln.status) + "</span>" +
        "</div>"
      );
    })
    .join("");
  wrap.innerHTML =
    '<div class="ntable ntable-' + voltage + '">' + header + rows + "</div>";
}

async function loadNationalNetwork() {
  try {
    const data = await getJSON("/api/network");
    renderNetworkSummary(data.totals, data.status_counts);
    renderVoltageToggles(data.voltage_levels);
    const active =
      data.voltage_levels.find((v) => v.voltage_kv === NET_STATE.voltage) ||
      data.voltage_levels[0];
    if (active) renderNetworkTable(active.lines, active.voltage_kv);
    els.networkLoading.style.display = "none";
  } catch (err) {
    els.networkLoading.textContent = "Failed to load national network: " + err.message;
  }
}

/* ----------------------- 3-phase simulation ----------------------- */
function bindSimSlider(inputEl, valueEl, unit, decimals) {
  if (!inputEl) return;
  const sync = () => {
    valueEl.textContent = parseFloat(inputEl.value).toFixed(decimals) + unit;
  };
  inputEl.addEventListener("input", sync);
  sync();
}

function simValues() {
  return {
    phase_a_current: parseFloat(els.simPhaseA.value),
    phase_b_current: parseFloat(els.simPhaseB.value),
    phase_c_current: parseFloat(els.simPhaseC.value),
    phase_a_voltage: parseFloat(els.simVA.value) || 0,
    phase_b_voltage: parseFloat(els.simVB.value) || 0,
    phase_c_voltage: parseFloat(els.simVC.value) || 0,
    ambient_temp: parseFloat(els.simAmbient.value),
    wind_speed: parseFloat(els.simWind.value),
  };
}

function formatPower(watts) {
  const w = Number(watts) || 0;
  if (Math.abs(w) >= 1e6) return (w / 1e6).toFixed(2) + " MW";
  if (Math.abs(w) >= 1e3) return (w / 1e3).toFixed(1) + " kW";
  return w.toFixed(0) + " W";
}

function applySimLineLimits(twin) {
  if (!twin) return;
  const staticA = Number(twin.line_static_rating_a || twin.static_rating_a || 600);
  const voltageKv = Number(twin.voltage_kv || 0);
  const maxTemp = Number(twin.line_max_temp_c || twin.max_temp_c || 75);
  const phaseV = voltageKv > 0 ? (voltageKv * 1000) / Math.sqrt(3) : 230;
  const maxA = Math.max(20, Math.ceil((staticA * 1.2) / 10) * 10);

  [["simPhaseA", "simPhaseAV"], ["simPhaseB", "simPhaseBV"], ["simPhaseC", "simPhaseCV"]].forEach(
    ([id, lab]) => {
      const el = els[id];
      if (el) el.max = maxA;
      if (el && parseFloat(el.value) > maxA) {
        el.value = maxA;
        if (els[lab]) els[lab].textContent = parseFloat(el.value).toFixed(1) + " A";
      }
    }
  );

  // When the operator selects a different line, re-seed the demo to that line's standards.
  if (state.simLineName !== twin.active_line) {
    state.simLineName = twin.active_line;
    const base = Math.max(1, Math.round(staticA * 0.6));
    [["simPhaseA", "simPhaseAV"], ["simPhaseB", "simPhaseBV"], ["simPhaseC", "simPhaseCV"]].forEach(
      ([id, lab]) => {
        const el = els[id];
        if (!el) return;
        el.value = Math.min(base, maxA);
        if (els[lab]) els[lab].textContent = parseFloat(el.value).toFixed(1) + " A";
      }
    );
    [els.simVA, els.simVB, els.simVC].forEach((el) => {
      if (el) el.value = Math.round(phaseV);
    });
  }

  if (els.simLineMeta) {
    els.simLineMeta.textContent =
      "Selected line: " + twin.active_line + " — " + voltageKv + " kV, static " +
      staticA + " A, max " + maxTemp + " °C. Conditions use this line's standards.";
  }
}

function renderSimulation(rec) {
  if (!rec || rec.phase_a_current == null) return;
  if (els.simIA) els.simIA.textContent = Number(rec.phase_a_current).toFixed(2) + " A";
  if (els.simIB) els.simIB.textContent = Number(rec.phase_b_current).toFixed(2) + " A";
  if (els.simIC) els.simIC.textContent = Number(rec.phase_c_current).toFixed(2) + " A";
  if (els.simVVA) els.simVVA.textContent = rec.phase_a_voltage != null ? Number(rec.phase_a_voltage).toFixed(1) + " V" : "-- V";
  if (els.simVVB) els.simVVB.textContent = rec.phase_b_voltage != null ? Number(rec.phase_b_voltage).toFixed(1) + " V" : "-- V";
  if (els.simVVC) els.simVVC.textContent = rec.phase_c_voltage != null ? Number(rec.phase_c_voltage).toFixed(1) + " V" : "-- V";
  if (els.simP) els.simP.textContent = formatPower(rec.power_w);
  if (els.simV) els.simV.textContent = "avg " + Number(rec.voltage_v || 0).toFixed(0) + " V";
  if (els.simT) els.simT.textContent = Number(rec.conductor_temp).toFixed(1) + " deg C";
  if (els.simDyn) els.simDyn.textContent = "DLR " + Number(rec.dynamic_rating).toFixed(1) + " A";
  if (els.simSag) {
    els.simSag.textContent = rec.sag_m == null
      ? "sag -- m"
      : "sag " + Number(rec.sag_m).toFixed(2) + " m";
  }
  if (els.simStatus) {
    const st = rec.status || "--";
    els.simStatus.textContent = st;
    els.simStatus.className =
      "metric-value " +
      (st === "CRITICAL" ? "accent-bad" : st === "WARNING" ? "accent-warn" : "accent-good");
  }
}

async function sendSimulation() {
  if (els.btnSimSend) els.btnSimSend.disabled = true;
  try {
    const res = await fetch("/api/simulation/telemetry", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(simValues()),
    });
    if (!res.ok) throw new Error("simulation POST failed: " + res.status);
    renderSimulation(await res.json());
  } catch (err) {
    /* keep simulation failures local to its section */
  } finally {
    if (els.btnSimSend) els.btnSimSend.disabled = false;
  }
}

function toggleSimStream() {
  if (state.simStreamTimer) {
    clearInterval(state.simStreamTimer);
    state.simStreamTimer = null;
    els.btnSimStream.innerHTML = '<i class="fa-solid fa-play"></i> Auto Stream';
    return;
  }
  state.simStreamTimer = setInterval(sendSimulation, 4000);
  els.btnSimStream.innerHTML = '<i class="fa-solid fa-pause"></i> Stop Stream';
}

async function loadSimulation() {
  try {
    const rec = await getJSON("/api/simulation/latest");
    renderSimulation(rec);
  } catch (err) {
    /* simulation is best-effort */
  }
}

/* ----------------------- init ----------------------- */
function init() {
  initCharts();
  updateClock();
  setInterval(updateClock, 1000);

  els.btnLineApply.addEventListener("click", applyLine);

  // 3-phase simulation controls
  bindSimSlider(els.simPhaseA, els.simPhaseAV, " A", 1);
  bindSimSlider(els.simPhaseB, els.simPhaseBV, " A", 1);
  bindSimSlider(els.simPhaseC, els.simPhaseCV, " A", 1);
  bindSimSlider(els.simAmbient, els.simAmbientV, " deg C", 1);
  bindSimSlider(els.simWind, els.simWindV, " m/s", 1);
  if (els.btnSimSend) els.btnSimSend.addEventListener("click", sendSimulation);
  if (els.btnSimStream) els.btnSimStream.addEventListener("click", toggleSimStream);
  loadSimulation();
  setInterval(loadSimulation, 6000);

  // Alarm sound toggle (browsers require a user gesture before audio)
  if (els.soundToggle) {
    els.soundToggle.addEventListener("click", toggleSound);
  }
  updateSoundButton();
  document.addEventListener("pointerdown", ensureAudio, { passive: true });
  document.addEventListener("keydown", ensureAudio);

  // AI assistant chat
  els.chatSend.addEventListener("click", () => {
    askAssistant(els.chatInput.value);
    els.chatInput.value = "";
  });
  els.chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      askAssistant(els.chatInput.value);
      els.chatInput.value = "";
    }
  });
  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => askAssistant(chip.dataset.q));
  });

  loadAll();
  setInterval(loadAll, REFRESH_MS);
  loadLines();
  loadNationalNetwork();
  loadAi();
  setInterval(loadAi, 6000);
}

document.addEventListener("DOMContentLoaded", init);
