// On-screen integrity checks for the candidate page.
//
// Everything here runs INSIDE the candidate's browser (Google MediaPipe). No video is streamed to any AI.
// Only short event notes (type, time, duration) and a few small snapshots of flagged moments are uploaded
// with each answer, for a recruiter to review. Nothing here identifies the person (no face recognition,
// no face templates are stored) and nothing here feeds into the score.

const MP_VERSION = "0.10.14";
const MP_BUNDLE = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${MP_VERSION}/vision_bundle.mjs`;
const MP_WASM = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${MP_VERSION}/wasm`;
const FACE_MODEL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task";
const OBJECT_MODEL = "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/int8/1/efficientdet_lite0.tflite";

// Thresholds (tuned to be forgiving: people naturally glance away to think).
const T = {
  frameMs: 200,            // face check ~5 times a second
  objectMs: 1500,          // phone / person check every 1.5 s
  lookAwayMs: 3000,        // eyes away for 3 s
  headTurnMs: 3000,        // head turned for 3 s
  noFaceMs: 2000,
  multiFaceMs: 1000,
  phoneMs: 2500,
  voiceNoLipsMs: 3000,
  silenceMs: 15000,
  gazeSide: 0.45, gazeDown: 0.55, gazeUp: 0.5,
  headYaw: 30, headPitch: 25,
  maxSnapshots: 6,
  maxPerType: 25,
};
const SNAP_TYPES = new Set(["no_face", "multiple_faces", "phone", "looked_away", "head_turned", "voice_no_lips", "reading_pattern"]);

const P = {
  status: "off",          // off | loading | ready | unavailable
  face: null, obj: null,
  video: null, analyser: null,
  timer: null, lastObject: 0,
  mode: "idle",           // idle | check | record
  active: false,          // a question is on screen (browser events count)
  takeStart: 0,
  takeEvents: [], browserEvents: [], snapshots: 0,
  cond: {}, gazeHist: [], jawHist: [], levels: [],
  lastPhone: false, lastPersons: 0, lastReading: 0,
  onCheck: null,          // callback(faceCount) during the device check
};

// ---------- loading ----------
async function load() {
  if (P.status === "ready" || P.status === "loading") return P.status;
  P.status = "loading";
  try {
    const { FilesetResolver, FaceLandmarker, ObjectDetector } = await import(MP_BUNDLE);
    const files = await FilesetResolver.forVisionTasks(MP_WASM);
    const make = async delegate => {
      P.face = await FaceLandmarker.createFromOptions(files, {
        baseOptions: { modelAssetPath: FACE_MODEL, delegate }, runningMode: "VIDEO", numFaces: 3,
        outputFaceBlendshapes: true, outputFacialTransformationMatrixes: true,
      });
      P.obj = await ObjectDetector.createFromOptions(files, {
        baseOptions: { modelAssetPath: OBJECT_MODEL, delegate }, runningMode: "VIDEO", scoreThreshold: 0.45, maxResults: 6,
      });
    };
    try { await make("GPU"); } catch { await make("CPU"); }
    P.status = "ready";
  } catch (e) {
    console.warn("Camera checks unavailable:", e);
    P.status = "unavailable";
  }
  return P.status;
}

function attach(stream, analyser) {
  const v = document.createElement("video");
  v.muted = true; v.playsInline = true; v.srcObject = stream;
  v.play().catch(() => {});
  P.video = v;
  P.analyser = analyser;
  clearInterval(P.timer);
  P.timer = setInterval(tick, T.frameMs);
}

// ---------- helpers ----------
const now = () => performance.now();
const secs = ms => Math.max(0, Math.round((ms - P.takeStart) / 100) / 10);

function snapshot() {
  if (!P.video || !P.video.videoWidth || P.snapshots >= T.maxSnapshots) return undefined;
  const c = document.createElement("canvas");
  c.width = 192; c.height = 108;
  c.getContext("2d").drawImage(P.video, 0, 0, c.width, c.height);
  P.snapshots++;
  return c.toDataURL("image/jpeg", 0.6);
}

