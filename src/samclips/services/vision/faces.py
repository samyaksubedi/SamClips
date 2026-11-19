"""
vision/faces.py — find faces in a frame.

Uses YuNet, a small neural-network face detector built into OpenCV (model file ~230 KB).
It finds faces at angles, partly turned and fairly small — the old Haar detector from
Phase 1 missed most faces in the TED test. Haar stays as a fallback if the model is missing.

All boxes are returned NORMALISED (0–1 of the frame size), so they work at any resolution.
"""

import logging
from dataclasses import dataclass
from pathlib import Path

import cv2
import httpx
import numpy as np

from samclips import paths

log = logging.getLogger(__name__)

# Where the YuNet model is downloaded from (OpenCV's official model zoo on Hugging Face)
YUNET_URL = "https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx"


@dataclass(frozen=True)
class FaceBox:
    """A detected face; x/y/w/h are fractions of the frame width/height."""

    x: float
    y: float
    w: float
    h: float
    score: float

    @property
    def cx(self) -> float:
        """Horizontal centre (0 = left edge, 1 = right edge)."""
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        """Vertical centre (0 = top, 1 = bottom)."""
        return self.y + self.h / 2

    def inside(self, box: tuple[float, float, float, float]) -> bool:
        """True if this face's centre lies inside the normalised box (x, y, w, h)."""
        bx, by, bw, bh = box
        return bx <= self.cx <= bx + bw and by <= self.cy <= by + bh


def yunet_model_path() -> Path:
    """Local path of the YuNet model (inside C:\\SamClipsData\\models\\vision)."""
    return paths.models_dir() / "vision" / "yunet.onnx"


def ensure_yunet() -> Path | None:
    """Download the YuNet model once; return its path, or None if the download fails."""
    path = yunet_model_path()
    if path.exists() and path.stat().st_size > 100_000:
        return path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        resp = httpx.get(YUNET_URL, follow_redirects=True, timeout=60)
        resp.raise_for_status()
        path.write_bytes(resp.content)
        log.info("Downloaded YuNet face model (%d KB)", len(resp.content) // 1024)
        return path
    except Exception as exc:  # pragma: no cover - network dependent
        log.warning("Could not download YuNet model (%s) — using Haar fallback", exc)
        return None


class FaceDetector:
    """Reusable face detector (create once, call .detect() for many frames)."""

    def __init__(self, min_score: float = 0.6) -> None:
        self.min_score = min_score
        model = ensure_yunet()
        # Neural detector if the model is available, otherwise the classic Haar cascade
        if model is not None:
            self._yunet = cv2.FaceDetectorYN.create(str(model), "", (320, 320), min_score, 0.3, 50)
            self._haar = None
        else:
            self._yunet = None
            self._haar = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")

    def detect(self, frame: np.ndarray) -> list[FaceBox]:
        """Return all faces in a BGR frame, biggest first."""
        h, w = frame.shape[:2]
        boxes: list[FaceBox] = []

        if self._yunet is not None:
            # YuNet needs to know the input size; each row = x, y, w, h, 10 landmark values, score
            self._yunet.setInputSize((w, h))
            _, faces = self._yunet.detect(frame)
            for row in faces if faces is not None else []:
                fx, fy, fw, fh, score = float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[14])
                if score >= self.min_score and fw > 0 and fh > 0:
                    boxes.append(FaceBox(max(0.0, fx / w), max(0.0, fy / h), fw / w, fh / h, score))
        else:
            # Haar works on greyscale and gives no confidence score
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            for fx, fy, fw, fh in self._haar.detectMultiScale(gray, 1.1, 6, minSize=(24, 24)):
                boxes.append(FaceBox(fx / w, fy / h, fw / w, fh / h, 0.7))

        # Biggest face first (usually the main person)
        return sorted(boxes, key=lambda b: b.w * b.h, reverse=True)
