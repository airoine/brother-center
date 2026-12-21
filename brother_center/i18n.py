"""Internationalisation (i18n) basée sur des fichiers JSON séparés par langue.

Chaque fichier de langue se trouve dans ``brother_center/locales/<code>.json``.
Pour ajouter une nouvelle langue, il suffit de copier ``en.json`` en ``<code_iso>.json``
et de traduire les valeurs.
"""

from __future__ import annotations

import json
import locale
import os
from pathlib import Path
from typing import Any

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
FALLBACK_LANG = "en"

_active_lang: str = FALLBACK_LANG
_fallback_strings: dict[str, str] = {}
_active_strings: dict[str, str] = {}
_initialized: bool = False


def _load_json(lang: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{lang}.json"
    if not path.is_file():
        return {}
    try:
        with path.open("r", encoding="utf-8") as fh:
            data: Any = json.load(fh)
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items()}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def available_languages() -> list[tuple[str, str]]:
    """Retourne les langues disponibles sous forme de liste triée ``[(code, nom_natif), ...]``."""
    langs: list[tuple[str, str]] = []
    if not LOCALES_DIR.is_dir():
        return [(FALLBACK_LANG, "English")]
    for path in sorted(LOCALES_DIR.glob("*.json")):
        code = path.stem.lower()
        data = _load_json(code)
        name = data.get("_language_name", code.upper())
        langs.append((code, name))
    return langs or [(FALLBACK_LANG, "English")]


def _supported_codes() -> set[str]:
    return {code for code, _ in available_languages()}


def detect_system_language() -> str:
    """Détecte la langue du système (variables d'environnement POSIX puis locale Python)."""
    supported = _supported_codes()
    candidates: list[str] = []

    # LANGUAGE peut contenir une liste séparée par ':' (ex: "fr_FR:fr:en")
    language_env = os.environ.get("LANGUAGE", "")
    if language_env:
        candidates.extend(part.strip() for part in language_env.split(":") if part.strip())

    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(var, "").strip()
        if val:
            candidates.append(val)

    try:
        loc, _ = locale.getlocale()
        if loc:
            candidates.append(loc)
    except ValueError:
        pass

    for raw in candidates:
        low = raw.lower().split(".")[0].split("@")[0]
        if low in ("c", "posix", ""):
            continue
        short = low.split("_")[0].split("-")[0]
        if low in supported:
            return low
        if short in supported:
            return short

    return FALLBACK_LANG


def init_language(preferred: str = "auto") -> str:
    """Initialise la langue active ('auto' = langue système, ou code ISO comme 'fr', 'en', 'es', 'de')."""
    global _active_lang, _fallback_strings, _active_strings, _initialized

    _fallback_strings = _load_json(FALLBACK_LANG)
    supported = _supported_codes()

    pref = (preferred or "auto").strip().lower()
    if pref == "auto" or pref not in supported:
        lang = detect_system_language()
    else:
        lang = pref

    _active_lang = lang
    _active_strings = _fallback_strings if lang == FALLBACK_LANG else _load_json(lang)
    _initialized = True
    return _active_lang


def get_language() -> str:
    if not _initialized:
        init_language("auto")
    return _active_lang


def tr(key: str, **kwargs: Any) -> str:
    """Traduit une clé dans la langue active (avec repli automatique sur l'anglais)."""
    if not _initialized:
        init_language("auto")
    text = _active_strings.get(key) or _fallback_strings.get(key) or key
    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, ValueError):
            return text
    return text
