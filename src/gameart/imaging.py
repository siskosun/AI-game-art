"""Deterministic raster processing. These checks do not judge artistic quality."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import warnings

from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps


MAX_SOURCE_PIXELS = 4096 * 4096
MAX_SOURCE_BYTES = 64 * 1024 * 1024
_KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load(path: Path) -> Image.Image:
    path = Path(path)
    if path.stat().st_size > MAX_SOURCE_BYTES:
        raise ValueError("Image exceeds the 64 MiB file limit")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as original:
            if original.format not in {"PNG", "JPEG", "WEBP"}:
                raise ValueError("Only PNG, JPEG and WebP raster images are supported")
            if original.width * original.height > MAX_SOURCE_PIXELS:
                raise ValueError("Image exceeds the 16 megapixel input limit")
            if getattr(original, "n_frames", 1) != 1:
                raise ValueError("Animated files must be explicitly converted to sprite sheets")
            image = ImageOps.exif_transpose(original).convert("RGBA")
            image.load()
            return image


def _pixels(image: Image.Image):
    # Keep iteration bounded even on Pillow versions whose flattened API returns a tuple.
    for top in range(0, image.height, 64):
        band = image.crop((0, top, image.width, min(top + 64, image.height)))
        iterator = getattr(band, "get_flattened_data", band.getdata)
        yield from iterator()


def _dimensions(spec: dict) -> tuple[int, int]:
    width, height = spec.get("width"), spec.get("height")
    if any(isinstance(v, bool) or not isinstance(v, int) or not 8 <= v <= 4096 for v in (width, height)):
        raise ValueError("Width and height must be integers between 8 and 4096")
    return width, height


def _save_new(image: Image.Image, destination: Path) -> None:
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation also protects an original image from accidental overwrite.
    with destination.open("xb") as stream:
        try:
            image.save(stream, format="PNG", optimize=False, compress_level=9)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def _check(name: str, passed: bool, message: str, severity: str = "error", **data) -> dict:
    return {"name": name, "passed": passed, "severity": severity, "message": message, **data}


def inspect_image(path: Path, spec: dict, palette: list[str] | None = None) -> dict:
    """Check file properties; heuristic warnings never certify style/readability."""
    checks: list[dict] = []
    try:
        width, height = _dimensions(spec)
        image = _load(Path(path))
    except (OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        return {"passed": False, "checks": [_check("decode", False, str(exc))], "width": None, "height": None}
    checks.append(_check("decode", True, "Decoded a bounded, single-frame raster image"))
    checks.append(_check("dimensions", image.size == (width, height),
                         f"Expected {width} × {height}; received {image.width} × {image.height}"))
    alpha = image.getchannel("A")
    histogram = alpha.histogram()
    total = image.width * image.height
    visible = total - histogram[0]
    transparent = histogram[0]
    partial = total - histogram[0] - histogram[255]
    checks.append(_check("nonempty", visible > 0, f"{visible} pixels have visible alpha", visible_pixels=visible))
    if spec.get("transparent", True):
        checks.append(_check("transparency", transparent + partial > 0 and visible > 0,
                             "Transparent pixels are required around the artwork"))
    else:
        checks.append(_check("opaque", histogram[255] == total, "An opaque asset must have alpha 255 throughout"))
    if spec.get("pixel_art", False):
        checks.append(_check("pixel_alpha", partial == 0,
                             "Pixel art uses binary alpha; fractional edge alpha requires explicit redesign",
                             partial_alpha_pixels=partial))
    limit = spec.get("max_colors", spec.get("palette_limit"))
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 4096:
            checks.append(_check("color_budget", False, "max_colors must be an integer from 1 to 4096"))
        else:
            colors = set()
            for pixel in _pixels(image):
                if pixel[3]:
                    colors.add(pixel[:3])
                    if len(colors) > limit:
                        break
            checks.append(_check("color_budget", len(colors) <= limit,
                                 f"Visible RGB color budget: {limit}",
                                 color_count=len(colors), count_is_lower_bound=len(colors) > limit))
    if palette:
        try:
            allowed = {ImageColor.getrgb(value)[:3] for value in palette}
            if not allowed:
                raise ValueError("Palette must not be empty")
            if spec.get("palette_policy") == "exact":
                mismatch = sum(1 for pixel in _pixels(image) if pixel[3] and pixel[:3] not in allowed)
                checks.append(_check("palette", mismatch == 0, "Exact palette membership is required",
                                     off_palette_pixels=mismatch))
            else:
                # Bounded deterministic samples, explicitly advisory rather than a style gate.
                sample = image.resize((min(64, image.width), min(64, image.height)), Image.Resampling.NEAREST)
                pixels = [p[:3] for p in _pixels(sample) if p[3] > 127]
                close = sum(min(sum((p[i] - c[i]) ** 2 for i in range(3)) for c in allowed) <= 75 ** 2 for p in pixels)
                ratio = close / len(pixels) if pixels else 0
                checks.append(_check("palette_sample", ratio >= .5,
                                     "Sampled palette proximity is advisory; shading and materials may legitimately differ",
                                     severity="warning", sampled_pixels=len(pixels), near_palette_fraction=round(ratio, 4)))
        except (ValueError, TypeError) as exc:
            checks.append(_check("palette", False, f"Invalid palette: {exc}"))
    bbox = alpha.getbbox()
    occupancy = visible / total
    for key, comparison in (("min_occupancy", lambda value: occupancy >= value), ("max_occupancy", lambda value: occupancy <= value)):
        value = spec.get(key)
        if value is not None:
            valid = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= 1
            checks.append(_check(key, valid and comparison(value),
                                 f"Visible alpha occupancy is {occupancy:.4f}; {key} is {value}",
                                 visible_occupancy=round(occupancy, 6)))
    if bbox:
        touches = bbox[0] == 0 or bbox[1] == 0 or bbox[2] == image.width or bbox[3] == image.height
        checks.append(_check("canvas_edge", not touches or not spec.get("transparent", True),
                             "Artwork reaches a canvas edge; inspect for clipping in context" if touches else "Artwork has transparent canvas margins",
                             severity="warning", visible_bbox=list(bbox)))
    # Fractional-alpha white/black pixels may be a matte, but can also be intentional.
    sample = image.resize((min(128, image.width), min(128, image.height)), Image.Resampling.NEAREST)
    suspects = sum(1 for r, g, b, a in _pixels(sample) if 0 < a < 255 and (min(r, g, b) > 245 or max(r, g, b) < 10))
    checks.append(_check("edge_matte_hint", suspects == 0,
                         "Inspect light/dark edge pixels against contrasting backgrounds" if suspects else "No sampled extreme-color fractional-alpha edge pixels",
                         severity="warning", sampled_suspect_pixels=suspects))
    return {"passed": all(c["passed"] or c["severity"] != "error" for c in checks),
            "checks": checks, "width": image.width, "height": image.height,
            "sha256": sha256_file(Path(path)), "visible_bbox": list(bbox) if bbox else None,
            "transparent_fraction": round(transparent / total, 6),
            "visible_occupancy": round(occupancy, 6),
            "partial_alpha_fraction": round(partial / total, 6), "visual_review": "not_performed"}


def normalize_image(source: Path, destination: Path, spec: dict) -> dict:
    """Fit the full source canvas without cropping or stretching; preserve pivot coordinates."""
    width, height = _dimensions(spec)
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        raise ValueError("Normalization cannot replace the original source")
    image = _load(source)
    scale = min(width / image.width, height / image.height)
    fitted = (max(1, min(width, round(image.width * scale))), max(1, min(height, round(image.height * scale))))
    resample = Image.Resampling.NEAREST if spec.get("pixel_art", False) else Image.Resampling.LANCZOS
    resized = image.resize(fitted, resample) if fitted != image.size else image.copy()
    background = (0, 0, 0, 0) if spec.get("transparent", True) else ImageColor.getcolor(spec.get("background", "#ffffff"), "RGBA")
    if not spec.get("transparent", True) and background[3] != 255:
        raise ValueError("Opaque normalization requires an opaque background")
    canvas = Image.new("RGBA", (width, height), background)
    offset = ((width - fitted[0]) // 2, (height - fitted[1]) // 2)
    canvas.alpha_composite(resized, offset)
    _save_new(canvas, destination)
    return {"operation": "fit_canvas", "source_size": list(image.size), "output_size": [width, height],
            "fitted_size": list(fitted), "offset": list(offset), "resampler": "nearest" if spec.get("pixel_art") else "lanczos",
            "source_sha256": sha256_file(source), "output_sha256": sha256_file(destination),
            "preserved_source_canvas": True, "alpha_background": list(background)}


def _font(size: int = 13) -> ImageFont.ImageFont:
    # Use a system CJK font when present so Chinese asset names remain readable.
    # Fonts are not redistributed with the application.
    for candidate in (
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "DejaVuSans.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def contact_sheet(entries: list[dict], destination: Path) -> Path:
    if not entries or len(entries) > 256:
        raise ValueError("A contact sheet requires 1 to 256 images")
    columns = min(5, math.ceil(math.sqrt(len(entries))))
    cell_w, cell_h, gap = 240, 272, 16
    rows = math.ceil(len(entries) / columns)
    sheet = Image.new("RGB", (columns * (cell_w + gap) + gap, rows * (cell_h + gap) + gap), "#152028")
    draw = ImageDraw.Draw(sheet)
    for index, entry in enumerate(entries):
        x, y = gap + index % columns * (cell_w + gap), gap + index // columns * (cell_h + gap)
        draw.rounded_rectangle((x, y, x + cell_w, y + cell_h), radius=12, fill="#23313a")
        preview = Image.new("RGBA", (cell_w - 24, 216), "#e9e8e2")
        checker = ImageDraw.Draw(preview)
        for cy in range(0, preview.height, 12):
            for cx in range(0, preview.width, 12):
                if (cx // 12 + cy // 12) % 2:
                    checker.rectangle((cx, cy, cx + 11, cy + 11), fill="#d9dad4")
        image = _load(Path(entry["path"]))
        image.thumbnail((preview.width - 24, preview.height - 24), Image.Resampling.NEAREST if entry.get("spec", {}).get("pixel_art") else Image.Resampling.LANCZOS)
        preview.alpha_composite(image, ((preview.width - image.width) // 2, (preview.height - image.height) // 2))
        sheet.paste(preview.convert("RGB"), (x + 12, y + 12))
        label = str(entry.get("name", entry.get("slug", entry.get("id", "asset"))))[:28]
        draw.text((x + 12, y + 238), label, font=_font(), fill="#f4eee1")
    _save_new(sheet, Path(destination))
    return Path(destination)


def _power2(value: int) -> int:
    return 1 << max(0, value - 1).bit_length()


def _atlas_key(entry: dict) -> str:
    value = str(entry.get("slug", entry.get("id", "")))
    if not _KEY.fullmatch(value):
        raise ValueError("Atlas keys must use letters, digits, hyphens or underscores")
    return value


def _pivot(spec: dict) -> list[float]:
    pivot = spec.get("pivot", [.5, .5])
    if not isinstance(pivot, (list, tuple)) or len(pivot) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in pivot):
        raise ValueError("Pivot must contain two finite values between 0 and 1")
    return list(pivot)


def build_atlas(entries: list[dict], destination: Path, max_size: int = 2048, padding: int = 2) -> dict:
    """Pack untrimmed rectangles with edge extrusion into a deterministic single-page atlas."""
    destination = Path(destination)
    if destination.exists():
        raise FileExistsError("Atlas output directory must be new")
    if not entries or len(entries) > 256 or max_size not in {256, 512, 1024, 2048, 4096, 8192} or not 0 <= padding <= 16:
        raise ValueError("Use 1..256 assets, a power-of-two atlas limit from 256 to 8192, and padding 0..16")
    loaded, keys = [], set()
    for entry in entries:
        key = _atlas_key(entry)
        if key.casefold() in keys:
            raise ValueError("Duplicate atlas key")
        keys.add(key.casefold())
        image = _load(Path(entry["path"]))
        loaded.append((key, image, _pivot(entry.get("spec", {}))))
    loaded.sort(key=lambda item: (-item[1].height, -item[1].width, item[0]))
    largest = max(image.width + 2 * padding for _, image, _ in loaded)
    best = None
    width = _power2(largest)
    while width <= max_size:
        x = y = row_height = 0
        positions = {}
        for key, image, _ in loaded:
            outer_w, outer_h = image.width + 2 * padding, image.height + 2 * padding
            if x and x + outer_w > width:
                y, x, row_height = y + row_height, 0, 0
            positions[key] = (x + padding, y + padding)
            x += outer_w
            row_height = max(row_height, outer_h)
        height = _power2(y + row_height)
        if height <= max_size:
            candidate = (width * height, max(width, height), width, height, positions)
            if best is None or candidate[:4] < best[:4]:
                best = candidate
        width *= 2
    if best is None:
        raise ValueError("Assets do not fit in a single atlas; export a smaller batch or increase max_size")
    _, _, width, height, positions = best
    atlas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    frames = {}
    for key, image, pivot in loaded:
        x, y = positions[key]
        atlas.paste(image, (x, y))
        if padding:
            # Duplicate boundary texels, including their original alpha; never paint a matte.
            atlas.paste(image.crop((0, 0, image.width, 1)).resize((image.width, padding), Image.Resampling.NEAREST), (x, y - padding))
            atlas.paste(image.crop((0, image.height - 1, image.width, image.height)).resize((image.width, padding), Image.Resampling.NEAREST), (x, y + image.height))
            atlas.paste(image.crop((0, 0, 1, image.height)).resize((padding, image.height), Image.Resampling.NEAREST), (x - padding, y))
            atlas.paste(image.crop((image.width - 1, 0, image.width, image.height)).resize((padding, image.height), Image.Resampling.NEAREST), (x + image.width, y))
            for cx, cy, ix, iy in [(x-padding, y-padding, 0, 0), (x+image.width, y-padding, image.width-1, 0), (x-padding, y+image.height, 0, image.height-1), (x+image.width, y+image.height, image.width-1, image.height-1)]:
                atlas.paste(Image.new("RGBA", (padding, padding), image.getpixel((ix, iy))), (cx, cy))
        frames[key] = {"frame": {"x": x, "y": y, "w": image.width, "h": image.height},
                       "rotated": False, "trimmed": False,
                       "spriteSourceSize": {"x": 0, "y": 0, "w": image.width, "h": image.height},
                       "sourceSize": {"w": image.width, "h": image.height}, "pivot": {"x": pivot[0], "y": pivot[1]}}
    data = {"frames": dict(sorted(frames.items())),
            "meta": {"app": "AI Game Art", "version": "1", "image": "atlas.png", "format": "RGBA8888",
                     "size": {"w": width, "h": height}, "scale": "1", "padding": padding, "extrude": padding}}
    destination.mkdir(parents=True, exist_ok=False)
    try:
        _save_new(atlas, destination / "atlas.png")
        (destination / "atlas.json").write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(destination)
        raise
    return data


def slice_sheet(source: Path, destination: Path, columns: int, rows: int) -> list[Path]:
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in (columns, rows)) or columns * rows > 1024:
        raise ValueError("Sprite sheet grid must contain 1 to 1024 cells")
    image = _load(Path(source))
    if image.width % columns or image.height % rows:
        raise ValueError("Sprite sheet dimensions must be divisible by columns and rows")
    width, height = image.width // columns, image.height // rows
    if not width or not height:
        raise ValueError("Sprite sheet cells must have positive dimensions")
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=False)
    frames = []
    try:
        for index in range(columns * rows):
            x, y = index % columns * width, index // columns * height
            frame = destination / f"frame_{index:04d}.png"
            _save_new(image.crop((x, y, x + width, y + height)), frame)
            frames.append(frame)
    except BaseException:
        shutil.rmtree(destination)
        raise
    return frames
