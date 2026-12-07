const byId = id => document.getElementById(id);
const base = location.pathname.replace(/\/shelving$/, "");
const canvas = byId("corners");
const context = canvas.getContext("2d");
const slot = byId("slot");
const frameSelect = byId("frame");
const controls = byId("shelving-controls");
const kind = byId("mark-kind");
const status = byId("result");
let packet, image, frame, pending;
let marks = [];

byId("calibrate").href = base + "/measure?target=wall";
byId("export").href = base + "/export";

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request rejected.");
  return data;
}

const wall = () => slot.value === "first" ? packet.room.wall_measurement : packet.room.adjacent_wall_measurement;
const saved = () => packet.room.shelving_measurements?.find(row => row.slot === slot.value);

function showResult(measurement) {
  if (!measurement) {
    status.textContent = "No shelving measurement saved for this frame.";
    return;
  }
  status.textContent = [
    measurement.shelf_run_m == null ? measurement.shelf_review_reason : `${measurement.shelf_run_m.toFixed(3)} m of shelf run.`,
    measurement.covered_area_m2 == null ? measurement.coverage_review_reason : `${measurement.covered_area_m2.toFixed(3)} m² of shelved wall area.`,
  ].filter((message, i, all) => message && all.indexOf(message) === i).join(" ");
}

function redraw() {
  byId("undo").disabled = byId("clear").disabled = marks.length === 0 && !pending;
  byId("save").disabled = !image || !!pending;
  byId("instructions").textContent = kind.value === "shelf"
    ? pending ? "Mark the other endpoint on the same shelf level." : "Mark two endpoints along the back edge of each shelf, once per physical shelf."
    : pending ? "Mark the opposite corner of the wall footprint." : "Mark opposite corners of each rectangular shelving footprint on the wall.";
  if (!image) return;
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  const sx = canvas.width / frame.width_px;
  const sy = canvas.height / frame.height_px;
  const marker = 6 * canvas.width / canvas.getBoundingClientRect().width;
  const boundary = wall();
  const drawings = [...marks];
  if (pending) drawings.push({ kind: kind.value, points: [pending] });
  if (boundary?.frame_id === frame.id && boundary.wall_corners_px.length === 4) {
    drawings.unshift({ kind: "wall", points: [...boundary.wall_corners_px, boundary.wall_corners_px[0]] });
  }
  for (const row of drawings) {
    const color = row.kind === "shelf" ? "#68dcff" : row.kind === "footprint" ? "#f9c74f" : "white";
    context.strokeStyle = context.fillStyle = color;
    context.lineWidth = marker / 3;
    context.setLineDash(row.kind === "shelf" ? [] : [marker, marker]);
    context.beginPath();
    for (const [x, y] of row.points) context.lineTo(x * sx, y * sy);
    context.stroke();
    context.setLineDash([]);
    for (const [x, y] of row.points) {
      context.beginPath();
      context.arc(x * sx, y * sy, marker / 2, 0, 2 * Math.PI);
      context.fill();
    }
  }
}

function chooseFrame() {
  frame = packet.frames.find(row => row.id === frameSelect.value);
  const measurement = saved()?.frame_id === frame.id ? saved() : null;
  const calibration = wall();
  byId("calibration").textContent = calibration?.frame_id === frame.id && calibration.area_m2 != null
    ? "Wall calibration available on this frame."
    : "This frame has no usable wall calibration for the selected wall.";
  pending = null;
  marks = [
    ...(measurement?.shelves ?? []).map(shelf => ({ kind: "shelf", id: shelf.id, points: shelf.endpoints_px })),
    ...(measurement?.footprints ?? []).map(points => ({ kind: "footprint", points })),
  ];
  byId("plane").checked = measurement?.same_plane_confirmed ?? false;
  showResult(measurement);
  image = null;
  canvas.hidden = byId("evidence").hidden = true;
  const next = new Image();
  byId("evidence").href = base + "/" + frame.frame_ref;
  next.onload = () => {
    if (next.src !== byId("evidence").href) return;
    image = next;
    const scale = Math.min(1, 1800 / Math.max(frame.width_px, frame.height_px));
    canvas.width = Math.round(frame.width_px * scale);
    canvas.height = Math.round(frame.height_px * scale);
    canvas.hidden = byId("evidence").hidden = false;
    redraw();
  };
  next.onerror = () => {
    if (next.src === byId("evidence").href) status.textContent = "Could not open the saved frame.";
  };
  next.src = byId("evidence").href;
  redraw();
}

slot.onchange = () => {
  frameSelect.value = saved()?.frame_id ?? wall()?.frame_id ?? packet.frames[0].id;
  chooseFrame();
};
frameSelect.onchange = chooseFrame;
kind.onchange = () => { pending = null; redraw(); };
byId("undo").onclick = () => { if (pending) pending = null; else marks.pop(); redraw(); };
byId("clear").onclick = () => { pending = null; marks = []; redraw(); };
window.addEventListener("resize", redraw);
canvas.onclick = event => {
  if (!image || controls.disabled) return;
  const rect = canvas.getBoundingClientRect();
  const point = [(event.clientX - rect.left) * frame.width_px / rect.width, (event.clientY - rect.top) * frame.height_px / rect.height];
  if (pending) {
    marks.push({ kind: kind.value, id: crypto.randomUUID(), points: [pending, point] });
    pending = null;
  } else pending = point;
  redraw();
};

byId("shelving").onsubmit = async event => {
  event.preventDefault();
  if (!image || pending) return;
  controls.disabled = true;
  try {
    const measurement = await request(`${base}/shelving?slot=${slot.value}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        frame_id: frame.id,
        same_plane_confirmed: byId("plane").checked,
        shelves: marks.filter(mark => mark.kind === "shelf").map(mark => ({ id: mark.id, endpoints_px: mark.points })),
        footprints: marks.filter(mark => mark.kind === "footprint").map(mark => mark.points),
      }),
    });
    packet.room.shelving_measurements = [...(packet.room.shelving_measurements ?? []).filter(row => row.slot !== slot.value), measurement];
    showResult(measurement);
  } catch (error) {
    status.textContent = "Shelving save unconfirmed. " + error.message;
  } finally {
    controls.disabled = false;
  }
};

try {
  packet = await request(base + "/packet");
  if (packet.frames.length) {
    frameSelect.replaceChildren(...packet.frames.map(row => new Option(`${row.captured_at} · ${row.width_px} × ${row.height_px}`, row.id)));
    controls.disabled = false;
    slot.onchange();
  } else status.textContent = "There are no saved frames in this sweep.";
} catch (error) {
  status.textContent = "Could not open the sweep. " + error.message;
}
