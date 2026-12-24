"""Helper evidence untuk test: screenshot berlabel per langkah & titik validasi.

Setiap langkah
penting meninggalkan screenshot bernama di `runs/<id>/evidence/`.
Gunakan `snap_val(driver, tc_code, label, element=...)` pada titik validasi
agar file diberi prefix `VAL_`, ditandai langsung di gambar (frame hijau +
kotak highlight pada elemen yang divalidasi), dan tampil dengan badge VALIDASI.
"""
import os
import re
from pathlib import Path

_RUN_DIR = os.getenv("MAHYRAI_RUN_DIR")
EVIDENCE_DIR = Path(_RUN_DIR) / "evidence" if _RUN_DIR else None


def _annotate_validation(path: Path, tc_code: str, label: str, driver=None, element=None):
    """Gambar penanda VALIDASI (banner + border hijau + kotak elemen) ke PNG."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return

    try:
        img = Image.open(path).convert("RGBA")
        w, h = img.size
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Border hijau di sekeliling screenshot
        bw = max(6, w // 140)
        draw.rectangle([0, 0, w - 1, h - 1], outline=(5, 150, 105, 235), width=bw)

        # Highlight kotak elemen jika element/list element diberikan
        if element is not None:
            elems = element if isinstance(element, (list, tuple)) else [element]
            sx, sy = 1.0, 1.0
            if driver is not None:
                try:
                    win = driver.get_window_size()
                    if win and win.get("width"):
                        sx = w / float(win["width"])
                        sy = h / float(win["height"])
                except Exception:
                    pass
            for el in elems:
                if el is None:
                    continue
                try:
                    r = el if isinstance(el, dict) else el.rect
                    x1 = max(0, int(r["x"] * sx) - 4)
                    y1 = max(0, int(r["y"] * sy) - 4)
                    x2 = min(w - 1, int((r["x"] + r["width"]) * sx) + 4)
                    y2 = min(h - 1, int((r["y"] + r["height"]) * sy) + 4)
                    draw.rectangle([x1, y1, x2, y2], fill=(16, 185, 129, 38), outline=(16, 185, 129, 255), width=max(5, w // 160))
                except Exception:
                    pass

        # Banner stamp VALIDASI di atas gambar
        bar_h = max(44, h // 32)
        draw.rectangle([bw, bw, w - bw - 1, bw + bar_h], fill=(5, 150, 105, 225))
        font = ImageFont.load_default()
        txt = f"VALIDASI  |  {tc_code}  ·  {label}"
        draw.text((bw + 16, bw + max(8, (bar_h - 14) // 2)), txt, fill=(255, 255, 255, 255), font=font)

        out = Image.alpha_composite(img, overlay).convert("RGB")
        out.save(path, format="PNG")
    except Exception:
        pass


def snap(driver, label, validate=False, tc_code="", element=None):
    """Simpan screenshot layar saat ini sebagai `<label>.png` (atau `VAL_<label>.png`)."""
    if os.getenv("MAHYRAI_EVIDENCE_SCREENSHOT", "1") == "0":
        return None
    if EVIDENCE_DIR is None:
        return None
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label)).strip("_") or "step"
    if validate and not safe.startswith("VAL_"):
        safe = f"VAL_{safe}"
    try:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        path = EVIDENCE_DIR / f"{safe}.png"
        if hasattr(driver, "get_screenshot_as_file"):
            driver.get_screenshot_as_file(str(path))
        else:
            driver.screenshot(path=str(path))
        if validate:
            _annotate_validation(path, tc_code or safe, label, driver=driver, element=element)
        tag = "VAL ✓" if validate else "snap"
        print(f"[evidence] {tag} → {path.name}", flush=True)
        return path
    except Exception as exc:  # evidence tidak boleh menggagalkan test
        print(f"[evidence] snap gagal ({label}): {exc}", flush=True)
        return None


def snap_val(driver, tc_code, label, element=None):
    """Simpan screenshot titik validasi dengan prefix `VAL_<TC_CODE>_<label>.png` + highlight."""
    code = re.sub(r"[^A-Za-z0-9-]+", "_", str(tc_code)).strip("_")
    return snap(driver, f"VAL_{code}_{label}", validate=True, tc_code=tc_code, element=element)
