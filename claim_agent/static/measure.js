const byId = id => document.getElementById(id);
const base = location.pathname.replace(/\/measure$/, "");
const wallMode = new URLSearchParams(location.search).get("target") === "wall";
const canvas = byId("corners");
const context = canvas.getContext("2d");
const bookSelect = byId("book");
const wallSelect = byId("wall-slot");
const frameSelect = byId("frame");
const result = byId("result");
let packet, image;
let points = [];

byId("export").href = base + "/export";
if (wallMode) {
  document.title = byId("heading").textContent = "Measure room walls";
  byId("description").textContent = "For each adjacent wall, choose a frame showing all four wall corners and a known-size rectangle flush with that wall.";
  byId("book-field").hidden = true;
  byId("wall-field").hidden = false;
  byId("room-confirmation").hidden = false;
  byId("plane-label").textContent = "The reference face and wall share a plane";
}

const selectedBook = () => wallMode ? null : packet.books[Number(bookSelect.value)];
const wallKey = () => wallSelect.value === "first" ? "wall_measurement" : "adjacent_wall_measurement";
const savedMeasurement = () => wallMode ? packet.room[wallKey()] : selectedBook()?.spine_measurement;
const cornerKey = wallMode ? "wall_corners_px" : "spine_corners_px";

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request rejected.");
  return data;
}

function post(path, selection) {
  return request(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(selection)
  });
}

function showRoom() {
  const room = packet.room;
  byId("rectangular-room").checked = room.geometry_confirmation?.rectangular_room ?? false;
  byId("adjacent-walls").checked = room.geometry_confirmation?.adjacent_walls ?? false;
  byId("room-result").textContent = room.floor_area_m2 == null
    ? room.geometry_review_reason ?? "Calibrate two adjacent walls to estimate room areas."
    : `Estimated floor area ${room.floor_area_m2.toFixed(3)} m² (${room.floor_area_ft2.toFixed(2)} ft²). Gross wall area ${room.wall_area_m2.toFixed(3)} m² (${room.wall_area_ft2.toFixed(2)} ft²).`;
}

function showMeasurement(measurement) {
  if (!measurement) {
    result.textContent = "No measurement saved for this frame.";
  } else if (measurement.review_reason) {
    result.textContent = "Saved for review. " + measurement.review_reason;
  } else if (wallMode) {
    result.textContent = `Saved wall estimate: ${measurement.width_m.toFixed(3)} m wide, ${measurement.height_m.toFixed(3)} m high, ${measurement.area_m2.toFixed(3)} m².`;
  } else {
    result.textContent = `Saved: ${measurement.height_cm.toFixed(2)} cm high, ${measurement.thickness_cm.toFixed(2)} cm thick.`;
  }
}

function redraw() {
  byId("undo").disabled = byId("reset").disabled = points.length === 0;
  const instructions = [
    "Mark the first corner of the reference rectangle.",
    "Mark the next reference corner along its known width.",
    "Continue around the reference perimeter to mark the next corner.",
    "Mark the last reference corner.",
    ...(wallMode ? [
      "Mark the top-left corner of the wall.",
      "Mark the top-right corner of the wall.",
      "Mark the bottom-right corner of the wall.",
      "Mark the bottom-left corner of the wall.",
    ] : [
      "Mark the first spine corner. Pick either end of the spine.",
      "Mark the next spine corner on the same end, across its thickness.",
      "Follow the long edge to the next spine corner.",
      "Mark the last spine corner.",
    ]),
    "Check the points and save the measurement.",
  ];
  byId("instructions").textContent = instructions[points.length];
  if (!image) return;
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const frame = packet.frames.find(frame => frame.id === frameSelect.value);
  const scaleX = canvas.width / frame.width_px;
  const scaleY = canvas.height / frame.height_px;
  const observation = selectedBook()?.observations?.find(box => box.frame_ref === frame.frame_ref);
  const marker = 7 * canvas.width / canvas.getBoundingClientRect().width;
  if (observation) {
    const [x1, y1, x2, y2] = observation.bbox_xyxy.map((point, i) => point * (i % 2 ? scaleY : scaleX));
    context.strokeStyle = "white";
    context.lineWidth = marker / 4;
    context.setLineDash([marker, marker]);
    context.strokeRect(x1, y1, x2 - x1, y2 - y1);
    context.setLineDash([]);
  }
  for (const [start, color] of [[0, "#f9c74f"], [4, "#68dcff"]]) {
    const group = points.slice(start, start + 4);
    context.strokeStyle = context.fillStyle = color;
    context.lineWidth = marker / 3;
    context.beginPath();
    for (const [x, y] of group) context.lineTo(x * scaleX, y * scaleY);
    if (group.length === 4) context.closePath();
    context.stroke();
    for (const [x, y] of group) {
      context.beginPath();
      context.arc(x * scaleX, y * scaleY, marker / 2, 0, 2 * Math.PI);
      context.fill();
    }
  }
}

