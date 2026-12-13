import hashlib
import json
import math
import os
from pathlib import Path
from PIL import Image, ImageOps

# Existing product sheets can reach 184 MP. Enforce separate bounds below.
Image.MAX_IMAGE_PIXELS = 250_000_000


def safe_size(width, height, max_side=1280, divisor=32):
    scale = min(1.0, max_side / max(width, height))
    return max(divisor, round(width * scale / divisor) * divisor), max(divisor, round(height * scale / divisor) * divisor)


PREPROCESS_VERSION = 5


def material_ref_max_dim():
    return int(os.getenv("STUDIO_MATERIAL_REF_MAX_DIM", "768"))


def material_ref_crop_mode():
    mode = os.getenv("STUDIO_MATERIAL_REF_CROP_MODE", "full").strip().lower()
    if mode not in ("full", "margin_trim", "center_square"):
        raise ValueError(f"Unsupported STUDIO_MATERIAL_REF_CROP_MODE: {mode}")
    return mode


def material_ref_trim_pct():
    pct = float(os.getenv("STUDIO_MATERIAL_REF_TRIM_PCT", "8.0"))
    if not 0.0 <= pct < 40.0:
        raise ValueError("STUDIO_MATERIAL_REF_TRIM_PCT must be between 0 and 40")
    return pct


def _crop_material_swatch(image, crop_mode, trim_pct):
    w, h = image.size
    if crop_mode == "margin_trim" and trim_pct > 0:
        dx = int(round(w * (trim_pct / 100.0)))
        dy = int(round(h * (trim_pct / 100.0)))
        if w - 2 * dx >= 32 and h - 2 * dy >= 32:
            return image.crop((dx, dy, w - dx, h - dy))
    elif crop_mode == "center_square":
        side = min(w, h)
        left = (w - side) // 2
        top = (h - side) // 2
        return image.crop((left, top, left + side, top + side))
    return image


def reference_cache_key(source_hash, max_side=None, *, crop_mode=None, trim_pct=None):
    c_mode = material_ref_crop_mode() if crop_mode is None else crop_mode
    t_pct = material_ref_trim_pct() if trim_pct is None else float(trim_pct)
    config = {
        "source_sha256": source_hash,
        "max_side": material_ref_max_dim() if max_side is None else int(max_side),
        "crop_mode": c_mode,
        "trim_pct": t_pct if c_mode == "margin_trim" else 0.0,
        "resampling": "lanczos",
        "padding": "edge-replicate",
        "divisor": 32,
        "version": PREPROCESS_VERSION,
    }
    payload = json.dumps(config, sort_keys=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def normalize(source, destination, *, material=False, size=None, max_side=None, crop_mode=None):
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as original:
        if original.width * original.height > (250_000_000 if material else 40_000_000):
            raise ValueError("Image is too large")
        original.draft("RGB", (2048, 2048)) if material else None
        image = ImageOps.exif_transpose(original)
        if material and image.info.get("icc_profile"):
            from PIL import ImageCms
            import io
            try:
                image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(image.info["icc_profile"])),
                    ImageCms.createProfile("sRGB"), outputMode="RGB")
            except (ImageCms.PyCMSError, OSError, ValueError) as exc:
                raise ValueError(f"Invalid material color profile: {source}") from exc
        image = image.convert("RGB")
        if material:
            image = _crop_material_swatch(image, crop_mode if crop_mode is not None else material_ref_crop_mode(), material_ref_trim_pct())
        building_max_dim = int(os.getenv("STUDIO_BUILDING_MAX_DIM", "1280"))
        material_max_dim = int(max_side) if max_side is not None else material_ref_max_dim()
        if material:
            import numpy as np
            if size is None:
                limit = (material_max_dim // 32) * 32
                if limit < 32:
                    raise ValueError("Material reference max dimension must be >=32")
                image.thumbnail((limit, limit), Image.Resampling.LANCZOS)
                target = tuple(math.ceil(n / 32) * 32 for n in image.size)
            else:
                target = tuple(size)
                image.thumbnail(target, Image.Resampling.LANCZOS)
            x, y = target[0] - image.width, target[1] - image.height
            if x < 0 or y < 0:
                raise ValueError("Invalid material target dimensions")
            padded = np.pad(np.asarray(image), ((y // 2, y - y // 2),
                (x // 2, x - x // 2), (0, 0)), mode="edge")
            Image.fromarray(padded).save(destination, format="PNG")
        else:
            target = size or safe_size(image.width, image.height, building_max_dim)
            image.resize(target, Image.Resampling.LANCZOS).save(destination, format="PNG")
    return target


def prepare_building(source, destination, max_side=1280):
    """Uniform resize, then edge padding; never stretch the building to a grid."""
    with Image.open(source) as original:
        if original.width * original.height > 40_000_000:
            raise ValueError("Building photo exceeds 40 megapixels")
        image = ImageOps.exif_transpose(original).convert("RGB")
        source_size = list(image.size)
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        width, height = image.size
        canvas = (math.ceil(width / 32) * 32, math.ceil(height / 32) * 32)
        left, top = (canvas[0] - width) // 2, (canvas[1] - height) // 2
        padded = Image.new("RGB", canvas)
        padded.paste(image, (left, top))
        # Replicate boundary pixels without cropping/warping the photographed content.
        if left:
            padded.paste(image.crop((0, 0, 1, height)).resize((left, height)), (0, top))
        right = canvas[0] - left - width
        if right:
            padded.paste(image.crop((width - 1, 0, width, height)).resize((right, height)), (left + width, top))
        if top:
            padded.paste(padded.crop((0, top, canvas[0], top + 1)).resize((canvas[0], top)), (0, 0))
        bottom = canvas[1] - top - height
        if bottom:
            padded.paste(padded.crop((0, top + height - 1, canvas[0], top + height)).resize((canvas[0], bottom)), (0, top + height))
        padded.save(destination, format="PNG")
    return {"source_size": source_size, "content_size": [width, height], "model_size": list(canvas),
            "content_box": [left, top, left + width, top + height]}


def restore_framing(source, destination, geometry):
    """Remove only our temporary padding and restore the input's oriented pixel size."""
    destination = Path(destination)
    with Image.open(source) as image:
        if list(image.size) != geometry["model_size"]:
            raise RuntimeError("Model output canvas changed; refusing to stretch it into the original framing")
        content = image.convert("RGB").crop(tuple(geometry["content_box"]))
        if list(content.size) != geometry["source_size"]:
            content = content.resize(tuple(geometry["source_size"]), Image.Resampling.LANCZOS)
        temporary = destination.with_suffix(".png.part")
        content.save(temporary, format="PNG")
        temporary.replace(destination)


def video_size(width, height):
    # Fit the same aspect within ~400k pixels; no fixed landscape crop.
    scale = min(1.0, math.sqrt(399360 / (width * height)))
    return max(64, round(width * scale / 16) * 16), max(64, round(height * scale / 16) * 16)
