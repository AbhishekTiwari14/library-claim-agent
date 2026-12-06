# Desk failure analysis

The live YOLOv10n detector reproduced the original 0-of-6 result on the exact saved PNG. All six upright books had a raw book-class box with intersection over union (IoU) of at least 0.50. All six scores fell below 0.25. The evidence supports a confidence and class-confusion problem on this image. The comparison did not identify a coordinate, model-output parsing or class-index defect. Why the network assigned these scores remains uncertain.

## Frozen development set

Manual boxes were drawn on both source images before this investigation ran either method. The earlier 0-of-6 aggregate was already known. The annotation file's SHA-256 at freeze was `3155e93c094f4078f8eed041e3eab26db1a9852b7d1ecd9f0659e24d3f748b13`. Each box encloses one visible physical book, left-to-right for the upright set and top-to-bottom for the stack. The stack presents page edges. These two public development images are separate from sweep storage and the future room evaluation. [Frozen annotations](manual.json)

| Input | Size | SHA-256 |
|---|---|---|
| upright.png | 500 × 597 | `0eee4ba512bcee9fc0544276607e62c1841659b7a9d93e81804743c955a92801` |
| stack.jpg | 960 × 720 | `486d0fde25eb372faac664870bb5278ed2e437a9685dbddecd5771a3459d931f` |

The upright image is *Scofield books* by Pete unseth. Its two overlay derivatives add annotations, labels and a side-by-side layout and are distributed under the same CC BY-SA 4.0 license. [Source](https://commons.wikimedia.org/wiki/File:Scofield_books.png) · [License](https://creativecommons.org/licenses/by-sa/4.0/)

The stack image is *Stack of books* by Nipunbayas. Its two overlay derivatives make the same changes and are distributed under CC BY-SA 3.0. [Source](https://commons.wikimedia.org/wiki/File:Stack_of_books.jpg) · [License](https://creativecommons.org/licenses/by-sa/3.0/)

## Where the upright books went

Baseline weights are `models/yolov10n.onnx`, SHA-256 `a77dd863933f184a19e84361c64b788228a7c7dacc2c78939239a96ad3efca3b`. The ONNX input is RGB float32 [1,3,640,640], pixel values divided by 255. The existing path fits the upright image to 536 × 640 and pads 52 pixels on each side. The stack fits to 640 × 480 and receives 80 pixels above and below. Each output row contains input-space x1, y1, x2, y2, score and zero-based class ID. The model repository maps 73 to book and 65 to remote. The application reverses letterboxing, clips to image bounds and drops degenerate boxes after the class/score gate. [Publisher mapping](coco-config.json) · [Model card](https://huggingface.co/onnx-community/yolov10n)

The recorder captured all 300 exported rows per image directly from the real ONNX session, before application filtering. On upright, 64 rows were labelled book. Their best score with IoU ≥ 0.50 for each manual volume I–VI was respectively **0.2281, 0.1149, 0.0580, 0.1877, 0.0253, 0.2382**. For instance, the input-space box (54.0, 4.6, 121.7, 636.4) appeared as remote at 0.3713 and book at 0.2281. The best book row overall, (482.3, 9.0, 586.9, 637.1), scored 0.2382. Zero book rows reached the coordinate-conversion stage. On the stack, 182 rows were labelled book; the maximum score, 0.0383, belonged to a box covering most of the pile. A lower cutoff would admit duplicates and multi-book boxes as well as individual proposals. [Upright raw labels, scores and coordinates](upright-raw.csv) · [Stack raw labels, scores and coordinates](stack-raw.csv)

## Fixed comparison

The attempted alternative was one pretrained YOLOv8 book-spine checkpoint, class 0 = book spine, SHA-256 `e394cb152e8373a96b2415d67dbbe7719b656bb11789fb7c6a058b2afb7d3d5a`. It ran offline on CPU at 640 × 640, confidence 0.25, standard YOLOv8 NMS IoU 0.70. Neither image was rotated or augmented. In descending score order, each prediction could claim one unused manual box with IoU ≥ 0.50. The overlay links show manual boxes on the left and all accepted predictions on the right. [Pinned specialist](https://huggingface.co/ranathungaWK/book-spine-detection-yolov8/tree/77ea43af2dd3b02f72f04c7ea5fdd5f8ae684c77)

| Overlay | Predictions | Matched | Misses | Extras | Median CPU wall time |
|---|---:|---:|---:|---:|---:|
| [Upright · baseline](upright-baseline.jpg) | 0 | 0 | 6 | 0 | 161.50 ms |
| [Upright · specialist](upright-spine.jpg) | 2 | 1 | 5 | 1 | 205.10 ms |
| [Stack · baseline](stack-baseline.jpg) | 0 | 0 | 6 | 0 | 152.83 ms |
| [Stack · specialist](stack-spine.jpg) | 16 | 1 | 5 | 15 | 193.11 ms |

The specialist's partial box on volume III passed at IoU 0.571. Its box on volume II fell short at 0.472. On the stack, narrow horizontal strips split the visible page blocks. Only book 2 matched (IoU 0.600). Two matches across twelve physical books and sixteen extras do not justify switching the live detector. Next, test a shelf-context image with smaller books, with its annotations frozen in advance, to check whether the tight crop explains some of the misses.

Times are per image, with one warm-up and three repeat calls, two CPU threads, batch size one. Baseline timing covers decode of in-memory bytes through output filtering. The specialist wrapper also opens the local image path. Timings exclude model load, overlay drawing and scoring. Individual samples and accepted predictions are saved in [baseline.json](baseline.json) and [spine.json](spine.json).

## Reproduce on Windows

Run from the repository root. The specialist uses a temporary environment and loads the pinned checkpoint with the restricted PyTorch weights loader.

```powershell
.venv\Scripts\python.exe benchmarks/desk/compare.py baseline
uv venv --python .venv\Scripts\python.exe "$env:TEMP\cozmo-desk-spine"
uv pip install --python "$env:TEMP\cozmo-desk-spine\Scripts\python.exe" ultralytics==8.4.227 torch==2.15.0 torchvision==0.29.2
curl.exe -fLsS https://huggingface.co/ranathungaWK/book-spine-detection-yolov8/resolve/77ea43af2dd3b02f72f04c7ea5fdd5f8ae684c77/best.pt -o "$env:TEMP\cozmo-spine.pt"
$env:YOLO_CONFIG_DIR="$env:TEMP\cozmo-desk-config"
& "$env:TEMP\cozmo-desk-spine\Scripts\python.exe" benchmarks/desk/compare.py spine "$env:TEMP\cozmo-spine.pt"
```
