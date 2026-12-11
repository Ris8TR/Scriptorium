"""Default LLM prompts for every book language.

Layout (project root)::

    prompts/
      en/default_prompts.txt    script generation: system ---SEPARATOR--- user
      en/review_prompts.txt     script review:     system ---SEPARATOR--- user
      en/persona_prompts.txt    personas:          system ---SEPARATOR--- user ---SEPARATOR--- advanced
      it/...                    same files, written for Italian books
      fr/default_prompts.txt    a language may provide only some files:
                                the others are taken from prompts/en/

In the English files ``<<LANGUAGE>>`` stands for the name of the book
language ("French", "German"...), so they also serve languages that have no
prompt of their own.

Prompts saved in config.json are the user's own edits. A saved prompt that is
identical to the default of any language counts as "not edited": the default
of the current book language is used instead, so switching the book language
in Setup also switches the prompts.
"""
import os
import re

import languages

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "prompts")
SEPARATOR = "---SEPARATOR---"
LANGUAGE_TOKEN = "<<LANGUAGE>>"

# file name -> number of prompts it holds
FILES = {
    "default_prompts.txt": 2,
    "review_prompts.txt": 2,
    "persona_prompts.txt": 3,
}

# config.json key -> (file name, position in the file)
CONFIG_KEYS = {
    "system_prompt": ("default_prompts.txt", 0),
    "user_prompt": ("default_prompts.txt", 1),
    "review_system_prompt": ("review_prompts.txt", 0),
    "review_user_prompt": ("review_prompts.txt", 1),
    "persona_system_prompt": ("persona_prompts.txt", 0),
    "persona_user_prompt": ("persona_prompts.txt", 1),
    "persona_advanced_prompt": ("persona_prompts.txt", 2),
}


def _path(code, filename):
    return os.path.join(PROMPTS_DIR, code, filename)


def available_codes():
    """Language codes that have a prompts/<code>/ folder."""
    if not os.path.isdir(PROMPTS_DIR):
        return []
    return sorted(d for d in os.listdir(PROMPTS_DIR) if os.path.isdir(os.path.join(PROMPTS_DIR, d)))


def _read(code, filename, language):
    path = _path(code, filename)
    with open(path, "r", encoding="utf-8") as f:
        raw = f.read()
    parts = [p.strip() for p in raw.split(SEPARATOR)]
    expected = FILES[filename]
    if len(parts) != expected:
        raise RuntimeError(
            f"{os.path.abspath(path)} is malformed: expected {expected - 1} '{SEPARATOR}' delimiter(s).")
    name = languages.language_name(language)
    return tuple(p.replace(LANGUAGE_TOKEN, name) for p in parts)


def load(filename, language=None):
    """Prompts of ``filename`` for a book language, as a tuple.

    Falls back to the English file when the language has no file of its own.
    Raises RuntimeError when no file can be read.
    """
    code = languages.code_for(language)
    for candidate in (code, languages.DEFAULT_CODE):
        if os.path.isfile(_path(candidate, filename)):
            return _read(candidate, filename, language)
    raise RuntimeError(f"Prompt file not found: {os.path.abspath(_path(languages.DEFAULT_CODE, filename))}")


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip())


def _all_defaults(filename, index):
    """Normalized defaults of every language (and every language name) for one prompt."""
    seen = set()
    names = [languages.LANGUAGES[c]["name"] for c in languages.LANGUAGES] + ["Auto", ""]
    for code in available_codes():
        if not os.path.isfile(_path(code, filename)):
            continue
        for name in names if code == languages.DEFAULT_CODE else [code]:
            try:
                seen.add(_norm(_read(code, filename, name)[index]))
            except (RuntimeError, OSError):
                pass
    return seen


def is_default(config_key, text):
    """True when ``text`` is empty or one of the shipped defaults for ``config_key``."""
    if not _norm(text):
        return True
    filename, index = CONFIG_KEYS[config_key]
    return _norm(text) in _all_defaults(filename, index)


def resolve(config, config_key):
    """Prompt to use for ``config_key``: the user's edit, else the default for the book language."""
    language = languages.book_language(config)
    saved = ((config or {}).get("prompts") or {}).get(config_key) or ""
    if saved and not is_default(config_key, saved):
        return saved
    filename, index = CONFIG_KEYS[config_key]
    return load(filename, language)[index]


def defaults(language=None):
    """Every default prompt for a book language, keyed like config.json."""
    out = {}
    for key, (filename, index) in CONFIG_KEYS.items():
        try:
            out[key] = load(filename, language)[index]
        except RuntimeError:
            pass
    return out