function chooseFrame() {
  const frame = packet.frames.find(frame => frame.id === frameSelect.value);
  const measurement = savedMeasurement();
  const saved = measurement?.frame_id === frame.id ? measurement : null;
  byId("width").value = saved?.reference?.width_cm ?? "";
  byId("height").value = saved?.reference?.height_cm ?? "";
  byId("plane").checked = saved?.reference?.same_plane_confirmed ?? false;
  const referencePoints = saved?.reference?.corners_px ?? [];
  points = referencePoints.length === 4 ? [...referencePoints, ...saved[cornerKey]] : [...referencePoints];
  showMeasurement(saved);
  image = null;
  canvas.hidden = byId("evidence").hidden = byId("save").disabled = true;
  const next = new Image();
  byId("evidence").href = base + "/" + frame.frame_ref;
  next.onload = () => {
    if (next.src !== byId("evidence").href) return;
    image = next;
    const scale = Math.min(1, 1800 / Math.max(frame.width_px, frame.height_px));
    canvas.width = Math.round(frame.width_px * scale);
    canvas.height = Math.round(frame.height_px * scale);
    canvas.hidden = byId("evidence").hidden = byId("save").disabled = false;
    redraw();
  };
  next.onerror = () => {
    if (next.src === byId("evidence").href) result.textContent = "Could not open the saved frame.";
  };
  next.src = byId("evidence").href;
  redraw();
}

function listFrames() {
  const book = selectedBook();
  const refs = new Set([book?.frame_ref, ...Array.from(book?.observations ?? [], box => box.frame_ref)]);
  const frames = book ? packet.frames.filter(frame => refs.has(frame.frame_ref)) : packet.frames;
  frameSelect.replaceChildren(...frames.map(
    frame => new Option(`${frame.captured_at} · ${frame.width_px} × ${frame.height_px}`, frame.id),
  ));
  frameSelect.value = savedMeasurement()?.frame_id ?? frames.find(frame => frame.frame_ref === book?.frame_ref)?.id ?? frames[0].id;
  chooseFrame();
}

bookSelect.onchange = listFrames;
wallSelect.onchange = listFrames;
frameSelect.onchange = chooseFrame;
canvas.onclick = event => {
  if (!image || points.length === 8 || byId("controls").disabled) return;
  const { left, top, width, height } = canvas.getBoundingClientRect();
  const frame = packet.frames.find(frame => frame.id === frameSelect.value);
  points.push([(event.clientX - left) * frame.width_px / width, (event.clientY - top) * frame.height_px / height]);
  redraw();
};
byId("undo").onclick = () => { points.pop(); redraw(); };
byId("reset").onclick = () => { points = []; redraw(); };
window.addEventListener("resize", redraw);

byId("measurement").onsubmit = async event => {
  event.preventDefault();
  const book = selectedBook();
  const width = byId("width").value;
  const height = byId("height").value;
  const selection = {
    frame_id: frameSelect.value,
    reference: width || height ? {
      width_cm: Number(width), height_cm: Number(height), corners_px: points.slice(0, 4),
      same_plane_confirmed: byId("plane").checked,
    } : null,
    [cornerKey]: points.slice(4),
  };
  byId("controls").disabled = true;
  if (wallMode) byId("room-controls").disabled = true;
  try {
    const path = wallMode ? `${base}/wall-measurement?slot=${wallSelect.value}` : `${base}/books/${book.id}/spine-measurement`;
    const measurement = await post(path, selection);
    if (wallMode) {
      packet = await request(base + "/packet");
      showRoom();
    } else book.spine_measurement = measurement;
    showMeasurement(measurement);
  } catch (error) {
    result.textContent = "Measurement save unconfirmed. " + error.message;
  } finally {
    byId("controls").disabled = false;
    if (wallMode) byId("room-controls").disabled = false;
  }
};

byId("room-confirmation").onsubmit = async event => {
  event.preventDefault();
  byId("room-controls").disabled = true;
  byId("controls").disabled = true;
  try {
    packet.room = await post(base + "/room-confirmation", {
      rectangular_room: byId("rectangular-room").checked,
      adjacent_walls: byId("adjacent-walls").checked,
    });
    showRoom();
  } catch (error) {
    byId("room-result").textContent = "Room confirmation save unconfirmed. " + error.message;
  } finally {
    byId("room-controls").disabled = false;
    byId("controls").disabled = false;
  }
};

try {
  packet = await request(base + "/packet");
  if (wallMode ? packet.frames.length : packet.books.length) {
    if (!wallMode) {
      bookSelect.replaceChildren(...packet.books.map(
        (book, i) => new Option(`Book ${i + 1} · ${book.title ?? "Unidentified"}`, i),
      ));
    }
    byId("controls").disabled = false;
    listFrames();
    if (wallMode) {
      byId("room-controls").disabled = false;
      showRoom();
    }
  } else {
    result.textContent = wallMode ? "There are no saved frames in this sweep." : "There are no books in this sweep to measure.";
  }
} catch (error) {
  result.textContent = "Could not open the sweep. " + error.message;
}
