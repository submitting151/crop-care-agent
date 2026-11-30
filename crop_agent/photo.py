"""Small, offline image quality checks. These are heuristics, not diagnosis."""

from pathlib import Path

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError

from .decision import PhotoEvidence, PhotoRegion


def load_upright_photo(path: str | Path) -> Image.Image:
    """Use the same orientation for the preview and pixel coordinates."""
    try:
        with Image.open(path) as source:
            if source.format not in {"JPEG", "MPO", "PNG", "WEBP"}:
                raise ValueError("请使用 JPEG、PNG 或 WebP 图片。")
            if source.width * source.height > 50_000_000:
                raise ValueError("图片超过 5000 万像素，请缩小后重试。")
            return ImageOps.exif_transpose(source)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取这张图片，请确认文件完整，并使用 JPEG、PNG 或 WebP。") from exc


def _exposure(gray: Image.Image) -> tuple[str | None, float, float]:
    histogram = gray.histogram()
    pixels = gray.width * gray.height
    dark = sum(histogram[:30]) / pixels
    bright = sum(histogram[240:]) / pixels
    if dark > 0.8:
        return "dark", dark, bright
    if bright > 0.8:
        return "bright", dark, bright
    return None, dark, bright


def inspect_photo(path: str | Path, *, region: PhotoRegion | None = None) -> PhotoEvidence:
    file = Path(path)
    with load_upright_photo(file) as image:
        gray = image.convert("L")

    region_note = ""
    if region is not None:
        x0, y0, x1, y1 = region
        if not (0 <= x0 < x1 <= gray.width and 0 <= y0 < y1 <= gray.height):
            raise ValueError("请在照片范围内框选叶片。")
        exposure, dark, bright = _exposure(gray.crop(region))
        ratios = f"暗像素 {dark:.0%}，亮像素 {bright:.0%}"
        if exposure == "dark":
            return PhotoEvidence(
                file.name, "limited", f"叶片选区偏暗（{ratios}）。请在光线均匀处补拍。",
                region, exposure,
            )
        if exposure == "bright":
            return PhotoEvidence(
                file.name, "limited", f"叶片选区过亮（{ratios}）。请避开反光后补拍。",
                region, exposure,
            )
        region_note = f"叶片选区亮度未触发补拍（{ratios}）。"

    if min(gray.size) < 240:
        return PhotoEvidence(file.name, "limited", region_note + "原图分辨率偏低，请补拍近照。", region)

    gray.thumbnail((480, 480), Image.Resampling.LANCZOS)
    if region is None:
        exposure, _, _ = _exposure(gray)
        if exposure == "dark":
            return PhotoEvidence(file.name, "limited", "画面大部分偏暗，请改善光照后补拍。")
        if exposure == "bright":
            return PhotoEvidence(file.name, "limited", "画面大部分过亮，请调整光照后补拍。")

    edges = gray.filter(ImageFilter.FIND_EDGES).crop((2, 2, gray.width - 2, gray.height - 2))
    if ImageStat.Stat(edges).mean[0] < 2.5:
        return PhotoEvidence(
            file.name, "limited", region_note + "整图细节偏少，可能模糊或缺乏纹理，请人工复核。", region,
        )
    detail = region_note + "叶片细节请结合原图人工查看。" if region_note else (
        "未发现明显的清晰度或曝光问题，病斑仍需人工观察。"
    )
    return PhotoEvidence(file.name, "usable", detail, region)
