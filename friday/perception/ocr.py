"""OCR module wrapping Tesseract with structured output.

Converts raw Tesseract output into OCRRegion objects with
bounding boxes and confidence scores for the WorldState.
"""

from __future__ import annotations

import logging
import math
import re
from typing import List, Optional, Tuple

try:
    import pytesseract
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False

try:
    from PIL import Image
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False

from friday.perception.types import BoundingBox, OCRRegion
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)


class OCREngine:
    """Tesseract OCR wrapper producing structured OCRRegion objects.

    Usage:
        engine = OCREngine()
        if engine.available:
            regions = engine.extract_regions(image)
            for r in regions:
                print(f"{r.text} @ {r.bbox} (conf={r.confidence:.2f})")
    """

    def __init__(self, min_confidence: float = 0.4, language: str = "eng") -> None:
        """Initialize OCR engine.

        Args:
            min_confidence: Minimum confidence threshold (0-1) for keeping words
            language: Tesseract language code
        """
        self._min_confidence = self._threshold(min_confidence)
        self._language = self._clean_language(language)
        self.last_error: str = ""

    @staticmethod
    def _clean_language(value) -> str:
        """A tesseract language code, never an option string:
        corrupt/control/option-shaped values fall back to eng
        rather than reaching the OCR command line."""
        # Must start alphanumeric with single separators:
        # "--psm"/"-oem"/"eng..x" are option shapes, not codes.
        if isinstance(value, str) and len(value.strip()) <= 32 \
                and re.fullmatch(
                    r"[A-Za-z0-9]+(?:[+_.-][A-Za-z0-9]+)*",
                    value.strip()):
            return value.strip()
        return "eng"

    def _language_now(self) -> str:
        # Re-validate at use: mutation after construction must
        # not smuggle an option string into the OCR call.
        self._language = self._clean_language(
            getattr(self, "_language", "eng"))
        return self._language

    @staticmethod
    def _threshold(value) -> float:
        """Finite threshold in [0,1]; NaN/invalid fails closed
        at the default instead of passing every word."""
        # Strict: a string/bool/out-of-range threshold is
        # corrupt, never clamped to pass-everything (0) or
        # pass-nothing (1) silently.
        if isinstance(value, bool) or not isinstance(
                value, (int, float)):
            return 0.4
        if isinstance(value, int) and not (0 <= value <= 1):
            return 0.4
        number = float(value)
        if not math.isfinite(number) or not (0.0 <= number <= 1.0):
            return 0.4
        return number

    @property
    def available(self) -> bool:
        """Whether OCR is available (Tesseract installed + pytesseract package)."""
        if not TESSERACT_AVAILABLE:
            return False
        # Quick check that tesseract binary is accessible
        try:
            pytesseract.get_tesseract_version()
            # Do not clear last_error: a probe success does not
            # retroactively complete a truncated prior read.
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"tesseract probe failed: "
                               f"{exc_note(exc)}")
            return False

    def extract_text(self, image: object) -> str:
        """Extract plain text from image.

        Args:
            image: PIL Image object

        Returns:
            Extracted text as string
        """
        if not TESSERACT_AVAILABLE:
            self.last_error = "pytesseract not installed"
            return ""
        try:
            text = pytesseract.image_to_string(
                image, lang=self._language_now()).strip()
            if not isinstance(text, str):
                raise TypeError("OCR text is not str")
            self.last_error = (
                "OCR text truncated at 20000 chars"
                if len(text) > 20000 else "")
            from friday.perception.types import _redact_label
            return _redact_label(text, 20000)
        except Exception as exc:  # noqa: BLE001
            # Empty text here is unknown, not a blank image.
            self.last_error = (f"OCR extract failed: "
                               f"{exc_note(exc)}")
            logger.warning("ocr %s", self.last_error)
            return ""

    def extract_regions(
        self,
        image: object,
        min_confidence: Optional[float] = None,
    ) -> List[OCRRegion]:
        """Extract text regions with bounding boxes and confidence.

        Args:
            image: PIL Image object
            min_confidence: Override default confidence threshold

        Returns:
            List of OCRRegion objects
        """
        if not TESSERACT_AVAILABLE:
            self.last_error = "pytesseract not installed"
            return []

        threshold = self._threshold(
            min_confidence if min_confidence is not None
            else self._min_confidence)

        try:
            data = pytesseract.image_to_data(
                image,
                lang=self._language_now(),
                output_type=pytesseract.Output.DICT,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_error = (f"OCR regions failed: "
                               f"{exc_note(exc)}")
            logger.warning("ocr %s", self.last_error)
            return []

        regions: List[OCRRegion] = []
        notes: List[str] = []
        texts = data.get("text", []) if isinstance(data, dict) else []
        if not isinstance(data, dict) or not isinstance(texts, list):
            self.last_error = "OCR data malformed: no text list"
            return []
        for column in ("conf", "left", "top", "width", "height"):
            values = data.get(column)
            if not isinstance(values, list) \
                    or len(values) != len(texts):
                notes.append(
                    "OCR data malformed: column length mismatch")
                break
        n_boxes = len(texts)
        if n_boxes > 5000:
            notes.append(
                f"OCR rows truncated at 5000 of {n_boxes}")

        for i in range(min(n_boxes, 5000)):
            if not isinstance(texts[i], str):
                if texts[i] is not None and \
                        "OCR row malformed: text not str" not in notes:
                    notes.append("OCR row malformed: text not str")
                continue
            text = texts[i].strip()
            if not text:
                continue
            try:
                if isinstance(data["conf"][i], bool):
                    raise TypeError("conf is bool")
                raw_conf = float(data["conf"][i])
                def _coord(value):
                    if isinstance(value, bool):
                        raise TypeError("coord is bool")
                    number = float(value)
                    if not math.isfinite(number) or \
                            abs(number) > 100000:
                        raise ValueError("coord out of range")
                    return int(number)
                bbox = BoundingBox(
                    x=_coord(data["left"][i]),
                    y=_coord(data["top"][i]),
                    width=_coord(data["width"][i]),
                    height=_coord(data["height"][i]),
                )
            except Exception as exc:  # noqa: BLE001
                note = f"OCR row malformed: {exc_note(exc)}"
                if note not in notes:
                    notes.append(note)
                logger.warning("ocr %s", note)
                continue
            # Tesseract uses -1 for unknown confidence; NaN
            # comparisons are False and would pass any
            # threshold. Unknown is never high confidence.
            # >100 is corrupt output, not perfect confidence.
            if not math.isfinite(raw_conf) or raw_conf < 0 \
                    or raw_conf > 100:
                if "OCR row confidence unknown" not in notes:
                    notes.append("OCR row confidence unknown")
                continue
            if bbox.width <= 0 or bbox.height <= 0 \
                    or bbox.x < 0 or bbox.y < 0 \
                    or bbox.x > 100000 or bbox.y > 100000 \
                    or bbox.width > 100000 or bbox.height > 100000:
                if "OCR row geometry unknown" not in notes:
                    notes.append("OCR row geometry unknown")
                continue
            if len(text) > 500 and \
                    "OCR region text truncated" not in notes:
                notes.append("OCR region text truncated")
            conf = raw_conf / 100.0
            if conf < threshold:
                continue

            if len(regions) >= 2000:
                notes.append(
                    "OCR regions truncated at 2000")
                break
            regions.append(OCRRegion(
                text=text[:500],
                bbox=bbox,
                confidence=conf,
                language=self._language_now(),
            ))

        # Partial/truncated/malformed rows are never a clean
        # complete read: the note survives the return.
        self.last_error = "; ".join(notes)[:1500]
        return regions

    def extract_from_region(
        self,
        image: object,
        region: Tuple[int, int, int, int],
        min_confidence: Optional[float] = None,
    ) -> List[OCRRegion]:
        """Extract text from a specific image region.

        Args:
            image: PIL Image object
            region: (left, top, width, height) crop area
            min_confidence: Override default confidence threshold

        Returns:
            List of OCRRegion objects with coordinates adjusted to full image space
        """
        if not PIL_AVAILABLE or not isinstance(image, Image.Image):
            self.last_error = "OCR region unknown: PIL image unavailable"
            return []
        if not isinstance(region, (tuple, list)) or len(region) != 4 \
                or any(isinstance(v, bool)
                       or not isinstance(v, int) for v in region):
            self.last_error = "OCR region invalid: not 4 int coords"
            return []
        left, top, width, height = region
        try:
            img_w, img_h = image.size
            if not all(isinstance(v, int)
                       and not isinstance(v, bool)
                       for v in (img_w, img_h)):
                raise TypeError("image size corrupt")
        except Exception as exc:  # noqa: BLE001
            self.last_error = (
                f"OCR region unknown: image size unreadable: "
                f"{exc_note(exc)}")
            return []
        if width <= 0 or height <= 0 or left < 0 or top < 0 \
                or left + width > img_w or top + height > img_h:
            # A crop past the frame pads/fabricates pixels and
            # coordinates; it is unknown, not a wider read.
            self.last_error = "OCR region invalid: outside image"
            return []
        try:
            cropped = image.crop((left, top, left + width, top + height))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"OCR crop failed: {exc_note(exc)}"
            return []
        regions = self.extract_regions(cropped, min_confidence=min_confidence)

        # Adjust coordinates to full image space
        adjusted: List[OCRRegion] = []
        for r in regions:
            adjusted_bbox = BoundingBox(
                x=r.bbox.x + left,
                y=r.bbox.y + top,
                width=r.bbox.width,
                height=r.bbox.height,
            )
            adjusted.append(OCRRegion(
                text=r.text,
                bbox=adjusted_bbox,
                confidence=r.confidence,
                language=r.language,
            ))

        return adjusted
