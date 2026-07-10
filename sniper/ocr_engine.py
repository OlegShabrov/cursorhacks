"""OCR: detect text on screenshots and map boxes to screen coordinates."""

from __future__ import annotations

import contextlib
import copy
import importlib
import io
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from deps import import_or_install
from ocr_langs import ensure_models_downloaded, load_config, models_fingerprint, resolve_model_paths


@contextlib.contextmanager
def _quiet_stdout():
    """Keep OCR library chatter off stdout so agents can parse JSON."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        yield buffer.getvalue()


@dataclass(frozen=True)
class OcrWord:
    text: str
    x: int
    y: int
    left: int
    top: int
    right: int
    bottom: int
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_pipeline = None
_pipeline_fingerprint: str | None = None


def _load_rapidocr_config():
    import_or_install("rapidocr_onnxruntime")
    from rapidocr_onnxruntime.utils import UpdateParameters, concat_model_path, read_yaml

    root_dir = Path(importlib.import_module("rapidocr_onnxruntime").__file__).resolve().parent
    root_str = str(root_dir)
    if root_str not in sys.path:
        sys.path.append(root_str)
    config = read_yaml(str(root_dir / "config.yaml"))
    config = concat_model_path(config)
    updater = UpdateParameters()
    config = updater(
        config,
        use_angle_cls=False,
        min_height=0,
        width_height_ratio=-1,
    )
    return config, root_dir


def _init_module(module_name: str, class_name: str):
    module_part = importlib.import_module(module_name)
    return getattr(module_part, class_name)


class _OcrPipeline:
    def __init__(self, config: dict[str, Any], rec_paths: list[Path]) -> None:
        self.text_score = float(config["Global"]["text_score"])
        self.min_height = int(config["Global"]["min_height"])
        self.width_height_ratio = int(config["Global"]["width_height_ratio"])
        self.use_text_det = bool(config["Global"]["use_text_det"])

        TextDetector = _init_module(config["Det"]["module_name"], config["Det"]["class_name"])
        self.text_detector = TextDetector(config["Det"])

        TextRecognizer = _init_module(config["Rec"]["module_name"], config["Rec"]["class_name"])
        self.recognizers = []
        for rec_path in rec_paths:
            rec_config = copy.deepcopy(config["Rec"])
            rec_config["model_path"] = str(rec_path)
            self.recognizers.append(TextRecognizer(rec_config))

    @staticmethod
    def _sorted_boxes(dt_boxes: np.ndarray) -> list[np.ndarray]:
        num_boxes = dt_boxes.shape[0]
        sorted_boxes = sorted(dt_boxes, key=lambda x: (x[0][1], x[0][0]))
        boxes = list(sorted_boxes)
        for i in range(num_boxes - 1):
            if (
                abs(boxes[i + 1][0][1] - boxes[i][0][1]) < 10
                and boxes[i + 1][0][0] < boxes[i][0][0]
            ):
                boxes[i], boxes[i + 1] = boxes[i + 1], boxes[i]
        return boxes

    @staticmethod
    def _get_rotate_crop_image(img: np.ndarray, points: np.ndarray) -> np.ndarray:
        img_crop_width = int(
            max(
                np.linalg.norm(points[0] - points[1]),
                np.linalg.norm(points[2] - points[3]),
            )
        )
        img_crop_height = int(
            max(
                np.linalg.norm(points[0] - points[3]),
                np.linalg.norm(points[1] - points[2]),
            )
        )
        pts_std = np.float32(
            [
                [0, 0],
                [img_crop_width, 0],
                [img_crop_width, img_crop_height],
                [0, img_crop_height],
            ]
        )
        matrix = cv2.getPerspectiveTransform(points, pts_std)
        dst_img = cv2.warpPerspective(
            img,
            matrix,
            (img_crop_width, img_crop_height),
            borderMode=cv2.BORDER_REPLICATE,
            flags=cv2.INTER_CUBIC,
        )
        dst_height, dst_width = dst_img.shape[0:2]
        if dst_height * 1.0 / dst_width >= 1.5:
            dst_img = np.rot90(dst_img)
        return dst_img

    def _get_crop_img_list(self, img: np.ndarray, dt_boxes: list[np.ndarray]) -> list[np.ndarray]:
        crops: list[np.ndarray] = []
        for box in dt_boxes:
            crops.append(self._get_rotate_crop_image(img, copy.deepcopy(box)))
        return crops

    @staticmethod
    def _boxes_without_det(img: np.ndarray) -> tuple[list[np.ndarray], list[np.ndarray]]:
        height, width = img.shape[:2]
        dt_boxes = np.array([[0, 0], [width, 0], [width, height], [0, height]], dtype=np.float32)
        dt_boxes = dt_boxes[np.newaxis, ...]
        return [dt_boxes[0]], [img]

    def _recognize_best(self, img_crop_list: list[np.ndarray]) -> list[tuple[str, float]]:
        if not img_crop_list:
            return []
        if len(self.recognizers) == 1:
            rec_res, _elapsed = self.recognizers[0](img_crop_list)
            return [(str(text), float(score)) for text, score in rec_res]

        best: list[tuple[str, float]] = [("", 0.0)] * len(img_crop_list)
        for recognizer in self.recognizers:
            rec_res, _elapsed = recognizer(img_crop_list)
            for index, (text, score) in enumerate(rec_res):
                if float(score) > best[index][1]:
                    best[index] = (str(text), float(score))
        return best

    def recognize(self, array: np.ndarray) -> list[tuple[list[list[float]], str, float]]:
        img = array
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif img.shape[2] == 4:
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)

        height, width = img.shape[:2]
        if self.width_height_ratio == -1:
            use_limit_ratio = False
        else:
            use_limit_ratio = width / height > self.width_height_ratio

        if not self.use_text_det or height <= self.min_height or use_limit_ratio:
            dt_boxes, img_crop_list = self._boxes_without_det(img)
        else:
            raw_boxes, _det_elapse = self.text_detector(img)
            if raw_boxes is None or len(raw_boxes) < 1:
                return []
            dt_boxes = self._sorted_boxes(raw_boxes)
            img_crop_list = self._get_crop_img_list(img, dt_boxes)

        rec_results = self._recognize_best(img_crop_list)
        final: list[tuple[list[list[float]], str, float]] = []
        for box, (text, score) in zip(dt_boxes, rec_results):
            if score >= self.text_score and str(text).strip():
                final.append((box.tolist(), str(text), float(score)))
        return final


def _get_pipeline() -> _OcrPipeline:
    global _pipeline, _pipeline_fingerprint
    fingerprint = models_fingerprint()
    if _pipeline is not None and _pipeline_fingerprint == fingerprint:
        return _pipeline

    ensure_models_downloaded()
    config, _root = _load_rapidocr_config()
    rec_paths = resolve_model_paths()
    _pipeline = _OcrPipeline(config, rec_paths)
    _pipeline_fingerprint = fingerprint
    return _pipeline


def reset_pipeline() -> None:
    global _pipeline, _pipeline_fingerprint
    _pipeline = None
    _pipeline_fingerprint = None


def current_fingerprint() -> str:
    return load_config()["fingerprint"]


def _box_bounds(
    box: list[list[float]], origin_x: int, origin_y: int
) -> tuple[int, int, int, int, int, int]:
    xs = [int(round(point[0])) for point in box]
    ys = [int(round(point[1])) for point in box]
    left = min(xs) + origin_x
    right = max(xs) + origin_x
    top = min(ys) + origin_y
    bottom = max(ys) + origin_y
    center_x = (left + right) // 2
    center_y = (top + bottom) // 2
    return left, top, right, bottom, center_x, center_y


def recognize_array(array: np.ndarray, origin_x: int, origin_y: int) -> list[OcrWord]:
    pipeline = _get_pipeline()
    with _quiet_stdout() as noise:
        result = pipeline.recognize(array)
    if noise.strip():
        print(noise.strip(), file=sys.stderr)

    words: list[OcrWord] = []
    for box, text, score in result:
        cleaned = str(text).strip()
        if not cleaned:
            continue
        left, top, right, bottom, center_x, center_y = _box_bounds(box, origin_x, origin_y)
        words.append(
            OcrWord(
                text=cleaned,
                x=center_x,
                y=center_y,
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                confidence=float(score),
            )
        )
    return words
