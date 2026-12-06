const byId = id => document.getElementById(id);
const base = location.pathname.replace(/\/measure$/, "");
const canvas = byId("corners");
const context = canvas.getContext("2d");
const bookSelect = byId("book");
const frameSelect = byId("frame");
const result = byId("result");
let packet, image;
let points = [];

byId("export").href = base + "/export";

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request rejected.");
  return data;
}

function showMeasurement(measurement) {
  if (!measurement) {
    result.textContent = "No measurement saved for this frame.";
  } else if (measurement.review_reason) {
    result.textContent = "Saved for review. " + measurement.review_reason;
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
    "Mark the first spine corner. Pick either end of the spine.",
    "Mark the next spine corner on the same end, across its thickness.",
    "Follow the long edge to the next spine corner.",
    "Mark the last spine corner.",
    "Check the points and save the measurement.",
  ];
  byId("instructions").textContent = instructions[points.length];
  if (!image) return;
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const frame = packet.frames.find(frame => frame.id === frameSelect.value);
  const scaleX = canvas.width / frame.width_px;
  const scaleY = canvas.height / frame.height_px;
  const book = packet.books[Number(bookSelect.value)];
  const observation = book.observations?.find(box => box.frame_ref === frame.frame_ref);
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
  const book = packet.books[Number(bookSelect.value)];
  const frame = packet.frames.find(frame => frame.id === frameSelect.value);
  const saved = book.spine_measurement?.frame_id === frame.id ? book.spine_measurement : null;
  byId("width").value = saved?.reference?.width_cm ?? "";
  byId("height").value = saved?.reference?.height_cm ?? "";
  byId("plane").checked = saved?.reference?.same_plane_confirmed ?? false;
  const referencePoints = saved?.reference?.corners_px ?? [];
  points = referencePoints.length === 4 ? [...referencePoints, ...saved.spine_corners_px] : [...referencePoints];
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

function chooseBook() {
  const book = packet.books[Number(bookSelect.value)];
  const refs = new Set([book.frame_ref, ...Array.from(book.observations ?? [], box => box.frame_ref)]);
  frameSelect.replaceChildren(...packet.frames.filter(frame => refs.has(frame.frame_ref)).map(
    frame => new Option(`${frame.captured_at} · ${frame.width_px} × ${frame.height_px}`, frame.id),
  ));
  frameSelect.value = book.spine_measurement?.frame_id ?? packet.frames.find(frame => frame.frame_ref === book.frame_ref).id;
  chooseFrame();
}

bookSelect.onchange = chooseBook;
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
  const book = packet.books[Number(bookSelect.value)];
  const width = byId("width").value;
  const height = byId("height").value;
  const selection = {
    frame_id: frameSelect.value,
    reference: width || height ? {
      width_cm: Number(width), height_cm: Number(height), corners_px: points.slice(0, 4),
      same_plane_confirmed: byId("plane").checked,
    } : null,
    spine_corners_px: points.slice(4),
  };
  byId("controls").disabled = true;
  try {
    book.spine_measurement = await request(`${base}/books/${book.id}/spine-measurement`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(selection),
    });
    showMeasurement(book.spine_measurement);
  } catch (error) {
    result.textContent = "Measurement save unconfirmed. " + error.message;
  } finally {
    byId("controls").disabled = false;
  }
};

try {
  packet = await request(base + "/packet");
  if (packet.books.length) {
    bookSelect.replaceChildren(...packet.books.map(
      (book, i) => new Option(`Book ${i + 1} · ${book.title ?? "Unidentified"}`, i),
    ));
    byId("controls").disabled = false;
    chooseBook();
  } else {
    result.textContent = "There are no books in this sweep to measure.";
  }
} catch (error) {
  result.textContent = "Could not open the sweep. " + error.message;
}
