"""OCR language selection: catalog, persistence, model download."""

from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deps import import_or_install
from paths import OCR_LANGS_FILE, OCR_MODELS_DIR, ensure_state_dir

MODELSCOPE_REC_BASE = (
    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v2.1.0/onnx/PP-OCRv4/rec"
)

DEFAULT_LANGUAGE_CODES = ["ru", "en"]

AGENT_HINT = (
    "Before analyze on non-English UI run: sniper langs set <codes> "
    "(e.g. langs set ru en). Never run sniper commands in parallel."
)


@dataclass(frozen=True)
class RecModelSpec:
    model_id: str
    filename: str
    url: str
    sha256: str | None = None
    bundled: bool = False


@dataclass(frozen=True)
class LanguageEntry:
    code: str
    name: str
    model_id: str
    aliases: tuple[str, ...]


REC_MODELS: dict[str, RecModelSpec] = {
    "ch": RecModelSpec(
        model_id="ch",
        filename="ch_PP-OCRv3_rec_infer.onnx",
        url="",
        bundled=True,
    ),
    "cyrillic": RecModelSpec(
        model_id="cyrillic",
        filename="cyrillic_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/cyrillic_PP-OCRv3_rec_infer.onnx",
        sha256="1efb65bdc460af1c0e8733d005b20952b17ca5aac10ddb56c968333791c5eaa3",
    ),
    "en": RecModelSpec(
        model_id="en",
        filename="en_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/en_PP-OCRv3_rec_infer.onnx",
    ),
    "latin": RecModelSpec(
        model_id="latin",
        filename="latin_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/latin_PP-OCRv3_rec_infer.onnx",
    ),
    "japan": RecModelSpec(
        model_id="japan",
        filename="japan_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/japan_PP-OCRv3_rec_infer.onnx",
    ),
    "korean": RecModelSpec(
        model_id="korean",
        filename="korean_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/korean_PP-OCRv3_rec_infer.onnx",
    ),
    "arabic": RecModelSpec(
        model_id="arabic",
        filename="arabic_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/arabic_PP-OCRv3_rec_infer.onnx",
    ),
    "devanagari": RecModelSpec(
        model_id="devanagari",
        filename="devanagari_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/devanagari_PP-OCRv3_rec_infer.onnx",
    ),
    "chinese_cht": RecModelSpec(
        model_id="chinese_cht",
        filename="chinese_cht_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/chinese_cht_PP-OCRv3_rec_infer.onnx",
    ),
    "ta": RecModelSpec(
        model_id="ta",
        filename="ta_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/ta_PP-OCRv3_rec_infer.onnx",
    ),
    "te": RecModelSpec(
        model_id="te",
        filename="te_PP-OCRv3_rec_infer.onnx",
        url=f"{MODELSCOPE_REC_BASE}/te_PP-OCRv3_rec_infer.onnx",
    ),
}

LANGUAGE_CATALOG: tuple[LanguageEntry, ...] = (
    LanguageEntry("ru", "Russian", "cyrillic", ("ru", "cyrillic")),
    LanguageEntry("uk", "Ukrainian", "cyrillic", ("uk",)),
    LanguageEntry("be", "Belarusian", "cyrillic", ("be",)),
    LanguageEntry("en", "English", "en", ("en",)),
    LanguageEntry("de", "German", "latin", ("de",)),
    LanguageEntry("fr", "French", "latin", ("fr",)),
    LanguageEntry("es", "Spanish", "latin", ("es",)),
    LanguageEntry("it", "Italian", "latin", ("it",)),
    LanguageEntry("pt", "Portuguese", "latin", ("pt",)),
    LanguageEntry("pl", "Polish", "latin", ("pl",)),
    LanguageEntry("latin", "Latin script (EU)", "latin", ("latin",)),
    LanguageEntry("zh", "Chinese", "ch", ("zh", "cn", "ch")),
    LanguageEntry("ja", "Japanese", "japan", ("ja", "japan")),
    LanguageEntry("ko", "Korean", "korean", ("ko", "korean")),
    LanguageEntry("ar", "Arabic", "arabic", ("ar", "arabic")),
    LanguageEntry("hi", "Hindi", "devanagari", ("hi", "devanagari")),
    LanguageEntry("ta", "Tamil", "ta", ("ta",)),
    LanguageEntry("te", "Telugu", "te", ("te",)),
    LanguageEntry("zh_tw", "Traditional Chinese", "chinese_cht", ("zh_tw", "cht")),
)

_ALIAS_TO_CODE: dict[str, str] = {}
for entry in LANGUAGE_CATALOG:
    for alias in entry.aliases:
        _ALIAS_TO_CODE[alias.lower()] = entry.code
    _ALIAS_TO_CODE[entry.code.lower()] = entry.code


def _bundled_model_path(filename: str) -> Path:
    import_or_install("rapidocr_onnxruntime")
    import rapidocr_onnxruntime

    root = Path(rapidocr_onnxruntime.__file__).resolve().parent
    return root / "models" / filename


def model_path(model_id: str) -> Path:
    spec = REC_MODELS[model_id]
    if spec.bundled:
        return _bundled_model_path(spec.filename)
    return OCR_MODELS_DIR / spec.filename


def model_installed(model_id: str) -> bool:
    return model_path(model_id).is_file()


def normalize_language_code(raw: str) -> str:
    key = raw.strip().lower()
    if not key:
        raise ValueError("Language code cannot be empty.")
    if key not in _ALIAS_TO_CODE:
        known = ", ".join(sorted({entry.code for entry in LANGUAGE_CATALOG}))
        raise ValueError(f"Unknown language code {raw!r}. Known codes: {known}")
    return _ALIAS_TO_CODE[key]


