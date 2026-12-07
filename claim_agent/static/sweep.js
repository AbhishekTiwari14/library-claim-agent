import { SweepVoice } from "./voice.js";

const byId = id => document.getElementById(id);
const preview = byId("preview");
const status = (id, text) => { byId(id).textContent = text; };
let current = null;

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
  if (packet.sweep.country !== "IN" || packet.sweep.currency !== "INR") return;
  for (const item of packet.items) {
    if (item.category !== "cup" || !item.bbox_xyxy) continue;
    const line = document.createElement("p");
    const evidence = document.createElement("a");
    evidence.href = `${base}/${item.frame_ref}`;
    evidence.target = "_blank";
    evidence.rel = "noopener";
    evidence.textContent = "Open cup evidence";
    const button = document.createElement("button");
    button.type = "button";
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
      crop.height = Math.round(72 * (y2 - y1) / (x2 - x1));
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
    byId("item-pricing").append(line);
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
  status("upload", "Uploading frame…");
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
    session.pending = null;
    const link = document.createElement("a");
    link.href = session.base + "/" + ack.frame_ref;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = ack.width_px + " × " + ack.height_px + " · " + new Date(ack.captured_at).toLocaleTimeString();
    const item = document.createElement("li");
    item.append(link);
    byId("frames").prepend(item);
    status("upload", "Saved frames: " + byId("frames").children.length);
    session.analysis = (session.analysis || Promise.resolve()).then(() => analyze(session, ack));
    if (!session.end) session.timer = setTimeout(() => capture(session), 8000);
  } catch (error) {
    status("upload", "Frame upload unconfirmed. " + error.message + ".");
    byId("retry").hidden = Boolean(session.end);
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
    const url = session.base + "/" + result.frame.frame_ref;
    const image = new Image();
    image.src = url;
    await image.decode();
    if (current !== session) return;
    const canvas = document.createElement("canvas");
    canvas.width = frame.width_px;
    canvas.height = frame.height_px;
    canvas.style.width = "100%";
    const ctx = canvas.getContext("2d");
    ctx.drawImage(image, 0, 0);
    ctx.strokeStyle = "#00ff64";
    ctx.lineWidth = Math.max(2, canvas.width / 350);
    for (const book of result.books) {
      const [x1,y1,x2,y2] = book.bbox_xyxy;
      ctx.strokeRect(x1,y1,x2-x1,y2-y1);
    }
    const link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Open evidence · " + new Date(frame.captured_at).toLocaleTimeString();
    const count = document.createElement("p");
    count.textContent = "books in this frame: " + result.books.length;
    byId("analysis-result").replaceChildren(count, canvas, link);
    status("analysis-status", "Provisional observations excluded from claim totals.");
  } catch (error) {
    if (current === session) status("analysis-status", "Frame analysis unavailable. " + error.message);
  }
}
function capture(session) {
  if (!session || session.end || session.upload) return;
  session.upload = saveFrame(session).finally(() => { session.upload = null; });
}

function stopMedia(session) {
  clearTimeout(session.timer);
  session.voice?.close("Voice ended.");
  session.camera?.getTracks().forEach(track => track.stop());
  preview.srcObject = null;
}
function lockSettings(locked) {
  for (const id of ["country", "currency", "start"]) byId(id).disabled = locked;
}
byId("controls").addEventListener("submit", async event => {
  event.preventDefault();
  if (current) return;
  const session = current = { analyzed: new Set() };
  lockSettings(true);
  byId("frames").replaceChildren();
  byId("analysis-result").replaceChildren();
  byId("item-pricing").replaceChildren();
  status("analysis-status", "");
  byId("packet").hidden = byId("export").hidden = byId("measure").hidden = byId("retry").hidden = true;
  byId("measure-wall").hidden = true;
  byId("measure-shelving").hidden = true;
  status("upload", "Waiting for a camera frame.");
  status("capture", "Allow camera access to start your sweep.");
  status("voice-status", "");
  try {
    try {
      session.voice = new SweepVoice(text => status("voice-status", text));
    } catch {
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
    byId("start").hidden = true;
    byId("end").hidden = byId("end").disabled = false;
    byId("end").textContent = "End sweep";
    status("capture", "Sweep in progress.");
    capture(session);
    try { session.voice?.connect(session.base); }
    catch { session.voice?.close("Voice unavailable. Camera capture continues."); }
    session.camera.getVideoTracks()[0].onended = () => {
      status("capture", "Camera disconnected. End this sweep to keep the acknowledged frames.");
      clearTimeout(session.timer);
    };
  } catch (error) {
    stopMedia(session);
    current = null;
    lockSettings(false);
    status("capture", "Sweep could not start. " + error.message);
    status("upload", "No frames captured.");
  }
});

byId("retry").onclick = () => capture(current);
byId("end").onclick = async () => {
  const session = current;
  if (!session?.base) return;
  session.end ??= { ended_at: new Date().toISOString(), duration_s: (performance.now() - session.started) / 1000 };
  byId("end").disabled = byId("retry").hidden = true;
  stopMedia(session);
  status("capture", "Ending sweep…");
  await session.upload;
  try {
    if (!session.completed) {
      await postJSON(session.base + "/complete", session.end);
      session.completed = true;
    }
    status("capture", "Reconciling saved frames…");
    await session.analysis;
    // The server list also covers saved uploads whose acknowledgement was lost.
    const packet = await request(session.base + "/packet");
    for (const frame of packet.frames) {
      if (!session.analyzed.has(frame.id)) await analyzeSavedFrame(session, frame);
    }
    const inventory = await request(session.base + "/reconcile", { method: "POST" }, 120000);
    status("capture", "Reading saved book spines…");
    let finishMessage = "Sweep ended.";
    try {
      await request(session.base + "/identify", { method: "POST" }, 90000);
    } catch {
      finishMessage = "Sweep ended. Spine reading unavailable.";
    }
    if (finishMessage === "Sweep ended.") {
      status("capture", "Checking book prices…");
      try {
        await request(session.base + "/price", { method: "POST" }, 45000);
      } catch {
        finishMessage = "Sweep ended. Book pricing unavailable.";
      }
    }
    status("capture", "Checking non-book items…");
    try {
      await request(session.base + "/detect-items", { method: "POST" }, 30000);
    } catch {
      finishMessage += " Non-book detection unavailable.";
    }
    try {
      await request(session.base + "/price-items", { method: "POST" }, 25000);
      showItemPricing(session.base, await request(session.base + "/packet"));
    } catch {
      finishMessage += " Non-book valuation unavailable.";
    }
    byId("packet").href = session.base + "/packet";
    byId("export").href = session.base + "/export";
    byId("measure").href = session.base + "/measure";
    byId("measure").hidden = !inventory.books.length;
    byId("measure-wall").href = session.base + "/measure?target=wall";
    byId("measure-wall").hidden = !packet.frames.length;
    byId("measure-shelving").href = session.base + "/shelving";
    byId("measure-shelving").hidden = !packet.frames.length;
    byId("packet").hidden = byId("export").hidden = false;
    status("capture", finishMessage);
    byId("end").hidden = true;
    byId("start").hidden = false;
    lockSettings(false);
    current = null;
  } catch (error) {
    const problem = session.completed ? "Reconciliation incomplete." : "Sweep end unconfirmed.";
    status("capture", "Camera stopped. " + problem + " " + error.message);
    byId("end").textContent = session.completed ? "Retry reconciliation" : "Retry end sweep";
    byId("end").disabled = false;
  }
};
window.addEventListener("pagehide", () => { if (current) stopMedia(current); });
