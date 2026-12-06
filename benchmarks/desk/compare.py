"""Offline desk comparison. Run from the repository root with baseline or spine WEIGHTS."""

import csv
import json
import sys
from pathlib import Path
from statistics import median
from time import perf_counter
from unittest.mock import patch

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
MANUAL = json.loads((HERE / "manual.json").read_text())


def iou(a, b):
    intersection = max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(
        0, min(a[3], b[3]) - max(a[1], b[1])
    )
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    area_b = (b[2] - b[0]) * (b[3] - b[1])
    return intersection / (area_a + area_b - intersection)


def run_baseline(path):
    from claim_agent import detection

    labels = json.loads((HERE / "coco-config.json").read_text())["id2label"]
    engine = detection.model()
    data = path.read_bytes()
    raw = []

    class Recorder:
        def run(self, names, inputs):
            outputs = engine.run(names, inputs)
            raw.extend(outputs[0][0])
            return outputs

    with patch.object(detection, "model", return_value=Recorder()):
        start = perf_counter()
        found = detection.detect_books(data)
        elapsed = perf_counter() - start
    with (HERE / f"{path.stem}-raw.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "label_id",
                "label",
                "score",
                "input_x1",
                "input_y1",
                "input_x2",
                "input_y2",
            ]
        )
        for x1, y1, x2, y2, score, label in raw:
            writer.writerow(
                [int(label), labels[str(int(label))], score, x1, y1, x2, y2]
            )
    return [(p["confidence"], p["bbox_xyxy"]) for p in found], elapsed


def evaluate(path, method, predictions, elapsed):
    manual = MANUAL[path.name]
    unused = set(range(len(manual)))
    records = []
    for score, box in sorted(predictions, reverse=True):
        overlap, index = max(
            ((iou(box, manual[i]), i) for i in unused), default=(0, -1)
        )
        match = overlap >= 0.50
        if match:
            unused.remove(index)
        records.append(
            {
                "box": box,
                "score": score,
                "match": index + 1 if match else None,
                "iou": overlap,
            }
        )
    with Image.open(path) as image:
        w, h = image.size
        overlay = Image.new("RGB", (2 * w, h + 32), "#172126")
        overlay.paste(image, (0, 32))
        overlay.paste(image, (w, 32))
    draw = ImageDraw.Draw(overlay)
    draw.text((8, 8), "Manual | visible physical books", fill="white")
    draw.text((w + 8, 8), f"{method} | {len(records)} predictions", fill="white")
    for offset, boxes, color in [
        (0, manual, "#39ff99"),
        (w, [p["box"] for p in records], "#ffa530"),
    ]:
        for index, (x1, y1, x2, y2) in enumerate(boxes, 1):
            draw.rectangle(
                (offset + x1, y1 + 32, offset + x2, y2 + 32), outline=color, width=3
            )
            draw.text(
                (offset + x1 + 4, y1 + 36),
                str(index),
                fill="white",
                stroke_width=2,
                stroke_fill="black",
            )
    overlay.save(HERE / f"{path.stem}-{method}.jpg", quality=92)
    matched = len(manual) - len(unused)
    return {
        "matched": matched,
        "misses": len(unused),
        "extras": len(records) - matched,
        "milliseconds": round(elapsed * 1000, 2),
        "predictions": records,
    }


if __name__ == "__main__":
    method = sys.argv[1]
    if method == "spine":
        from spine import load_predictor

        predict = load_predictor(Path(sys.argv[2]))
    elif method == "baseline":
        sys.path.insert(0, str(HERE.parents[1]))
        predict = run_baseline
    else:
        raise ValueError("Choose baseline or spine")
    results = {}
    for name in ["upright.png", "stack.jpg"]:
        path = HERE / name
        predict(path)  # Untimed warm-up. Use the same settings for all images.
        runs = [predict(path) for _ in range(3)]
        predictions = runs[0][0]
        assert all(boxes == predictions for boxes, _ in runs)
        results[name] = evaluate(path, method, predictions, median(t for _, t in runs))
        results[name]["timings_ms"] = [round(t * 1000, 2) for _, t in runs]
        print(name, {k: v for k, v in results[name].items() if k != "predictions"})
    (HERE / f"{method}.json").write_text(json.dumps(results, indent=2))
