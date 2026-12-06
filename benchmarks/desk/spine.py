"""Benchmark-only adapter for ranathungaWK's pretrained book-spine checkpoint."""

from time import perf_counter

import torch
from ultralytics import YOLO
from ultralytics.nn import modules, tasks


def load_predictor(path):
    torch.set_num_threads(2)
    # Resolve known architecture objects locally, keeping torch's restricted loader.
    allowed = [
        tasks.DetectionModel,
        modules.Conv,
        modules.C2f,
        modules.SPPF,
        modules.Bottleneck,
        modules.Concat,
        modules.Detect,
        modules.DFL,
        torch.nn.Sequential,
        torch.nn.ModuleList,
        torch.nn.Conv2d,
        torch.nn.BatchNorm2d,
        torch.nn.SiLU,
        torch.nn.MaxPool2d,
        torch.nn.Upsample,
        set,
    ]
    with torch.serialization.safe_globals(allowed):
        checkpoint = torch.load(path, map_location="cpu", weights_only=True)
    net = checkpoint.get("ema") or checkpoint["model"]
    wrapper = YOLO("yolov8n.yaml")
    wrapper.model = net.float().eval()
    print("Checkpoint classes:", wrapper.model.names)

    def predict(image):
        start = perf_counter()
        result = wrapper.predict(
            str(image),
            imgsz=640,
            rect=False,
            conf=0.25,
            iou=0.7,
            device="cpu",
            verbose=False,
        )[0]
        predictions = [(float(b.conf.item()), b.xyxy[0].tolist()) for b in result.boxes]
        return predictions, perf_counter() - start

    return predict