def _optimize_model_ids(model_ids: list[str]) -> list[str]:
    # Cyrillic rec model already includes Latin letters; skip redundant English model.
    if "cyrillic" in model_ids and "en" in model_ids:
        return [model_id for model_id in model_ids if model_id != "en"]
    return model_ids


def resolve_model_ids(language_codes: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in language_codes:
        code = normalize_language_code(raw)
        for entry in LANGUAGE_CATALOG:
            if entry.code == code:
                model_id = entry.model_id
                break
        else:
            raise ValueError(f"No model mapping for language code {code!r}")
        if model_id not in seen:
            seen.add(model_id)
            ordered.append(model_id)
    return _optimize_model_ids(ordered)


def models_fingerprint(model_ids: list[str] | None = None) -> str:
    ids = model_ids if model_ids is not None else load_config()["models"]
    digest = hashlib.blake2b("|".join(sorted(ids)).encode("utf-8"), digest_size=8)
    return digest.hexdigest()


def default_config() -> dict[str, Any]:
    models = resolve_model_ids(DEFAULT_LANGUAGE_CODES)
    return {
        "languages": list(DEFAULT_LANGUAGE_CODES),
        "models": models,
        "fingerprint": models_fingerprint(models),
    }


def load_config() -> dict[str, Any]:
    if not OCR_LANGS_FILE.is_file():
        return default_config()
    try:
        data = json.loads(OCR_LANGS_FILE.read_text(encoding="utf-8"))
        languages = [normalize_language_code(str(code)) for code in data.get("languages", [])]
        if not languages:
            return default_config()
        models = resolve_model_ids(languages)
    except (json.JSONDecodeError, OSError, ValueError):
        return default_config()
    return {
        "languages": languages,
        "models": models,
        "fingerprint": models_fingerprint(models),
    }


def save_config(language_codes: list[str]) -> dict[str, Any]:
    normalized = [normalize_language_code(code) for code in language_codes]
    if not normalized:
        raise ValueError("At least one language code is required.")
    models = resolve_model_ids(normalized)
    payload = {
        "languages": normalized,
        "models": models,
        "fingerprint": models_fingerprint(models),
    }
    ensure_state_dir()
    tmp = OCR_LANGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OCR_LANGS_FILE)
    return payload


def resolve_model_paths(model_ids: list[str] | None = None) -> list[Path]:
    ids = model_ids if model_ids is not None else load_config()["models"]
    return [model_path(model_id) for model_id in ids]


def _download_file(url: str, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.with_suffix(destination.suffix + ".tmp")
    request = urllib.request.Request(url, headers={"User-Agent": "sniper-ocr/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    tmp.write_bytes(data)
    if destination.is_file():
        destination.unlink(missing_ok=True)
    tmp.replace(destination)


def ensure_model_downloaded(model_id: str) -> Path:
    spec = REC_MODELS[model_id]
    path = model_path(model_id)
    if path.is_file():
        if spec.sha256:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != spec.sha256:
                path.unlink(missing_ok=True)
            else:
                return path
        else:
            return path
    if spec.bundled:
        if not path.is_file():
            raise FileNotFoundError(f"Bundled OCR model missing: {path}")
        return path
    if not spec.url:
        raise FileNotFoundError(f"No download URL for OCR model {model_id!r}")
    _download_file(spec.url, path)
    if spec.sha256:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != spec.sha256:
            path.unlink(missing_ok=True)
            raise RuntimeError(f"Downloaded model {model_id} failed SHA256 check.")
    return path


def ensure_models_downloaded(model_ids: list[str] | None = None) -> list[str]:
    ids = model_ids if model_ids is not None else load_config()["models"]
    downloaded: list[str] = []
    for model_id in ids:
        ensure_model_downloaded(model_id)
        downloaded.append(model_id)
    return downloaded


def set_languages(codes: list[str]) -> dict[str, Any]:
    config = save_config(codes)
    ensure_models_downloaded(config["models"])
    _invalidate_runtime_after_lang_change()
    return config


def add_languages(codes: list[str]) -> dict[str, Any]:
    current = load_config()["languages"]
    merged: list[str] = []
    seen: set[str] = set()
    for code in current + [normalize_language_code(raw) for raw in codes]:
        if code not in seen:
            seen.add(code)
            merged.append(code)
    config = save_config(merged)
    ensure_models_downloaded(config["models"])
    _invalidate_runtime_after_lang_change()
    return config


def reset_languages() -> dict[str, Any]:
    if OCR_LANGS_FILE.is_file():
        OCR_LANGS_FILE.unlink(missing_ok=True)
    config = default_config()
    ensure_models_downloaded(config["models"])
    _invalidate_runtime_after_lang_change()
    return config


def _invalidate_runtime_after_lang_change() -> None:
    from ocr_cache import invalidate_cache
    from ocr_daemon import kill_daemon

    invalidate_cache()
    kill_daemon()


def list_catalog() -> dict[str, Any]:
    config = load_config()
    installed_ids = {model_id for model_id in REC_MODELS if model_installed(model_id)}
    available = []
    for entry in LANGUAGE_CATALOG:
        available.append(
            {
                "code": entry.code,
                "name": entry.name,
                "model": entry.model_id,
                "aliases": list(entry.aliases),
                "installed": entry.model_id in installed_ids,
            }
        )
    return {
        "current": config["languages"],
        "models": config["models"],
        "fingerprint": config["fingerprint"],
        "installed": sorted(installed_ids),
        "available": available,
        "hint": AGENT_HINT,
    }
