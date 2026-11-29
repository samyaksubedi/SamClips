"""
vision/bodies.py — find whole people when no face is visible (PLAN "Scaling safely" G).

Face detection misses someone who is turned away, small or far (IRL streams, walking, sport). Then
the clipper used to fall back to the blurred full picture. OpenCV's built-in HOG people detector
(no model download, CPU) finds standing / walking people, so the window can follow the person.

Boxes are NORMALISED (0–1 of the frame size) like faces.FaceBox, and come back as FaceBox objects
whose box is the upper part of the body (head + shoulders), so the rest of the analyzer can treat a
body exactly like a face when it tracks.
"""

import logging

import cv2
import numpy as np

from samclips.services.vision.faces import FaceBox

log = logging.getLogger(__name__)

MIN_BODY_H = 0.25  # people shorter than this (fraction of the frame height) are background
HEAD_SHARE = 0.3  # the top 30 % of a body box ≈ head + shoulders (what a 9:16 window should centre)


class BodyDetector:
    """Reusable people detector (create once, call .detect() for many frames)."""

    def __init__(self) -> None:
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def detect(self, frame: np.ndarray) -> list[FaceBox]:
        """People in a BGR frame as head-and-shoulders boxes, biggest first."""
        h, w = frame.shape[:2]
        rects, weights = self._hog.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.05)
        out = []
        for (x, y, bw, bh), score in zip(rects, np.ravel(weights) if len(rects) else [], strict=False):
            if bh / h < MIN_BODY_H or float(score) < 0.4:
                continue
            out.append(FaceBox(x / w, y / h, bw / w, (bh * HEAD_SHARE) / h, float(min(1.0, score))))
        return sorted(_merge(out), key=lambda b: b.w * b.h, reverse=True)


def _merge(boxes: list[FaceBox]) -> list[FaceBox]:
    """HOG often finds the same person twice at two scales → keep one box per person."""
    kept: list[FaceBox] = []
    for b in sorted(boxes, key=lambda b: -b.score):
        if all(abs(b.cx - k.cx) > max(b.w, k.w) * 0.5 for k in kept):
            kept.append(b)
    return kept
