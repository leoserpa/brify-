"""Utilitários compartilhados para extração, validação e aplicação segura de traduções."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path
from typing import Any

IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    ".next",
    ".nuxt",
    ".svelte-kit",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "out",
    "coverage",
    "target",
    "vendor",
    "bower_components",
    ".pytest_cache",
    ".mypy_cache",
    ".turbo",
    ".cache",
}

I18N_DIR_NAMES = {
    "i18n",
    "locale",
    "locales",
    "lang",
    "langs",
    "language",
    "languages",
    "translation",
    "translations",
    "messages",
    "l10n",
}

# Match common locale filenames like en.json, en-US.json, zh-CN.json, zh_CN.json, ja.json
LOCALE_FILE_RE = re.compile(
    r"^(en|zh|ja|ko|es|fr|de|ru|it|ar|hi|tr|vi|th|nl|pl|sv|uk|id)"
    r"([_-](US|GB|CN|TW|HK|SG|JP|KR|ES|MX|FR|DE|RU|IT|Hans|Hant))?$",
    re.IGNORECASE,
)

# Combined placeholder regex ordered from most specific to least specific
# so {{count}} or ${name} are not partially matched as {count}/{name}.
PLACEHOLDER_RE = re.compile(
    r"\{\{[^{}]+\}\}"              # Mustache / vue-i18n / i18next: {{count}}
    r"|\$\{[^{}]+\}"               # JS template literal: ${name}
    r"|%\([a-zA-Z0-9_]+\)[#0\- +]?\d*(?:\.\d+)?[diouxXeEfFgGcrs]"  # Python %(name)s
    r"|(?<!\d)%(?:\d+\$)?[#0\-+]?\d*(?:\.\d+)?[diouxXeEfFgGcrs]"  # printf %s, %d, %1$s
    r"|(?<!\d)%[1-9]\d*(?!\d|\$)"  # Qt QString::arg positional: %1, %2
    r"|\{\}"                        # Rust / Python empty positional: {}
    r"|\{:[^{}\s]+\}"               # Rust format specifiers: {:?}, {:#?}, {:.2}
    r"|\{[a-zA-Z0-9_.-]+(?:[:,][^{}]+)?\}"                         # ICU / C# / Rust / Python: {name}, {0:N2}
    r"|\$[1-9]\d*"                                                 # Positional $1, $2
)

# HTML / XML tags like <b>, </b>, <br/>, <a href="...">
HTML_TAG_RE = re.compile(r"</?[a-zA-Z][a-zA-Z0-9-]*(?:\s+[^<>]*?)?/?>")

# Exact <code>...</code> spans whose inner code must remain untouched inside stitched HTML
HTML_CODE_SPAN_RE = re.compile(r"<code\b[^>]*>.*?</code>", re.IGNORECASE | re.DOTALL)

# Markdown inline code spans like `npm install`
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")

# Chinese, Japanese (Hiragana/Katakana), Korean (Hangul)
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")

# URLs, emails, paths, hex colors
URL_RE = re.compile(r"^(https?://|mailto:|tel:|ftp://|www\.)", re.IGNORECASE)
HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: Any, indent: int = 2) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent)
        f.write("\n")
    os.replace(tmp_path, path)


def extract_placeholders(text: str) -> Counter[str]:
    return Counter(PLACEHOLDER_RE.findall(text))


def extract_html_tags(text: str) -> Counter[str]:
    return Counter(HTML_TAG_RE.findall(text))


def extract_html_code_spans(text: str) -> Counter[str]:
    return Counter(HTML_CODE_SPAN_RE.findall(text))


def extract_inline_code(text: str) -> Counter[str]:
    return Counter(INLINE_CODE_RE.findall(text))


def has_cjk(text: str) -> bool:
    return bool(CJK_RE.search(text))


def detect_json_indent(raw_text: str) -> int:
    for line in raw_text.splitlines():
        stripped = line.lstrip(" ")
        if stripped and stripped != line:
            spaces = len(line) - len(stripped)
            if spaces in (2, 4):
                return spaces
    return 2


def is_translatable_human_text(text: str) -> bool:
    """Return True only when text clearly looks like human-facing UI text."""
    s = text.strip()
    if not s:
        return False
    if URL_RE.match(s) or HEX_COLOR_RE.match(s):
        return False
    # Pure numbers, punctuation, or symbols
    if re.fullmatch(r"[\d\s.,:/\\\-+*=<>?!@#$%^&()\[\]{}|~`'\"_]+", s):
        return False
    # Contains CJK characters -> definitely human text
    if has_cjk(s):
        return True
    # Looks like a file path or CSS/code identifier without spaces (e.g. "foo_bar", "btn-primary", "src/app.tsx")
    if " " not in s:
        if "/" in s or "\\" in s or "_" in s or s.startswith(".") or s.startswith("@"):
            return False
        if "-" in s and s.islower():
            return False
        # camelCase or PascalCase identifier check (e.g. handleClick, userId)
        if re.search(r"[a-z][A-Z]", s):
            return False
        # Single-letter strings
        if len(s) <= 1:
            return False
    # Must have at least 2 letters
    letters = re.findall(r"[A-Za-zÀ-ÿ]", s)
    if len(letters) < 2:
        return False
    return True


def safe_resolve_under(base_dir: Path, rel_path: str | Path) -> Path:
    """Resolve rel_path under base_dir and block any path traversal outside base_dir."""
    base = base_dir.resolve()
    rel = Path(rel_path)
    if rel.is_absolute():
        raise ValueError(f"Caminho absoluto não permitido fora do projeto: {rel_path}")
    resolved = (base / rel).resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"Path traversal bloqueado: {rel_path!r} escapa de {base}")
    return resolved
