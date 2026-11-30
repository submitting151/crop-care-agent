"""Analyze a manually selected leaf region with the configured vision service."""

import base64
import io
import json
import os
import re
from hashlib import sha256
from pathlib import Path
from sqlite3 import Error as SQLiteError

from PIL import Image

from .decision import PhotoRegion, VisionEvidence
from .photo import load_upright_photo

OPENAI_MODEL = "gpt-6.1-terra"
DEEPSEEK_MODEL = "deepseek-flash"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = PROJECT_ROOT / ".env.local"
DEEPSEEK_ENV_FILE = PROJECT_ROOT / ".env.deepseek.local"
PROVIDER_NAMES = {"deepseek": "DeepSeek", "openai": "OpenAI"}
STATUS_LABELS = {
    "no_leaf": "未见可辨认叶片",
    "unclear": "图像证据不足",
    "no_visible_symptoms": "未见明显异常",
    "visible_symptoms": "可见异常症状",
}
OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": list(STATUS_LABELS)},
        "symptoms": {"type": "array", "items": {"type": "string"}, "maxItems": 4},
        "candidates": {"type": "array", "items": {"type": "string"}, "maxItems": 2},
        "limitation": {"type": "string"},
    },
    "required": ["status", "symptoms", "candidates", "limitation"],
    "additionalProperties": False,
}
INSTRUCTIONS = """你在为田间巡查记录提供视觉观察。以简体中文描述给定裁图中能看见的内容。
status 取值：no_leaf 表示无可辨认叶片，unclear 表示有疑似叶片但画面不足以判断，
no_visible_symptoms 表示可见叶片上未见明显异常，visible_symptoms 表示可见异常。
symptoms 只描述可见的颜色、形状、分布等特征。未见叶片或明显异常时留空。
只有能看到明确症状、且用户已给出作物种类时，才可给出最多两个待人工复核的候选病种。
常见症状、遮挡或相似病害无法区分时，candidates 留空，并在 limitation 说明缺什么证据。
仅观察这个区域。不要确诊、推断发病原因、给药或编造图中没有的信息。"""
JSON_INSTRUCTIONS = INSTRUCTIONS + """
只返回一个 JSON 对象，使用这四个字段。例如：
{"status":"no_leaf","symptoms":[],"candidates":[],"limitation":"选区内只有背景，请重新框选叶片。"}"""


class VisionAnalysisError(RuntimeError):
    """A safe error message to show in the desktop window."""


def configured_provider() -> str:
    return "openai" if os.getenv("CROP_VISION_PROVIDER", "").strip().lower() == "openai" else "deepseek"


def _read_key(provider: str) -> str:
    variable, env_file = (
        ("DEEPSEEK_API_KEY", DEEPSEEK_ENV_FILE) if provider == "deepseek" else ("OPENAI_API_KEY", ENV_FILE)
    )
    try:
        with env_file.open(encoding="utf-8-sig") as handle:
            for line in handle:
                name, _, value = line.partition("=")
                if name.strip() == variable and value.strip():
                    return value.strip()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise VisionAnalysisError("无法读取项目的 API 密钥设置。") from exc
    return os.getenv(variable, "").strip()


def has_deepseek_key() -> bool:
    return bool(_read_key("deepseek"))


