import { SweepVoice, speakSummary, unlockAudioContext } from "./voice.js";

const byId = id => document.getElementById(id);
const app = byId("app");
const preview = byId("preview");
const status = (id, text) => {
  const el = byId(id);
  if (el) el.textContent = text;
};
let current = null;
let captureTicker = null;
let processingTicker = null;
let processingInFlight = false;

const SCREEN_TITLES = {
  setup: "Assessment setup",
  capture: "Live sweep",
  processing: "Processing",
  report: "Report ready",
};

const VOICE_STATE_LABELS = {
  connecting: "Connecting",
  listening: "Listening",
  speaking: "Speaking",
  disconnected: "Disconnected",
  unavailable: "Unavailable",
};

function formatClock(ms) {
  const secs = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(secs / 60);
  const rem = secs % 60;
  return `${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
}

function setScreen(name) {
  app.dataset.screen = name;
  status("header-badge", SCREEN_TITLES[name] || name);
  byId("header-timer").hidden = name !== "capture";
  byId("processing-timer-wrap").hidden = name !== "processing";
  if (name === "processing") {
    const badge = byId("status-badge");
    badge.className = "badge badge-info";
    badge.textContent = "Processing";
  }
}

function startCaptureTimer(startedAt) {
  clearInterval(captureTicker);
  status("header-timer", "00:00");
  captureTicker = setInterval(() => {
    status("header-timer", formatClock(performance.now() - startedAt));
  }, 500);
}

function stopCaptureTimer() {
  clearInterval(captureTicker);
  captureTicker = null;
}

function startProcessingTimer() {
  clearInterval(processingTicker);
  const startedAt = performance.now();
  status("processing-elapsed", "00:00");
  processingTicker = setInterval(() => {
    status("processing-elapsed", formatClock(performance.now() - startedAt));
  }, 500);
}

function stopProcessingTimer() {
  clearInterval(processingTicker);
  processingTicker = null;
}

function setVoiceState(state) {
  const dot = byId("voice-indicator");
  if (dot) dot.dataset.state = state;
  status("voice-state-label", VOICE_STATE_LABELS[state] || state);
  const micBtn = byId("mic-toggle");
  if (micBtn) {
    micBtn.disabled = !current || current.end || state === "unavailable" || state === "disconnected";
  }
}

function setStageState(stage, state) {
  const row = byId("pipeline-steps")?.querySelector(`[data-stage="${stage}"]`);
  if (row) row.dataset.state = state;
}

function resetStages() {
  for (const row of byId("pipeline-steps")?.querySelectorAll("li") || []) {
    row.dataset.state = "pending";
  }
  byId("processing-warnings").replaceChildren();
  byId("processing-warnings").hidden = true;
  byId("processing-actions").hidden = true;
}

function addProcessingWarning(text) {
  const box = byId("processing-warnings");
  const p = document.createElement("p");
  p.style.margin = "0.2rem 0";
  p.textContent = text;
  box.append(p);
  box.hidden = false;
}

function updateQualityBadge(quality) {
  const badge = byId("quality-badge");
  if (!badge) return;
  if (!quality) {
    badge.className = "stat-pill stat-pill-neutral";
    badge.textContent = "Awaiting frame";
    return;
  }
  const sharpness = typeof quality.sharpness === "number" ? ` (${Math.round(quality.sharpness)})` : "";
  if (quality.blurred) {
    badge.className = "stat-pill stat-pill-warn";
    badge.textContent = `Blurred${sharpness}`;
  } else {
    badge.className = "stat-pill stat-pill-ok";
    badge.textContent = `Sharp${sharpness}`;
  }
}

async function request(path, options, timeout = 20000) {
  const response = await fetch(path, { ...options, signal: AbortSignal.timeout(timeout) });
  if (!response.ok) throw new Error("Server returned HTTP " + response.status);
  return response.json();
}

function postJSON(path, body) {
  return request(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
  });
}

function showItemPricing(base, packet) {
  const container = byId("item-pricing");
  container.replaceChildren();
  if (packet.sweep.country !== "IN" || packet.sweep.currency !== "INR") {
    container.hidden = true;
    return;
  }
  let hasControls = false;
  for (const item of packet.items) {
    if (item.category !== "cup" || !item.bbox_xyxy) continue;
    hasControls = true;
    const line = document.createElement("p");
    const evidence = document.createElement("a");
    evidence.href = `${base}/${item.frame_ref}`;
    evidence.target = "_blank";
    evidence.rel = "noopener";
    evidence.textContent = "Open cup evidence";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-secondary btn-sm";
    button.textContent = "Confirm plain white ceramic mug and check prices";
    const result = document.createElement("span");
    result.setAttribute("role", "status");
    const crop = document.createElement("canvas");
    crop.hidden = true;
    crop.setAttribute("aria-label", "Detected cup crop");
    const image = new Image();
    image.onload = () => {
      const [x1, y1, x2, y2] = item.bbox_xyxy;
      crop.width = 72;
      crop.height = Math.max(24, Math.round(72 * (y2 - y1) / Math.max(1, x2 - x1)));
      crop.getContext("2d").drawImage(image, x1, y1, x2 - x1, y2 - y1, 0, 0, crop.width, crop.height);
      crop.hidden = false;
    };
    image.src = evidence.href;
    button.onclick = async () => {
      button.disabled = true;
      result.textContent = " Checking local listings…";
      try {
        const priced = await postJSON(`${base}/items/${item.id}/value`, { profile: "plain white ceramic mug" });
        const { low, high } = priced.replacement_cost;
        result.textContent = low === null ? ` ${priced.valuation_review}` : ` INR ${low.toFixed(2)}–${high.toFixed(2)}. Download the updated claim packet.`;
      } catch {
        result.textContent = " Valuation could not be saved. The claim packet is still available.";
      } finally {
        button.disabled = false;
      }
    };
    line.append(crop, " ", evidence, " ", button, result);
    container.append(line);
  }
  container.hidden = !hasControls;
}

function moneyText(amount, currency) {
  return typeof amount === "number" ? `${currency} ${amount.toFixed(2)}` : "Unknown";
}

function renderOfferBox(title, offer, currency) {
  const box = document.createElement("div");
  box.className = "offer-box";
  const heading = document.createElement("strong");
  heading.textContent = title;
  box.append(heading);
  if (!offer || offer.amount == null) {
    const empty = document.createElement("span");
    empty.className = "muted-note";
    empty.textContent = offer?.reason || "No verified matching offer found.";
    box.append(empty);
    return box;
  }
  const priceLine = document.createElement("div");
  const cur = offer.currency || currency;
  const converted = offer.converted ? " (converted)" : "";
  priceLine.textContent = `${cur} ${Number(offer.amount).toFixed(2)}${converted} · ${offer.condition || "Condition unspecified"}`;
  const provLine = document.createElement("div");
  provLine.className = "muted-note";
  const dateText = offer.retrieved_at ? new Date(offer.retrieved_at).toLocaleDateString() : "date unrecorded";
  provLine.textContent = `${offer.seller || "Source unspecified"} · retrieved ${dateText}`;
  box.append(priceLine, provLine);
  if (offer.url) {
    const link = document.createElement("a");
    link.href = offer.url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "View listing";
    box.append(link);
  }
  return box;
}

function makeEvidenceLink(base, frameRef, label = "Open evidence frame") {
  const link = document.createElement("a");
  link.href = `${base}/${frameRef}`;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = label;
  return link;
}

function statusBadge(statusValue) {
  const span = document.createElement("span");
  if (statusValue === "identified" || statusValue === "priced") {
    span.className = "badge badge-ok";
  } else if (statusValue === "needs_appraisal" || statusValue === "unidentified" || statusValue === "range") {
    span.className = "badge badge-warn";
  } else {
    span.className = "badge badge-neutral";
  }
  span.textContent = (statusValue || "unpriced").replaceAll("_", " ");
  return span;
}

function incompleteReasons(packet) {
  const markers = ["fallback", "partial", "429", "503", "504", "readtimeout", "timeout", "unavailable"];
  return (packet.review_queue || []).filter(row => {
    const text = (row.reason || "").toLowerCase();
    return markers.some(token => text.includes(token));
  });
}

function renderReport(base, packet, extraWarnings = []) {
  const { sweep, totals, room } = packet;
  const currency = sweep.currency;
  const frameWord = packet.frames.length === 1 ? "frame" : "frames";
  status("report-meta", `Sweep ${sweep.id.slice(0, 8)} · ${sweep.country} / ${currency} · ${packet.frames.length} evidence ${frameWord}`);

  const visionFailures = incompleteReasons(packet);
  const isIncomplete = visionFailures.length > 0 || extraWarnings.length > 0;
  const incompleteBanner = byId("report-incomplete-banner");
  if (incompleteBanner) {
    if (isIncomplete) {
      const detail = visionFailures[0]?.reason || extraWarnings[0] || "";
      incompleteBanner.textContent = `Incomplete assessment: automated recognition or pricing was partial or unavailable. ${detail}`.trim();
      incompleteBanner.hidden = false;
    } else {
      incompleteBanner.textContent = "";
      incompleteBanner.hidden = true;
    }
  }

  const badge = byId("status-badge");
  if (isIncomplete) {
    badge.className = "badge badge-err";
    badge.textContent = "Incomplete assessment";
  } else if (packet.review_queue.length > 0 || totals.excluded_from_totals > 0) {
    badge.className = "badge badge-warn";
    badge.textContent = "Review required";
  } else {
    badge.className = "badge badge-ok";
    badge.textContent = "Assessment verified";
  }

  const hasBooks = totals.book_count > 0;
  const hasIncludedNew = totals.books_replacement_cost > 0 || totals.items_replacement_cost_high > 0;
  if (!hasBooks && !packet.items.length) {
    status("kpi-new-value", `${currency} 0.00`);
    status("kpi-new-note", "No physical items recorded");
  } else if (!hasIncludedNew && totals.excluded_from_totals > 0) {
    status("kpi-new-value", "Unpriced");
    status("kpi-new-note", `${totals.excluded_from_totals} lines excluded pending pricing or appraisal`);
  } else {
    const itemRangeNote = totals.items_replacement_cost_high > 0
      ? ` + items ${moneyText(totals.items_replacement_cost_low, currency)}–${moneyText(totals.items_replacement_cost_high, currency)}`
      : "";
    status("kpi-new-value", moneyText(totals.books_replacement_cost, currency));
    status("kpi-new-note", `${totals.excluded_from_totals} lines excluded from totals${itemRangeNote}`);
  }

  if (totals.books_used_value > 0) {
    status("kpi-used-value", moneyText(totals.books_used_value, currency));
    status("kpi-used-note", "Verified local used-market total");
  } else {
    status("kpi-used-value", hasBooks ? "Unavailable" : `${currency} 0.00`);
    status("kpi-used-note", hasBooks ? "No verified used-market offers included" : "No physical books recorded");
  }

  const bookWord = totals.book_count === 1 ? "book" : "books";
  const itemWord = packet.items.length === 1 ? "item" : "items";
  status("kpi-count-value", `${totals.book_count} ${bookWord} · ${packet.items.length} ${itemWord}`);
  const dupNote = totals.duplicate_candidates_excluded
    ? ` · ${totals.duplicate_candidates_excluded} duplicate review`
    : "";
  status("kpi-count-note", `${totals.books_identified} identified · ${totals.books_unidentified} unidentified${dupNote}`);
  status("kpi-review-value", String(packet.review_queue.length));
  status("kpi-review-note", packet.review_queue.length ? "Inspect items before claim submission" : "No exceptions flagged");

  // Book inventory accordion (includes identified, unidentified, needs_appraisal)
  status("books-section-count", String(packet.books.length));
  const booksRoot = byId("report-books");
  booksRoot.replaceChildren();
  if (!packet.books.length) {
    const p = document.createElement("p");
    p.className = "muted-note";
    p.textContent = "No physical books reconciled in this sweep.";
    booksRoot.append(p);
  } else {
    for (const book of packet.books) {
      const card = document.createElement("article");
      card.className = "record-card";
      const top = document.createElement("div");
      top.className = "record-top";
      const title = document.createElement("h3");
      title.className = "record-title";
      title.textContent = book.title || "Unidentified book";
      top.append(title, statusBadge(book.status));

      const meta = document.createElement("div");
      meta.className = "record-meta";
      const dims = book.spine_height_cm != null && book.spine_thickness_cm != null
        ? `${book.spine_height_cm.toFixed(2)} × ${book.spine_thickness_cm.toFixed(2)} cm`
        : "Dimensions uncalibrated";
      const engineModel = book.spine_reading?.model || book.spine_reading?.engine || "Local capture";
      meta.textContent = [
        `Author: ${book.author || "Unknown"}`,
        `ISBN: ${book.isbn || "Unknown"}`,
        dims,
        `Source: ${engineModel}`,
      ].join(" · ");

      const offers = document.createElement("div");
      offers.className = "offer-grid";
      offers.append(
        renderOfferBox("New replacement", book.replacement_cost, currency),
        renderOfferBox("Used market", book.used_value, currency),
      );
      const bookViews = book.observations?.length || 1;
      card.append(top, meta, offers, makeEvidenceLink(base, book.frame_ref, `Open primary frame (${bookViews} ${bookViews === 1 ? "view" : "views"})`));
      booksRoot.append(card);
    }
  }

  // Non-book inventory accordion
  status("items-section-count", String(packet.items.length));
  const itemsRoot = byId("report-items");
  itemsRoot.replaceChildren();
  if (!packet.items.length) {
    const p = document.createElement("p");
    p.className = "muted-note";
    p.textContent = "No non-book items recorded in this sweep.";
    itemsRoot.append(p);
  } else {
    for (const item of packet.items) {
      const card = document.createElement("article");
      card.className = "record-card";
      const top = document.createElement("div");
      top.className = "record-top";
      const title = document.createElement("h3");
      title.className = "record-title";
      title.textContent = item.category || "Unclassified item";
      top.append(title, statusBadge(item.status));
      const meta = document.createElement("div");
      meta.className = "record-meta";
      const range = item.replacement_cost?.low != null
        ? `${currency} ${item.replacement_cost.low.toFixed(2)}–${item.replacement_cost.high.toFixed(2)}`
        : item.valuation_review || "Unpriced";
      meta.textContent = [
        `Brand/model: ${item.brand_model || "Unknown"}`,
        `Value: ${range}`,
        `Detector: ${item.model || item.category_source || "Unknown"}`,
      ].join(" · ");
      const itemViews = item.observations?.length || 1;
      card.append(top, meta, makeEvidenceLink(base, item.frame_ref, `Open item frame (${itemViews} ${itemViews === 1 ? "view" : "views"})`));
      itemsRoot.append(card);
    }
  }

  // Room & shelving measurements accordion
  const measRoot = byId("report-measurements");
  measRoot.replaceChildren();
  const roomBadge = byId("room-section-badge");
  const measLines = [];
  if (room.floor_area_m2 != null && room.wall_area_m2 != null) {
    roomBadge.className = "badge badge-ok";
    roomBadge.textContent = `${room.floor_area_m2.toFixed(2)} m² floor`;
    measLines.push(
      `Floor area: ${room.floor_area_m2.toFixed(3)} m² (${room.floor_area_ft2.toFixed(2)} ft²).`,
      `Gross wall area (includes openings): ${room.wall_area_m2.toFixed(3)} m² (${room.wall_area_ft2.toFixed(2)} ft²).`
    );
  } else {
    roomBadge.className = "badge badge-neutral";
    roomBadge.textContent = "Unmeasured";
    measLines.push(room.geometry_review_reason || "Room floor and wall areas are currently unmeasured.");
  }
  if (totals.shelf_run_m != null || room.shelved_wall_area_m2 != null) {
    measLines.push(
      `Shelving: ${totals.shelf_run_m != null ? totals.shelf_run_m.toFixed(3) + " m run" : "run unmeasured"}, `
      + `${room.shelved_wall_area_m2 != null ? room.shelved_wall_area_m2.toFixed(3) + " m² area" : "area unmeasured"}.`
    );
  } else {
    measLines.push("Shelving dimensions have not been calibrated yet.");
  }
  for (const line of measLines) {
    const p = document.createElement("p");
    p.className = "muted-note";
    p.textContent = line;
    measRoot.append(p);
  }

  // Review queue accordion
  status("review-section-count", String(packet.review_queue.length));
  const revRoot = byId("report-reviews");
  revRoot.replaceChildren();
  if (!packet.review_queue.length) {
    const p = document.createElement("p");
    p.className = "muted-note";
    p.textContent = "No review items flagged for this sweep.";
    revRoot.append(p);
  } else {
    for (const rev of packet.review_queue) {
      const row = document.createElement("div");
      row.className = "review-item";
      const reason = document.createElement("span");
      reason.textContent = rev.reason;
      row.append(reason);
      const ref = rev.evidence?.frame_ref || rev.frame_ref;
      if (ref) row.append(makeEvidenceLink(base, ref, "View evidence"));
      revRoot.append(row);
    }
  }
}

async function cameraFrame() {
  const width = preview.videoWidth;
  const height = preview.videoHeight;
  if (!width || !height || preview.readyState < 2) throw new Error("Camera frame unavailable");
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const capturedAt = new Date().toISOString();
  canvas.getContext("2d").drawImage(preview, 0, 0, width, height);
  const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", 0.94));
  if (!blob) throw new Error("Camera image encoding failed");
  return { id: crypto.randomUUID(), capturedAt, width, height, blob };
}

async function saveFrame(session) {
  byId("retry").hidden = true;
  byId("upload-alert").hidden = true;
  status("upload", "Uploading frame…");
  const startedAt = performance.now();
  try {
    // A retry reuses both the bytes and the ID, including after a lost acknowledgement.
    const frame = session.pending ??= await cameraFrame();
    const form = new FormData();
    form.append("image", frame.blob, "frame.jpg");
    form.append("frame_id", frame.id);
    form.append("captured_at", frame.capturedAt);
    const ack = await request(session.base + "/frames", { method: "POST", body: form });
    if (ack.id !== frame.id || ack.frame_ref !== "frames/" + frame.id + ".jpg" ||
        ack.width_px !== frame.width || ack.height_px !== frame.height) {
      throw new Error("Frame acknowledgement does not match the submitted image");
    }
    const uploadMs = Math.round(performance.now() - startedAt);
    session.pending = null;
    const link = document.createElement("a");
    link.href = session.base + "/" + ack.frame_ref;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = ack.width_px + " × " + ack.height_px + " · " + new Date(ack.captured_at).toLocaleTimeString();
    const item = document.createElement("li");
    item.append(link);
    byId("frames").prepend(item);
    const count = byId("frames").children.length;
    status("frame-count-pill", `${count} ${count === 1 ? "frame" : "frames"}`);
    const nextInterval = session.end ? null : 4000;
    session.timing = { uploadMs, nextIntervalMs: nextInterval, blurRecapture: false };
    window.__lastCaptureTiming = session.timing;
    status(
      "upload",
      nextInterval === null
        ? `Saved frames: ${count} (${uploadMs} ms)`
        : `Saved frames: ${count} (${uploadMs} ms, next ${(nextInterval / 1000).toFixed(1)} s)`,
    );
    session.analysis = (session.analysis || Promise.resolve()).then(() => analyze(session, ack));
    if (!session.end) scheduleCapture(session, nextInterval);
  } catch (error) {
    status("upload", "Frame upload unconfirmed. " + error.message + ".");
    byId("retry").hidden = Boolean(session.end);
    byId("upload-alert").hidden = Boolean(session.end);
  }
}

async function analyzeSavedFrame(session, frame) {
  const result = await request(session.base + "/analysis/" + frame.id, { method: "POST" });
  session.analyzed.add(frame.id);
  return result;
}

async function analyze(session, frame) {
  try {
    if (current === session) status("analysis-status", "Analyzing saved frame…");
    const result = await analyzeSavedFrame(session, frame);
    updateQualityBadge(result.quality);
    const url = session.base + "/" + result.frame.frame_ref;
    const image = new Image();
    image.src = url;
    await image.decode();
    if (current !== session) return;
    session.lastView = { result, image };
    renderAnalysis(session);
    status("analysis-status", "Provisional observations excluded from claim totals.");
    if (session.end) return;
    if (session.recaptureSource && session.recaptureSource !== frame.id) {
      status("recapture-status", result.quality?.blurred
        ? "Recapture saved and analyzed. The new view still looks blurred."
        : "Recapture saved and analyzed.");
      session.recaptureSource = null;
    }
    const recapture = !!result.quality?.blurred && performance.now() >= session.nextRecaptureAt;
    if (recapture) {
      session.nextRecaptureAt = performance.now() + 12000;
      session.recaptureSource = frame.id;
      status("recapture-status", "That view looks blurred. Hold the camera steady while I take another frame.");
      session.timing = { ...(session.timing || {}), nextIntervalMs: 2500, blurRecapture: true };
      window.__lastCaptureTiming = session.timing;
      scheduleCapture(session, 2500);
    }
    session.voice?.sendView({ type: "view", frame_id: frame.id, recapture });
  } catch (error) {
    if (current === session) status("analysis-status", "Frame analysis unavailable. " + error.message);
  }
}

function renderAnalysis(session) {
  const { result, image } = session.lastView;
  const frame = result.frame;
  const canvas = document.createElement("canvas");
  canvas.width = frame.width_px;
  canvas.height = frame.height_px;
  canvas.style.width = "100%";
  const ctx = canvas.getContext("2d");
  ctx.drawImage(image, 0, 0);
  ctx.strokeStyle = "#00ff64";
  ctx.lineWidth = Math.max(2, canvas.width / 350);
  const books = [...result.books].sort(({ bbox_xyxy: a }, { bbox_xyxy: b }) =>
    (a[0] + a[2]) - (b[0] + b[2]) || a[1] - b[1] || a[0] - b[0] || a[2] - b[2] || a[3] - b[3]
  );
  let visible = 0;
  const fontSize = Math.max(21, canvas.width / 30);
  ctx.font = `bold ${fontSize}px sans-serif`;
  books.forEach(({ bbox_xyxy: box }, index) => {
    const sameBox = candidate => candidate.every((value, i) => value === box[i]);
    const excluded = result.excluded_books?.some(sameBox) || session.exclusions.some(row => row.frame_id === frame.id && sameBox(row.bbox_xyxy));
    if (excluded) return;
    visible++;
    const [x1, y1, x2, y2] = box;
    ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
    const label = String(index + 1);
    ctx.fillStyle = "#174331";
    ctx.fillRect(x1, y1, ctx.measureText(label).width + 8, fontSize + 6);
    ctx.fillStyle = "white";
    ctx.fillText(label, x1 + 4, y1 + fontSize);
  });
  const link = document.createElement("a");
  link.href = session.base + "/" + frame.frame_ref;
  link.target = "_blank";
  link.rel = "noopener";
  link.textContent = "Open evidence · " + new Date(frame.captured_at).toLocaleTimeString();
  const count = document.createElement("p");
  count.textContent = "books in this frame: " + visible;
  byId("analysis-result").replaceChildren(count, canvas, link);
}

function guide(session, event) {
  if (current !== session || session.end) return;
  const target = event.purpose === "recapture" ? "recapture-status" : "correction-status";
  status(target, event.message);
  if (event.exclusion) {
    session.exclusions.push(event.exclusion);
    if (session.lastView) renderAnalysis(session);
  }
}

function scheduleCapture(session, interval) {
  clearTimeout(session.timer);
  session.timer = setTimeout(() => capture(session), interval);
}

function capture(session) {
  if (!session || session.end || session.upload) return;
  session.upload = saveFrame(session).finally(() => { session.upload = null; });
}

function stopMedia(session) {
  clearTimeout(session.timer);
  stopCaptureTimer();
  session.voice?.close("Voice ended.", "disconnected");
  session.camera?.getTracks().forEach(track => track.stop());
  preview.srcObject = null;
}

function lockSettings(locked) {
  for (const id of ["country", "currency", "start"]) byId(id).disabled = locked;
}

function resetCaptureUI() {
  byId("frames").replaceChildren();
  byId("analysis-result").replaceChildren();
  byId("item-pricing").replaceChildren();
  byId("item-pricing").hidden = true;
  byId("final-summary").hidden = byId("play-summary").hidden = byId("new-sweep").hidden = true;
  if (byId("report-incomplete-banner")) {
    byId("report-incomplete-banner").textContent = "";
    byId("report-incomplete-banner").hidden = true;
  }
  status("final-summary", "");
  status("report-voice-status", "");
  status("analysis-status", "");
  status("recapture-status", "");
  status("correction-status", "");
  status("frame-count-pill", "0 frames");
  updateQualityBadge(null);
  setVoiceState("connecting");
  byId("mic-toggle").setAttribute("aria-pressed", "false");
  byId("mic-toggle").textContent = "Mic";
  byId("packet").hidden = byId("export").hidden = byId("measure").hidden = byId("retry").hidden = true;
  byId("upload-alert").hidden = true;
  byId("measure-wall").hidden = true;
  byId("measure-shelving").hidden = true;
  resetStages();
}

byId("controls").addEventListener("submit", async event => {
  event.preventDefault();
  if (current) return;
  const session = current = { analyzed: new Set(), exclusions: [], nextRecaptureAt: 0 };
  lockSettings(true);
  resetCaptureUI();
  setScreen("capture");
  status("upload", "Waiting for a camera frame.");
  status("capture", "Allow camera access to start your sweep.");
  status("voice-status", "");
  try {
    try {
      session.voice = new SweepVoice(
        text => status("voice-status", text),
        ev => guide(session, ev),
        state => setVoiceState(state),
      );
    } catch {
      setVoiceState("unavailable");
      status("voice-status", "Voice unavailable. This browser could not start audio.");
    }
    session.camera = await navigator.mediaDevices.getUserMedia({ audio: false, video: {
      facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 }
    } });
    preview.srcObject = session.camera;
    await preview.play();
    const sweep = await postJSON("/api/sweeps", {
      country: byId("country").value, currency: byId("currency").value
    });
    session.base = "/api/sweeps/" + sweep.id;
    session.started = performance.now();
    startCaptureTimer(session.started);
    byId("start").hidden = true;
    byId("end").hidden = byId("end").disabled = false;
    byId("end").textContent = "End sweep";
    status("capture", "Sweep in progress.");
    capture(session);
    try { session.voice?.connect(session.base); }
    catch { session.voice?.close("Voice unavailable. Camera capture continues.", "unavailable"); }
    session.camera.getVideoTracks()[0].onended = () => {
      status("capture", "Camera disconnected. End this sweep to keep the acknowledged frames.");
      clearTimeout(session.timer);
    };
  } catch (error) {
    stopMedia(session);
    current = null;
    lockSettings(false);
    setScreen("setup");
    status("capture", "Sweep could not start. " + error.message);
    status("upload", "No frames captured.");
  }
});

byId("mic-toggle").onclick = () => {
  if (!current?.voice) return;
  const btn = byId("mic-toggle");
  const muted = current.voice.setMuted(btn.getAttribute("aria-pressed") !== "true");
  btn.setAttribute("aria-pressed", String(muted));
  btn.textContent = muted ? "Mic muted" : "Mic";
};

byId("retry").onclick = () => capture(current);

async function runEndPipeline() {
  const session = current;
  if (!session?.base || processingInFlight) return;
  processingInFlight = true;
  const summaryContext = unlockAudioContext(24000);
  session.end ??= { ended_at: new Date().toISOString(), duration_s: (performance.now() - session.started) / 1000 };
  byId("end").disabled = byId("retry").hidden = true;
  byId("retry-end").disabled = true;
  byId("processing-actions").hidden = true;
  stopMedia(session);
  setScreen("processing");
  startProcessingTimer();
  status("capture", "Ending sweep…");
  await session.upload;
  try {
    setStageState("complete", "active");
    if (!session.completed) {
      await postJSON(session.base + "/complete", session.end);
      session.completed = true;
    }
    setStageState("complete", "done");

    setStageState("reconcile", "active");
    status("capture", "Reconciling saved frames…");
    await session.analysis;
    // The server list also covers saved uploads whose acknowledgement was lost.
    const packet = await request(session.base + "/packet");
    for (const frame of packet.frames) {
      if (!session.analyzed.has(frame.id)) await analyzeSavedFrame(session, frame);
    }
    const inventory = await request(session.base + "/reconcile", { method: "POST" }, 210000);
    setStageState("reconcile", "done");
    for (const rev of inventory.review_queue || []) {
      if (rev.ref_id === session.base.split("/").pop() && rev.reason) {
        addProcessingWarning(rev.reason);
      }
    }

    setStageState("identify", "active");
    status("capture", "Reading saved book spines…");
    let finishMessage = "Sweep ended.";
    const stageWarnings = [];
    try {
      await request(session.base + "/identify", { method: "POST" }, 90000);
      setStageState("identify", "done");
    } catch {
      finishMessage = "Sweep ended. Spine reading unavailable.";
      setStageState("identify", "warn");
      stageWarnings.push("Spine identification was unavailable.");
      addProcessingWarning("Spine identification was unavailable; review queue contains fallback entries.");
    }

    setStageState("price", "active");
    if (finishMessage === "Sweep ended.") {
      status("capture", "Checking book prices…");
      try {
        await request(session.base + "/price", { method: "POST" }, 110000);
      } catch {
        finishMessage = "Sweep ended. Book pricing unavailable.";
        setStageState("price", "warn");
        stageWarnings.push("Book price lookup was unavailable.");
        addProcessingWarning("Book price lookup was unavailable.");
      }
    }
    status("capture", "Checking non-book items…");
    try {
      await request(session.base + "/detect-items", { method: "POST" }, 45000);
    } catch {
      finishMessage += " Non-book detection unavailable.";
      setStageState("price", "warn");
      stageWarnings.push("Non-book detection was unavailable.");
    }
    try {
      await request(session.base + "/price-items", { method: "POST" }, 25000);
      const finalPacket = await request(session.base + "/packet");
      showItemPricing(session.base, finalPacket);
      setStageState("price", byId("pipeline-steps").querySelector('[data-stage="price"]').dataset.state === "warn" ? "warn" : "done");

      setStageState("packet", "active");
      byId("packet").href = session.base + "/packet";
      byId("export").href = session.base + "/export";
      byId("measure").href = session.base + "/measure";
      byId("measure").hidden = !finalPacket.books.length;
      byId("measure-wall").href = session.base + "/measure?target=wall";
      byId("measure-wall").hidden = !finalPacket.frames.length;
      byId("measure-shelving").href = session.base + "/shelving";
      byId("measure-shelving").hidden = !finalPacket.frames.length;
      byId("packet").hidden = byId("export").hidden = false;
      byId("new-sweep").hidden = false;
      renderReport(session.base, finalPacket, stageWarnings);
      if (finishMessage === "Sweep ended." && incompleteReasons(finalPacket).length > 0) {
        finishMessage = "Sweep ended with incomplete recognition. Review required.";
      }
      setStageState("packet", "done");
    } catch {
      finishMessage += " Non-book valuation unavailable.";
      stageWarnings.push("Non-book valuation was unavailable.");
      const fallbackPacket = await request(session.base + "/packet");
      showItemPricing(session.base, fallbackPacket);
      byId("packet").href = session.base + "/packet";
      byId("export").href = session.base + "/export";
      byId("measure").href = session.base + "/measure";
      byId("measure").hidden = !fallbackPacket.books.length;
      byId("measure-wall").href = session.base + "/measure?target=wall";
      byId("measure-wall").hidden = !fallbackPacket.frames.length;
      byId("measure-shelving").href = session.base + "/shelving";
      byId("measure-shelving").hidden = !fallbackPacket.frames.length;
      byId("packet").hidden = byId("export").hidden = false;
      byId("new-sweep").hidden = false;
      renderReport(session.base, fallbackPacket, stageWarnings);
      if (finishMessage === "Sweep ended." && incompleteReasons(fallbackPacket).length > 0) {
        finishMessage = "Sweep ended with incomplete recognition. Review required.";
      }
      setStageState("packet", "warn");
    }

    stopProcessingTimer();
    setScreen("report");
    status("capture", finishMessage);
    byId("end").hidden = true;
    byId("start").hidden = false;
    lockSettings(false);
    void showFinalSummary(session.base, summaryContext);
    current = null;
  } catch (error) {
    stopProcessingTimer();
    const failedStage = session.completed ? "reconcile" : "complete";
    setStageState(failedStage, "error");
    const problem = session.completed ? "Reconciliation incomplete." : "Sweep end unconfirmed.";
    const failureSummary = `Sweep processing failed: ${problem} ${error.message}`;
    const badge = byId("status-badge");
    badge.className = "badge badge-err";
    badge.textContent = "Attention needed";
    status("capture", "Camera stopped. " + problem + " " + error.message);
    addProcessingWarning(`${failureSummary}. Saved evidence frames remain preserved; use Retry below.`);
    byId("final-summary").textContent = failureSummary;
    byId("final-summary").hidden = false;
    speakTextFallback(failureSummary);
    const label = session.completed ? "Retry reconciliation" : "Retry end sweep";
    byId("end").textContent = label;
    byId("retry-end").textContent = label;
    byId("end").disabled = false;
    byId("retry-end").disabled = false;
    byId("processing-actions").hidden = false;
  } finally {
    processingInFlight = false;
  }
}

byId("end").onclick = runEndPipeline;
byId("retry-end").onclick = runEndPipeline;

byId("new-sweep").onclick = () => {
  if (current) return;
  resetCaptureUI();
  byId("start").hidden = false;
  lockSettings(false);
  status("capture", "Confirm your country and currency to start.");
  setScreen("setup");
  void checkVisionReadiness(false);
};

async function checkVisionReadiness(refresh = false) {
  const target = byId("vision-readiness");
  if (!target) return;
  try {
    const query = refresh ? "?refresh=true" : "";
    const data = await request("/api/vision/readiness" + query, {}, 12000);
    target.textContent = data.message || "Vision readiness checked.";
  } catch {
    target.textContent = "Vision readiness check unavailable; capture remains enabled.";
  }
}

void checkVisionReadiness(false);

function speakTextFallback(text) {
  try {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "en-US";
      window.speechSynthesis.speak(utterance);
    }
  } catch {
    // Keep written summary status visible when speech synthesis is unavailable.
  }
}

async function showFinalSummary(base, summaryContext = null) {
  const playButton = byId("play-summary");
  const updateSummaryVoiceStatus = text => {
    status("voice-status", text);
    status("report-voice-status", text);
  };
  playButton.onclick = () => {
    speakSummary(base, updateSummaryVoiceStatus, unlockAudioContext(24000));
  };
  try {
    const { summary } = await request(base + "/summary");
    status("final-summary", summary);
    byId("final-summary").hidden = false;
    playButton.hidden = false;
    speakSummary(base, updateSummaryVoiceStatus, summaryContext);
  } catch (error) {
    const fallbackText = `Sweep ended, but final summary could not be loaded: ${error.message}`;
    status("final-summary", fallbackText);
    byId("final-summary").hidden = false;
    speakTextFallback(fallbackText);
  }
}

window.addEventListener("pagehide", () => { if (current) stopMedia(current); });