function addTakeEvent(type, startMs, extra = {}) {
  if (P.takeEvents.filter(e => e.type === type).length >= T.maxPerType) return null;
  const ev = { type, t: secs(startMs), d: null, ...extra };
  if (SNAP_TYPES.has(type)) ev.snap = snapshot();
  P.takeEvents.push(ev);
  return ev;
}

// A condition must hold for `minMs` before it becomes an event; the event's duration is filled in when it ends.
function sustained(key, active, t, minMs) {
  const c = P.cond[key] || (P.cond[key] = { since: null, ev: null });
  if (active) {
    if (c.since === null) c.since = t;
    if (!c.ev && t - c.since >= minMs) c.ev = addTakeEvent(key, c.since) || { skipped: true };
  } else if (c.since !== null) {
    if (c.ev && !c.ev.skipped) c.ev.d = Math.round((t - c.since) / 100) / 10;
    c.since = null; c.ev = null;
  }
}

function closeAll(t) { Object.keys(P.cond).forEach(k => sustained(k, false, t, 0)); }

function audioLevel() {
  if (!P.analyser) return 0;
  const buf = new Float32Array(P.analyser.fftSize);
  P.analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (const x of buf) sum += x * x;
  return Math.sqrt(sum / buf.length);
}

function headAngles(matrix) {
  // 4x4 column-major transform; take the rotation part.
  const d = matrix.data;
  const yaw = Math.asin(Math.max(-1, Math.min(1, -d[2]))) * 180 / Math.PI;
  const pitch = Math.atan2(d[6], d[10]) * 180 / Math.PI;
  return { yaw, pitch };
}

function percentile(arr, p) {
  if (!arr.length) return 0;
  const s = [...arr].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.floor(s.length * p))];
}