def save_deepseek_key(key: str) -> None:
    value = key.strip()
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]+", value):
        raise VisionAnalysisError("请粘贴从 DeepSeek 官方开放平台获取的完整 API Key。")
    try:
        fd = os.open(DEEPSEEK_ENV_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(f"DEEPSEEK_API_KEY={value}\n")
    except FileExistsError as exc:
        raise VisionAnalysisError("项目已有 .env.deepseek.local。请检查该文件里的密钥设置。") from exc
    except OSError as exc:
        raise VisionAnalysisError("无法保存 DeepSeek 密钥。请检查项目文件夹是否可写。") from exc


CROP_CACHE_VERSION = "v1"


def _crop_rgb(path: Path, region: PhotoRegion | None) -> Image.Image:
    with load_upright_photo(path) as photo:
        region = region or (0, 0, photo.width, photo.height)
        x0, y0, x1, y1 = region
        if not (0 <= x0 < x1 <= photo.width and 0 <= y0 < y1 <= photo.height):
            raise VisionAnalysisError("选区超出了当前照片。请重新框选。")
        crop = photo.crop(region).convert("RGB")
        crop.thumbnail((2048, 2048))
        crop.info.clear()
        return crop


def _crop_png(path: Path, region: PhotoRegion | None) -> bytes:
    with _crop_rgb(path, region) as crop, io.BytesIO() as buffer:
        crop.save(buffer, format="PNG")
        return buffer.getvalue()


def _crop_jpeg_data_url(path: Path, region: PhotoRegion | None) -> str:
    with _crop_rgb(path, region) as crop, io.BytesIO() as buffer:
        crop.save(buffer, format="JPEG", quality=90, subsampling=0)
        return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _png_data_url(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _crop_data_url(path: Path, region: PhotoRegion | None) -> str:
    return _png_data_url(_crop_png(path, region))


def _archived_crop_data_url(path: Path, region: PhotoRegion, store) -> str:
    """Reuse a crop of a content-addressed chat attachment."""
    digest = path.stem
    if path.parent != (store.path.parent / "chat_photos").resolve() or not re.fullmatch(r"[0-9a-f]{64}", digest):
        return _crop_data_url(path, region)
    # This version fixes the encoder, size limit and orientation convention.
    key = (digest, json.dumps(region), CROP_CACHE_VERSION)
    try:
        row = store.read_crop(key)
        if row is not None:
            png, checksum = row
            if isinstance(png, bytes) and sha256(png).hexdigest() == checksum:
                return _png_data_url(png)
    except SQLiteError:
        return _crop_data_url(path, region)
    png = _crop_png(path, region)
    try:
        store.save_crop(key, png, sha256(png).hexdigest())
    except SQLiteError:
        # A failed cache write leaves the crop available for this request.
        pass
    return _png_data_url(png)


def _request_deepseek(client, image_url: str, crop_text: str) -> tuple[str, str]:
    response = client.chat.completions.create(
        model=DEEPSEEK_MODEL,
        messages=[
            {"role": "system", "content": JSON_INSTRUCTIONS},
            {"role": "user", "content": [
                {"type": "text", "text": crop_text},
                {"type": "image_url", "image_url": {"url": image_url, "detail": "high"}},
            ]},
        ],
        response_format={"type": "json_object"},
        extra_body={"thinking": {"type": "disabled"}},
        max_tokens=1000,
    )
    choice = response.choices[0] if response.choices else None
    if choice is None or choice.finish_reason != "stop":
        return response.model or DEEPSEEK_MODEL, ""
    return response.model or DEEPSEEK_MODEL, choice.message.content or ""


def _request_openai(client, image_url: str, crop_text: str) -> tuple[str, str]:
    response = client.responses.create(
        model=OPENAI_MODEL,
        store=False,
        instructions=INSTRUCTIONS,
        input=[{"role": "user", "content": [
            {"type": "input_text", "text": crop_text},
            {"type": "input_image", "image_url": image_url, "detail": "high"},
        ]}],
        reasoning={"effort": "low"},
        max_output_tokens=1000,
        text={"format": {
            "type": "json_schema", "name": "leaf_observation", "strict": True, "schema": OUTPUT_SCHEMA,
        }},
    )
    return response.model or OPENAI_MODEL, response.output_text if response.status == "completed" else ""


def analyze_leaf_region(path: Path, region: PhotoRegion, crop: str, *, provider: str | None = None) -> VisionEvidence:
    """Run one request and turn the model response into a separate field observation."""
    try:
        import openai
    except ImportError as exc:
        raise VisionAnalysisError("当前 Python 缺少模型接口组件，请按运行指南安装依赖。") from exc

    provider = provider or configured_provider()
    name = PROVIDER_NAMES[provider]
    key = _read_key(provider)
    if not key:
        raise VisionAnalysisError(f"项目还没有配置 {name} API 密钥。")
    try:
        image_url = _crop_data_url(path, region)
    except ValueError as exc:
        raise VisionAnalysisError(str(exc)) from exc
    crop_text = f"巡田人员选择的作物：{crop}。请观察选区。"
    base_url = "https://api.deepseek.com" if provider == "deepseek" else "https://api.openai.com/v1"
    try:
        with openai.OpenAI(api_key=key, base_url=base_url, timeout=35, max_retries=0) as client:
            request = _request_deepseek if provider == "deepseek" else _request_openai
            model, result = request(client, image_url, crop_text)
    except openai.AuthenticationError as exc:
        raise VisionAnalysisError(f"{name} 未接受当前 API 密钥。请检查密钥配置。") from exc
    except openai.RateLimitError as exc:
        if provider == "openai" and exc.code == "billing_not_active":
            raise VisionAnalysisError("当前 OpenAI 项目所属组织的 API 计费未启用。请在 OpenAI Platform 的 Billing 页面开通后重试。") from exc
        if exc.code in {"credit_balance_exhausted", "insufficient_quota"}:
            raise VisionAnalysisError(f"当前 {name} API 额度不足。请检查账户余额和用量限制。") from exc
        raise VisionAnalysisError(f"{name} 当前限制了请求。请稍后再试。") from exc
    except openai.APIConnectionError as exc:
        raise VisionAnalysisError(f"连接 {name} 失败或超时。可以稍后重试。") from exc
    except openai.APIStatusError as exc:
        if provider == "deepseek" and exc.status_code == 402:
            raise VisionAnalysisError("DeepSeek API 余额不足。请到 DeepSeek 开放平台查看余额。") from exc
        raise VisionAnalysisError(f"{name} 请求失败（HTTP {exc.status_code}）。请检查账户的模型访问权限。") from exc

    if not result or not result.strip():
        raise VisionAnalysisError("这次没有收到完整的视觉分析结果。可以重新框选或重试。")
    try:
        data = json.loads(result)
        status = data["status"]
        if status not in STATUS_LABELS or not all(isinstance(data[field], list) for field in ("symptoms", "candidates")):
            raise ValueError("Invalid visual observation")
        symptoms = tuple(item.strip() for item in data["symptoms"] if item.strip())[:4]
        candidates = tuple(item.strip() for item in data["candidates"] if item.strip())[:2]
        limitation = data["limitation"].strip()
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise VisionAnalysisError("视觉分析的返回格式异常。可以稍后重试。") from exc
    if status in {"no_leaf", "no_visible_symptoms"}:
        symptoms = ()
    if status != "visible_symptoms" or not symptoms or crop == "不确定":
        candidates = ()
    return VisionEvidence(model, crop, status, symptoms, candidates, limitation)


def format_vision_evidence(evidence: VisionEvidence) -> str:
    symptoms = "、".join(evidence.symptoms) or "无可记录症状"
    candidates = "、".join(evidence.candidates) or "暂未给出"
    limitation = evidence.limitation or "结合现场观察复核。"
    return (
        f"{STATUS_LABELS[evidence.status]}  ·  {evidence.crop}  ·  {evidence.model}\n"
        f"可见症状：{symptoms}\n候选病种（待复核）：{candidates}\n{limitation}"
    )