// ---------- main loop ----------
function tick() {
  if (P.status !== "ready" || P.mode === "idle" || !P.video || P.video.readyState < 2 || !P.video.videoWidth) return;
  const t = now();
  let res;
  try { res = P.face.detectForVideo(P.video, t); } catch { return; }
  const faces = res.faceLandmarks.length;

  if (P.mode === "check") { if (P.onCheck) P.onCheck(faces); return; }

  // ----- objects (phone / extra people), less often -----
  if (t - P.lastObject >= T.objectMs) {
    P.lastObject = t;
    try {
      const o = P.obj.detectForVideo(P.video, t);
      const cats = o.detections.map(d => d.categories[0]).filter(Boolean);
      P.lastPhone = cats.some(c => c.categoryName === "cell phone" && c.score >= 0.5);
      P.lastPersons = cats.filter(c => c.categoryName === "person" && c.score >= 0.6).length;
    } catch { /* ignore one bad frame */ }
  }

  sustained("no_face", faces === 0, t, T.noFaceMs);
  sustained("multiple_faces", faces > 1 || P.lastPersons > 1, t, T.multiFaceMs);
  sustained("phone", P.lastPhone, t, T.phoneMs);

  // ----- audio -----
  const level = audioLevel();
  P.levels.push(level);
  const floor = percentile(P.levels.slice(-150), 0.2);
  const speaking = level > Math.max(0.02, floor * 2.5);
  sustained("long_silence", !speaking, t, T.silenceMs);

  if (faces >= 1) {
    const bs = {};
    for (const c of res.faceBlendshapes[0]?.categories || []) bs[c.categoryName] = c.score;
    const h = ((bs.eyeLookOutLeft || 0) + (bs.eyeLookInRight || 0) - (bs.eyeLookInLeft || 0) - (bs.eyeLookOutRight || 0)) / 2;
    const down = ((bs.eyeLookDownLeft || 0) + (bs.eyeLookDownRight || 0)) / 2;
    const up = ((bs.eyeLookUpLeft || 0) + (bs.eyeLookUpRight || 0)) / 2;
    const { yaw, pitch } = res.facialTransformationMatrixes?.[0] ? headAngles(res.facialTransformationMatrixes[0]) : { yaw: 0, pitch: 0 };
    const headAway = Math.abs(yaw) > T.headYaw || Math.abs(pitch) > T.headPitch;
    const eyesAway = Math.abs(h) > T.gazeSide || down > T.gazeDown || up > T.gazeUp;

    sustained("head_turned", headAway, t, T.headTurnMs);
    sustained("looked_away", eyesAway && !headAway, t, T.lookAwayMs);

    // Reading pattern: many left-right eye sweeps in ~8 s while the head stays still.
    P.gazeHist.push({ t, h, yaw });
    P.gazeHist = P.gazeHist.filter(g => t - g.t <= 8000);
    if (t - P.lastReading > 20000 && P.gazeHist.length > 25) {
      let flips = 0, dir = 0, anchor = P.gazeHist[0].h;
      for (const g of P.gazeHist) {
        const delta = g.h - anchor;
        if (Math.abs(delta) >= 0.15) {
          const nd = Math.sign(delta);
          if (dir && nd !== dir) flips++;
          dir = nd; anchor = g.h;
        }
      }
      const yaws = P.gazeHist.map(g => g.yaw);
      const steady = Math.max(...yaws) - Math.min(...yaws) < 10;
      if (flips >= 8 && steady) { P.lastReading = t; addTakeEvent("reading_pattern", t - 8000, { d: 8 }); }
    }

    // Voice heard while the lips aren't moving (someone off-camera speaking?).
    P.jawHist.push({ t, j: Math.max(bs.jawOpen || 0, (bs.mouthFunnel || 0) * 0.5) });
    P.jawHist = P.jawHist.filter(x => t - x.t <= 2000);
    const js = P.jawHist.map(x => x.j);
    const lipsMoving = js.length > 3 && Math.max(...js) - Math.min(...js) > 0.06;
    sustained("voice_no_lips", faces === 1 && speaking && !lipsMoving, t, T.voiceNoLipsMs);
  } else {
    sustained("head_turned", false, t, 0);
    sustained("looked_away", false, t, 0);
    sustained("voice_no_lips", false, t, 0);
  }
}

// ---------- public API ----------
function startCheck(cb) { P.onCheck = cb; if (P.mode === "idle") P.mode = "check"; }
function stopCheck() { P.onCheck = null; if (P.mode === "check") P.mode = "idle"; }

function startQuestion() { P.active = true; P.browserEvents = []; P.takeEvents = []; P.snapshots = 0; }
function endQuestion() { P.active = false; }

function startTake() {
  P.mode = "record";
  P.takeStart = now();
  P.takeEvents = []; P.snapshots = P.browserEvents.filter(e => e.snap).length;
  P.cond = {}; P.gazeHist = []; P.jawHist = []; P.levels = []; P.lastPhone = false; P.lastPersons = 0; P.lastObject = 0;
}

function stopTake() {
  const t = now();
  closeAll(t);
  // Background noise: the quietest moments of the answer are still loud.
  const floor = percentile(P.levels, 0.2);
  if (P.levels.length > 20 && floor > 0.05) P.takeEvents.push({ type: "noisy", t: 0, d: null });
  P.mode = "idle";
}

// Browser events (full screen, copy/paste, focus). Time is relative to the current recording, or null if not recording.
function log(type) {
  if (!P.active) return;
  const list = P.browserEvents;
  if (list.filter(e => e.type === type).length >= T.maxPerType) return;
  list.push({ type, t: P.mode === "record" ? secs(now()) : null, d: null });
}

// What gets uploaded with an answer.
function collect() {
  return { status: P.status, events: [...P.takeEvents, ...P.browserEvents] };
}

window.Proctor = { load, attach, startCheck, stopCheck, startQuestion, endQuestion, startTake, stopTake, log, collect,
  get status() { return P.status; } };
