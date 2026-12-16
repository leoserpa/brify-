#!/usr/bin/env python3
"""
Agente Extrator (Somente Leitura) — src/scanner.py

Escaneia um projeto-alvo SEM modificar nenhum arquivo e gera work/translation_queue.json
contendo exclusivamente textos de interface:
  - Nível 1 (i18n — zero toque em lógica): JSON, YAML, PO, Android strings.xml, .properties, locales/*.ts|js
  - Nível 2 (UI hardcoded — cirúrgico): HTML, JSX, TSX, Vue (<template>), Svelte, Python (Gradio/Streamlit via AST)
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import (  # noqa: E402
    I18N_DIR_NAMES,
    IGNORED_DIRS,
    LOCALE_FILE_RE,
    detect_json_indent,
    extract_html_code_spans,
    extract_html_tags,
    extract_placeholders,
    has_cjk,
    is_translatable_human_text,
    save_json,
    sha256_file,
)
from src.extractors import (  # noqa: E402
    extract_css_content_entries,
    extract_go_literal_entries,
    extract_js_ts_code_entries,
    extract_jsx_expression_entries,
    extract_markdown_entries,
    extract_qt_ui_entries,
    extract_resx_entries,
    extract_rust_entries,
    extract_shell_entries,
)

# Strict allowlist of HTML/JSX attributes that carry visible/accessible UI text
SAFE_UI_ATTRIBUTES = {"placeholder", "title", "alt", "aria-label", "label"}

# Tags whose entire body is skipped (including attributes inside them)
RAW_SKIP_TAGS = {"script", "style", "code", "pre", "svg", "noscript"}
# Tags whose inner text is skipped, though safe attributes (e.g. textarea placeholder) are allowed
SKIP_INNER_TEXT_TAGS = RAW_SKIP_TAGS | {"textarea"}

KNOWN_HTML_TAGS = {
    "a", "abbr", "address", "area", "article", "aside", "audio", "b", "bdi",
    "bdo", "blockquote", "button", "caption", "cite", "dd", "del", "details",
    "dfn", "dialog", "div", "dl", "dt", "em", "fieldset", "figcaption", "figure",
    "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "i",
    "iframe", "img", "input", "ins", "kbd", "label", "legend", "li", "main",
    "mark", "menu", "menuitem", "meter", "nav", "ol", "optgroup", "option",
    "output", "p", "progress", "q", "s", "samp", "section", "select", "small",
    "span", "strong", "sub", "summary", "sup", "table", "tbody", "td",
    "textarea", "tfoot", "th", "thead", "time", "title", "tr", "u", "ul",
    "var", "video",
}

JS_CODE_LEAK_RE = re.compile(
    r"(=>|===|!==|&&|\|\||;\s*$|\b(?:const|let|var|return|function|import|export|class|interface|type|typeof|instanceof|new|throw|catch|async|await)\b|/\*|\*/|//)"
)

PORTUGUESE_LOCALE_RE = re.compile(r"^pt([_-](BR|PT))?$", re.IGNORECASE)

ANDROID_STRING_RE = re.compile(
    r'(<string\b[^>]*\bname\s*=\s*"([^"]+)"[^>]*>)(.*?)(</string>)',
    re.DOTALL,
)

VUE_TEMPLATE_RE = re.compile(
    r"<template\b[^>]*>(.*)</template>",
    re.IGNORECASE | re.DOTALL,
)

PO_MSG_RE = re.compile(
    r'(?:^|\n)(msgid\s+"(?:\\.|[^"\\])*"(?:\s*\n\s*"(?:\\.|[^"\\])*")*)\s*\n'
    r'(msgstr\s+)("(?:\\.|[^"\\])*"(?:\s*\n\s*"(?:\\.|[^"\\])*")*)',
    re.MULTILINE,
)

# JS/TS locale property string: `key: 'text'` or `"key.name": "text"`
JS_LOCALE_PROP_RE = re.compile(
    r"""(?m)^([ \t]*(?:["'][^"'\n]+["']|[A-Za-z_$][A-Za-z0-9_$-]*)[ \t]*:[ \t]*)(["'])((?:\\.|(?!\2)[^\\\n])+)\2([ \t]*(?:,|$|//))"""
)

# YAML single-line scalar: `  key: "text"`, `  key: 'text'`, or `  key: plain text`
YAML_KV_RE = re.compile(
    r"""(?m)^([ \t]*[A-Za-z0-9_.-]+[ \t]*:[ \t]+)(.+?)[ \t]*$"""
)

# Java .properties line: `key = value` or `key=value`
PROPERTIES_KV_RE = re.compile(
    r"""(?m)^([ \t]*[^#!\s=:][^=:\n]*?[ \t]*[=:][ \t]*)(.+?)[ \t]*$"""
)

# Containers eligible for whole-sentence inline HTML tag context stitching
STITCH_CONTAINER_TAGS = {
    "p", "li", "td", "th", "dd", "dt", "figcaption", "blockquote", "summary",
}
INLINE_STITCH_TAGS = {
    "b", "strong", "i", "em", "u", "s", "small", "sub", "sup", "mark",
    "code", "kbd", "samp", "span", "a", "abbr", "cite", "q", "time", "br",
}

# Python Web / AI / Desktop UI & CLI AST allowlists
PY_UI_FRAMEWORKS = {
    "gradio", "streamlit", "tkinter", "customtkinter",
    "PyQt5", "PyQt6", "PySide2", "PySide6", "wx", "flet", "nicegui",
}
PY_CLI_FRAMEWORKS = {"argparse", "click", "typer", "rich"}

PY_UI_FIRST_ARG_FUNCS = {
    # Streamlit
    "title", "header", "subheader", "caption", "button", "checkbox", "radio",
    "selectbox", "multiselect", "text_input", "text_area", "number_input",
    "markdown", "info", "success", "warning", "error", "toast", "spinner",
    "expander", "toggle", "slider", "file_uploader", "download_button",
    # Gradio
    "Button", "Markdown", "Tab", "TabItem", "Accordion",
    # PyQt / PySide / wx / Desktop
    "QLabel", "QPushButton", "QCheckBox", "QRadioButton", "QGroupBox", "QAction",
    "setWindowTitle", "setPlaceholderText", "setToolTip", "setStatusTip",
    # CustomTkinter
    "CTkLabel", "CTkButton", "CTkCheckBox",
}
PY_TK_TEXT_KWARG_WIDGETS = {
    "Label", "Button", "Checkbutton", "Radiobutton", "LabelFrame",
    "CTkLabel", "CTkButton", "CTkCheckBox", "CTkRadioButton", "CTkEntry",
}
PY_TK_DIALOG_FUNCS = {
    "showinfo", "showwarning", "showerror", "askyesno", "askokcancel", "askretrycancel",
}
PY_QT_DIALOG_FUNCS = {"information", "warning", "critical", "question", "about"}
PY_UI_KEYWORD_ARGS = {
    "label", "placeholder", "placeholder_text", "info", "title", "description", "help",
}
PY_CLI_HELP_FUNCS = {
    "ArgumentParser", "add_parser", "add_argument",
    "option", "argument", "command", "Option", "Argument", "Typer",
}



def _read_utf8_safe(path: Path, rel_path: str) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(f"[EXTRATOR][AVISO] Arquivo ignorado (encoding não UTF-8): {rel_path}", file=sys.stderr)
        return None


def _walk_project_files(project_root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(project_root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(project_root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        files.append(path)
    return files


def _is_in_i18n_dir(path: Path, project_root: Path) -> bool:
    rel_dirs = {p.lower() for p in path.relative_to(project_root).parent.parts}
    return bool(rel_dirs & I18N_DIR_NAMES)


def _is_portuguese_file(path: Path) -> bool:
    stem = path.stem
    if PORTUGUESE_LOCALE_RE.match(stem):
        return True
    # e.g. messages_pt_BR.properties, Strings.pt-BR.resx, or locales/pt-BR/common.json
    if re.search(r"[._-]pt([_-](BR|PT))?$", stem, re.IGNORECASE):
        return True
    if any(PORTUGUESE_LOCALE_RE.match(p) for p in path.parent.parts):
        return True
    return False


def _is_i18n_json(path: Path, project_root: Path) -> bool:
    if path.suffix.lower() != ".json" or _is_portuguese_file(path):
        return False
    if path.name.lower() in {
        "package.json", "package-lock.json", "tsconfig.json", "jsconfig.json",
        "composer.json", "manifest.json", "settings.json", "launch.json",
        "extensions.json", ".eslintrc.json", ".prettierrc.json",
    }:
        return False
    return _is_in_i18n_dir(path, project_root) or bool(LOCALE_FILE_RE.match(path.stem))


def _is_i18n_yaml(path: Path, project_root: Path) -> bool:
    if path.suffix.lower() not in {".yml", ".yaml"} or _is_portuguese_file(path):
        return False
    return _is_in_i18n_dir(path, project_root) or bool(LOCALE_FILE_RE.match(path.stem))


def _is_i18n_js_ts(path: Path, project_root: Path) -> bool:
    """Only treat .ts/.js as i18n when inside an i18n folder AND clearly named as a locale."""
    if path.suffix.lower() not in {".ts", ".js"} or _is_portuguese_file(path):
        return False
    if not _is_in_i18n_dir(path, project_root):
        return False
    return bool(LOCALE_FILE_RE.match(path.stem)) or bool(LOCALE_FILE_RE.match(path.parent.name))


def _is_i18n_properties(path: Path, project_root: Path) -> bool:
    if path.suffix.lower() != ".properties" or _is_portuguese_file(path):
        return False
    return _is_in_i18n_dir(path, project_root) or "message" in path.stem.lower() or bool(
        re.search(r"[_-](en|zh|ja|ko|es|fr|de)([_-][A-Z]{2})?$", path.stem, re.IGNORECASE)
    )


def _choose_preferred_locale_files(
    i18n_files: list[Path],
    project_root: Path,
    source_lang: str | None,
) -> list[Path]:
    if not i18n_files:
        return []
    if source_lang and source_lang.lower() == "all":
        return i18n_files

    grouped: dict[tuple[Path, str], list[Path]] = {}
    for f in i18n_files:
        grouped.setdefault((f.parent, f.suffix.lower()), []).append(f)

    selected: list[Path] = []
    priority = ["en", "en-us", "en-gb", "zh-cn", "zh", "zh-hans", "zh-tw", "ja", "es"]

    for (parent, _), group in sorted(grouped.items()):
        locale_named = [f for f in group if LOCALE_FILE_RE.match(f.stem)]
        if not locale_named:
            if source_lang:
                rel_lower = [p.lower() for p in parent.relative_to(project_root).parts]
                if source_lang.lower() in rel_lower:
                    selected.extend(group)
                continue
            selected.extend(group)
            continue

        if source_lang:
            wanted = source_lang.lower().replace("_", "-")
            matches = [
                f for f in locale_named
                if f.stem.lower().replace("_", "-") == wanted
                or f.stem.lower().split("-")[0].split("_")[0] == wanted
            ]
            selected.extend(matches)
            continue

        chosen: Path | None = None
        for pref in priority:
            for f in locale_named:
                if f.stem.lower().replace("_", "-") == pref:
                    chosen = f
                    break
            if chosen:
                break
        selected.append(chosen or locale_named[0])

    if not source_lang and len(selected) > 1:
        locale_dirs: dict[Path, dict[str, list[Path]]] = {}
        non_nested: list[Path] = []
        for f in selected:
            parent_name = f.parent.name
            if LOCALE_FILE_RE.match(parent_name):
                locale_dirs.setdefault(f.parent.parent, {}).setdefault(
                    parent_name.lower().replace("_", "-"), []
                ).append(f)
            else:
                non_nested.append(f)

        if locale_dirs:
            filtered = list(non_nested)
            for _, lang_map in sorted(locale_dirs.items()):
                picked_lang = None
                for pref in priority:
                    if pref in lang_map:
                        picked_lang = pref
                        break
                picked_lang = picked_lang or sorted(lang_map.keys())[0]
                filtered.extend(lang_map[picked_lang])
            selected = sorted(filtered)

    return selected


def _extract_json_entries(
    data: Any,
    rel_file: str,
    path_keys: list[str | int],
    entries: list[dict[str, Any]],
) -> None:
    if isinstance(data, dict):
        for k, v in data.items():
            _extract_json_entries(v, rel_file, path_keys + [k], entries)
    elif isinstance(data, list):
        for idx, item in enumerate(data):
            _extract_json_entries(item, rel_file, path_keys + [idx], entries)
    elif isinstance(data, str):
        if is_translatable_human_text(data):
            key_display = " > ".join(str(p) for p in path_keys)
            entries.append(
                {
                    "file": rel_file,
                    "mode": "i18n",
                    "format": "json",
                    "key_path": path_keys,
                    "context": f"i18n JSON key: {key_display}",
                    "source_text": data,
                    "translated_text": "",
                    "skip": False,
                    "placeholders": dict(extract_placeholders(data)),
                    "html_tags": dict(extract_html_tags(data)),
                }
            )


def _extract_js_ts_locale_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    for m in JS_LOCALE_PROP_RE.finditer(content):
        prefix = m.group(1)
        quote = m.group(2)
        raw_val = m.group(3)
        val_start, val_end = m.span(3)

        # Skip lines that are comments or imports/exports
        stripped_prefix = prefix.lstrip()
        if stripped_prefix.startswith(("//", "/*", "*", "import ", "export ")):
            continue
        if not is_translatable_human_text(raw_val):
            continue

        key_name = stripped_prefix.rstrip(": \t")
        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "js_locale",
                "quote": quote,
                "start": val_start,
                "end": val_end,
                "context": f"i18n JS/TS key: {key_name}",
                "source_text": raw_val,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(raw_val)),
                "html_tags": dict(extract_html_tags(raw_val)),
            }
        )


def _extract_yaml_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    for m in YAML_KV_RE.finditer(content):
        prefix = m.group(1)
        raw_rhs = m.group(2)
        rhs_start, rhs_end = m.span(2)

        stripped_prefix = prefix.lstrip()
        if stripped_prefix.startswith("#"):
            continue
        # Skip YAML block scalars, anchors, sequences, dicts, booleans, nulls
        if raw_rhs in {"|", ">", "|-", ">-", "|+", ">+", "true", "false", "null", "~", "{}", "[]"}:
            continue
        if raw_rhs.startswith(("&", "*", "[", "{", "#")):
            continue

        quote = ""
        if len(raw_rhs) >= 2 and raw_rhs[0] == raw_rhs[-1] and raw_rhs[0] in ('"', "'"):
            quote = raw_rhs[0]
            val_start = rhs_start + 1
            val_end = rhs_end - 1
            val = raw_rhs[1:-1]
        else:
            # Strip trailing inline YAML comment if unquoted
            if " #" in raw_rhs:
                comment_idx = raw_rhs.index(" #")
                raw_rhs = raw_rhs[:comment_idx].rstrip()
                rhs_end = rhs_start + len(raw_rhs)
            val_start = rhs_start
            val_end = rhs_end
            val = raw_rhs

        if not is_translatable_human_text(val):
            continue

        key_name = stripped_prefix.rstrip(": \t")
        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "yaml",
                "quote": quote,
                "start": val_start,
                "end": val_end,
                "context": f"i18n YAML key: {key_name}",
                "source_text": val,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(val)),
                "html_tags": dict(extract_html_tags(val)),
            }
        )


def _extract_properties_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    for m in PROPERTIES_KV_RE.finditer(content):
        prefix = m.group(1)
        val = m.group(2)
        val_start, val_end = m.span(2)

        if prefix.lstrip().startswith(("#", "!")):
            continue
        if not is_translatable_human_text(val):
            continue

        key_name = prefix.strip().rstrip("=: \t")
        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "properties",
                "start": val_start,
                "end": val_end,
                "context": f".properties key: {key_name}",
                "source_text": val,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(val)),
                "html_tags": dict(extract_html_tags(val)),
            }
        )


def _extract_android_xml_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    for m in ANDROID_STRING_RE.finditer(content):
        name = m.group(2)
        value = m.group(3)
        start, end = m.span(3)
        if not is_translatable_human_text(value):
            continue
        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "android_xml",
                "xml_name": name,
                "start": start,
                "end": end,
                "context": f"Android strings.xml name='{name}'",
                "source_text": value,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(value)),
                "html_tags": dict(extract_html_tags(value)),
            }
        )


def _unescape_po_block(block: str) -> str:
    parts = re.findall(r'"((?:\\.|[^"\\])*)"', block)
    joined = "".join(parts)
    return (
        joined.replace(r"\n", "\n")
        .replace(r"\t", "\t")
        .replace(r"\"", '"')
        .replace(r"\\", "\\")
    )


def _extract_po_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    for m in PO_MSG_RE.finditer(content):
        msgid_raw = m.group(1)
        msgstr_raw = m.group(3)
        start, end = m.span(3)

        msgid_text = _unescape_po_block(msgid_raw)
        msgstr_text = _unescape_po_block(msgstr_raw)

        if not msgid_text.strip():
            continue

        source = msgstr_text if msgstr_text.strip() else msgid_text
        if not is_translatable_human_text(source):
            continue

        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "po",
                "msgid": msgid_text,
                "start": start,
                "end": end,
                "context": f"Gettext PO msgid='{msgid_text[:60]}'",
                "source_text": source,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(source)),
                "html_tags": dict(extract_html_tags(source)),
            }
        )


def _line_col_to_char_offset(content: str, line_offsets: list[int], lineno: int, col_byte: int) -> int:
    """Convert Python AST 1-based lineno and UTF-8 byte col_offset to character index."""
    line_start = line_offsets[lineno - 1]
    next_start = line_offsets[lineno] if lineno < len(line_offsets) else len(content)
    line_str = content[line_start:next_start]
    prefix_chars = len(line_str.encode("utf-8")[:col_byte].decode("utf-8"))
    return line_start + prefix_chars


def _extract_python_ui_ast_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
    include_cli: bool = False,
) -> None:
    """
    AST-based zero-regex extractor for Python UI (Gradio, Streamlit, Tkinter, PyQt/PySide)
    and optional CLI frameworks (argparse, click, typer, rich).
    Extracts ONLY plain string constants in verified UI/CLI positions.
    """
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return

    uses_ui_framework = False
    uses_cli_framework = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in PY_UI_FRAMEWORKS:
                    uses_ui_framework = True
                if top in PY_CLI_FRAMEWORKS:
                    uses_cli_framework = True
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in PY_UI_FRAMEWORKS:
                uses_ui_framework = True
            if top in PY_CLI_FRAMEWORKS:
                uses_cli_framework = True

    run_cli = include_cli and uses_cli_framework
    if not uses_ui_framework and not run_cli:
        return

    line_offsets: list[int] = [0]
    for line in content.splitlines(keepends=True):
        line_offsets.append(line_offsets[-1] + len(line))

    seen_spans: set[tuple[int, int]] = set()

    def _add_const_str(node: ast.AST, ctx: str, entry_mode: str = "ui_text") -> None:
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            return
        if node.end_lineno is None or node.end_col_offset is None:
            return
        start = _line_col_to_char_offset(content, line_offsets, node.lineno, node.col_offset)
        end = _line_col_to_char_offset(content, line_offsets, node.end_lineno, node.end_col_offset)
        if (start, end) in seen_spans:
            return
        raw_token = content[start:end]
        if not raw_token or raw_token[0] not in ('"', "'"):
            return
        if raw_token.startswith(('"""', "'''")):
            return
        if not is_translatable_human_text(node.value):
            return

        seen_spans.add((start, end))
        entries.append(
            {
                "file": rel_file,
                "mode": entry_mode,
                "format": "python_ast_str",
                "quote": raw_token[0],
                "start": start,
                "end": end,
                "raw_token": raw_token,
                "context": ctx,
                "source_text": node.value,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(node.value)),
                "html_tags": dict(extract_html_tags(node.value)),
            }
        )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func_name = ""
        owner_name = ""
        if isinstance(node.func, ast.Attribute):
            func_name = node.func.attr
            if isinstance(node.func.value, ast.Name):
                owner_name = node.func.value.id
        elif isinstance(node.func, ast.Name):
            func_name = node.func.id

        if uses_ui_framework:
            if func_name in PY_UI_FIRST_ARG_FUNCS and node.args:
                _add_const_str(node.args[0], f"Python UI {func_name}(...)")
            elif func_name in PY_TK_DIALOG_FUNCS:
                for idx in (0, 1):
                    if idx < len(node.args):
                        _add_const_str(node.args[idx], f"Python Dialog {func_name}(arg{idx})")
            elif owner_name == "QMessageBox" and func_name in PY_QT_DIALOG_FUNCS:
                for idx in (1, 2):
                    if idx < len(node.args):
                        _add_const_str(node.args[idx], f"Python QMessageBox.{func_name}(arg{idx})")

            for kw in node.keywords:
                if kw.arg in PY_UI_KEYWORD_ARGS:
                    _add_const_str(kw.value, f"Python UI {func_name}({kw.arg}=...)")
                elif kw.arg == "text" and func_name in PY_TK_TEXT_KWARG_WIDGETS:
                    _add_const_str(kw.value, f"Python UI {func_name}(text=...)")

        if run_cli:
            if func_name in PY_CLI_HELP_FUNCS:
                for kw in node.keywords:
                    if kw.arg in {"help", "description", "epilog", "prompt"}:
                        _add_const_str(kw.value, f"Python CLI {func_name}({kw.arg}=...)", entry_mode="py_cli")
            elif func_name in {"echo", "secho"} and node.args:
                _add_const_str(node.args[0], f"Python CLI {func_name}(...)", entry_mode="py_cli")
            elif func_name == "print" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    if has_cjk(arg0.value) or (owner_name == "console" and " " in arg0.value.strip()):
                        _add_const_str(arg0, f"Python CLI {func_name}(...)", entry_mode="py_cli")


def _is_valid_ui_tag_name(tag_name: str, is_jsx: bool) -> bool:
    if not tag_name:
        return False
    lower = tag_name.lower()
    if lower in KNOWN_HTML_TAGS:
        return True
    if "-" in tag_name and tag_name[0].islower():
        return True
    if is_jsx and tag_name[0].isupper() and re.fullmatch(r"[A-Z][A-Za-z0-9._]*", tag_name):
        return True
    return False


def _looks_like_clean_ui_text(text: str, is_jsx: bool) -> bool:
    stripped = text.strip()
    if not is_translatable_human_text(stripped):
        return False
    if JS_CODE_LEAK_RE.search(stripped):
        return False
    if is_jsx and ("{" in stripped or "}" in stripped):
        return False
    if stripped.startswith((")", "]", "[", ".", ",", ":", ";", "?", "!")):
        return False
    if stripped.startswith("(") and not (has_cjk(stripped) or ")" in stripped):
        return False
    return True


def _find_balanced_jsx_brace(content: str, open_brace_idx: int, limit: int) -> int:
    """Return index of matching '}' for '{' at open_brace_idx, or -1 if unbalanced."""
    j = open_brace_idx + 1
    depth = 1
    quote_ch: str | None = None
    while j < limit and depth > 0:
        c = content[j]
        if quote_ch:
            if c == "\\" and j + 1 < limit:
                j += 2
                continue
            if c == quote_ch:
                quote_ch = None
            j += 1
            continue
        if content.startswith("//", j):
            nl = content.find("\n", j + 2, limit)
            j = limit if nl == -1 else nl + 1
            continue
        if content.startswith("/*", j):
            ec = content.find("*/", j + 2, limit)
            j = limit if ec == -1 else ec + 2
            continue
        if c in ('"', "'", "`"):
            quote_ch = c
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _try_stitch_inline_container(
    content: str,
    body_start: int,
    range_end: int,
    tag_name: str,
    is_jsx: bool,
) -> tuple[int, int, int] | None:
    """
    If <tag_name>...</tag_name> contains inline HTML tags (e.g. <code>, <b>, <span>, <a>),
    no nested block tags, no JSX {...} expressions, and no translatable safe attributes,
    return (inner_start, inner_end, after_close_tag_pos) so the entire sentence is
    translated as a single coherent grammatical unit.
    """
    tag_l = tag_name.lower()
    if tag_l not in STITCH_CONTAINER_TAGS:
        return None

    close_pat = re.compile(rf"</{re.escape(tag_name)}\s*>", re.IGNORECASE)
    close_m = close_pat.search(content, body_start, range_end)
    if not close_m:
        return None

    raw_inner = content[body_start : close_m.start()]
    if "<!--" in raw_inner:
        return None
    if is_jsx and ("{" in raw_inner or "}" in raw_inner):
        return None

    # Must contain at least one HTML tag inside, and ALL tags inside must be inline stitchable tags
    tag_iter = list(re.finditer(r"<(/?)([A-Za-z][A-Za-z0-9_.-]*)([^<>]*?)>", raw_inner))
    if not tag_iter:
        return None

    for tm in tag_iter:
        inner_tag_l = tm.group(2).lower()
        if inner_tag_l == tag_l or inner_tag_l not in INLINE_STITCH_TAGS:
            return None
        attrs_blob = tm.group(3)
        if attrs_blob:
            for attr_m in re.finditer(r"([a-zA-Z][a-zA-Z0-9-]*)\s*=", attrs_blob):
                if attr_m.group(1).lower() in SAFE_UI_ATTRIBUTES:
                    return None

    # Remove <code>...</code> bodies and inline tags to verify human-translatable prose exists
    without_code = re.sub(r"<code\b[^>]*>.*?</code>", " ", raw_inner, flags=re.IGNORECASE | re.DOTALL)
    visible_prose = re.sub(r"<[^<>]+>", " ", without_code).strip()
    if not _looks_like_clean_ui_text(visible_prose, is_jsx=is_jsx):
        return None

    lead_ws = len(raw_inner) - len(raw_inner.lstrip())
    trail_ws = len(raw_inner) - len(raw_inner.rstrip())
    inner_start = body_start + lead_ws
    inner_end = close_m.start() - trail_ws
    if inner_end <= inner_start:
        return None
    return inner_start, inner_end, close_m.end()


def _extract_ui_markup_entries(
    content: str,
    rel_file: str,
    ext: str,
    entries: list[dict[str, Any]],
) -> None:
    is_jsx = ext in {".jsx", ".tsx"}

    scan_ranges: list[tuple[int, int]] = []
    if ext == ".vue":
        m = VUE_TEMPLATE_RE.search(content)
        if not m:
            return
        scan_ranges.append((m.start(1), m.end(1)))
    else:
        scan_ranges.append((0, len(content)))

    def _capture_following_text(pos: int, range_end: int, tag_label: str) -> int:
        text_start = pos
        while pos < range_end and content[pos] != "<":
            if is_jsx and content[pos] in "{}":
                break
            pos += 1
        text_end = pos

        if text_end > text_start and text_end < range_end and content[text_end] in "<{":
            segment = content[text_start:text_end]
            leading_ws = len(segment) - len(segment.lstrip())
            trailing_ws = len(segment) - len(segment.rstrip())
            inner_start = text_start + leading_ws
            inner_end = text_end - trailing_ws
            if inner_start < inner_end and (
                content[inner_start] in ",;:"
                or content[inner_start : inner_start + 2] in (". ", ".\n", ".\t")
            ):
                inner_start += 1
                while inner_start < inner_end and content[inner_start] in " \t\r\n":
                    inner_start += 1
            if inner_end > inner_start:
                inner_text = content[inner_start:inner_end]
                if _looks_like_clean_ui_text(inner_text, is_jsx=is_jsx):
                    entries.append(
                        {
                            "file": rel_file,
                            "mode": "ui_text",
                            "format": "markup_text",
                            "tag": tag_label,
                            "start": inner_start,
                            "end": inner_end,
                            "context": f"Texto dentro de <{tag_label}>",
                            "source_text": inner_text,
                            "translated_text": "",
                            "skip": False,
                            "placeholders": dict(extract_placeholders(inner_text)),
                            "html_tags": dict(extract_html_tags(inner_text)),
                        }
                    )
        return pos

    for range_start, range_end in scan_ranges:
        i = range_start
        skip_tag_stack: list[str] = []
        ui_tag_stack: list[str] = []
        last_open_tag: str | None = None

        while i < range_end:
            if content.startswith("<!--", i):
                end_comment = content.find("-->", i + 4, range_end)
                i = (end_comment + 3) if end_comment != -1 else range_end
                continue

            if is_jsx and not skip_tag_stack:
                if content.startswith("//", i):
                    nl = content.find("\n", i + 2, range_end)
                    i = (nl + 1) if nl != -1 else range_end
                    continue
                if content.startswith("/*", i):
                    end_c = content.find("*/", i + 2, range_end)
                    i = (end_c + 2) if end_c != -1 else range_end
                    continue

            ch = content[i]

            # Inside an active JSX UI tag, extract ternary/fallback string branches from {expr}
            # and resume capturing trailing text after '}'!
            if is_jsx and not skip_tag_stack and ui_tag_stack and ch == "{":
                close_b = _find_balanced_jsx_brace(content, i, range_end)
                if close_b != -1:
                    extract_jsx_expression_entries(
                        content,
                        i + 1,
                        close_b,
                        rel_file,
                        f"JSX expr em <{ui_tag_stack[-1]}>",
                        entries,
                    )
                    i = close_b + 1
                    i = _capture_following_text(i, range_end, ui_tag_stack[-1])
                    continue

            if is_jsx and not skip_tag_stack and ch in ('"', "'", "`"):
                prev_idx = i - 1
                while prev_idx >= range_start and content[prev_idx] in " \t":
                    prev_idx -= 1
                if prev_idx >= range_start and content[prev_idx] in "=([,:+":
                    q = ch
                    k = i + 1
                    while k < range_end:
                        if content[k] == "\\" and k + 1 < range_end:
                            k += 2
                            continue
                        if content[k] == q:
                            k += 1
                            break
                        if q != "`" and content[k] == "\n":
                            break
                        k += 1
                    i = k
                    continue

            if ch == "<":
                if i + 1 < range_end and content[i + 1] == "/":
                    close_m = re.match(r"</([A-Za-z][A-Za-z0-9_.-]*)\s*>", content[i:range_end])
                    if close_m:
                        tag_l = close_m.group(1).lower()
                        if skip_tag_stack:
                            if skip_tag_stack[-1] == tag_l:
                                skip_tag_stack.pop()
                        else:
                            for idx in range(len(ui_tag_stack) - 1, -1, -1):
                                if ui_tag_stack[idx].lower() == tag_l:
                                    del ui_tag_stack[idx:]
                                    break
                        last_open_tag = None
                        i += close_m.end()
                        if not skip_tag_stack and ui_tag_stack:
                            i = _capture_following_text(i, range_end, ui_tag_stack[-1])
                        continue
                    i += 1
                    continue

                tag_head = re.match(r"<([A-Za-z][A-Za-z0-9_.-]*)(?=[\s/>])", content[i:range_end])
                if not tag_head:
                    i += 1
                    continue

                tag_name = tag_head.group(1)
                tag_lower = tag_name.lower()

                if skip_tag_stack:
                    i += 1
                    continue

                j = i + tag_head.end()
                brace_depth = 0
                quote_char: str | None = None
                tag_end = -1
                self_closing = False
                tag_attrs: list[tuple[str, int, int, str]] = []
                jsx_expr_attrs: list[tuple[str, int, int]] = []

                while j < range_end:
                    cj = content[j]
                    if quote_char:
                        if cj == "\\" and j + 1 < range_end:
                            j += 2
                            continue
                        if cj == quote_char:
                            quote_char = None
                        j += 1
                        continue

                    if brace_depth > 0:
                        if cj in ('"', "'", "`"):
                            quote_char = cj
                        elif cj == "{":
                            brace_depth += 1
                        elif cj == "}":
                            brace_depth -= 1
                        j += 1
                        continue

                    if cj == "{":
                        brace_depth += 1
                        j += 1
                        continue
                    if cj in ('"', "'"):
                        quote_char = cj
                        j += 1
                        continue
                    if cj == ">":
                        if j > i and content[j - 1] == "=":
                            tag_end = -1
                            break
                        self_closing = j > i and content[j - 1] == "/"
                        tag_end = j
                        break

                    attr_m = re.match(
                        r"""([a-zA-Z][a-zA-Z0-9-]*)\s*=\s*(["'])((?:\\.|(?!\2)[^\\\n])*)\2""",
                        content[j:range_end],
                    )
                    if attr_m and (j == i + tag_head.end() or content[j - 1].isspace()):
                        attr_name = attr_m.group(1)
                        attr_quote = attr_m.group(2)
                        val_start = j + attr_m.start(3)
                        val_end = j + attr_m.end(3)
                        if attr_name.lower() in SAFE_UI_ATTRIBUTES:
                            tag_attrs.append((attr_name, val_start, val_end, attr_quote))
                        j += attr_m.end()
                        continue

                    if is_jsx:
                        expr_attr_m = re.match(
                            r"([a-zA-Z][a-zA-Z0-9-]*)\s*=\s*\{",
                            content[j:range_end],
                        )
                        if expr_attr_m and (j == i + tag_head.end() or content[j - 1].isspace()):
                            attr_name = expr_attr_m.group(1)
                            open_b = j + expr_attr_m.end() - 1
                            close_b = _find_balanced_jsx_brace(content, open_b, range_end)
                            if close_b != -1:
                                if attr_name.lower() in SAFE_UI_ATTRIBUTES:
                                    jsx_expr_attrs.append((attr_name, open_b + 1, close_b))
                                j = close_b + 1
                                continue

                    j += 1

                if tag_end == -1:
                    i += 1
                    continue

                next_non_ws_idx = tag_end + 1
                while next_non_ws_idx < range_end and content[next_non_ws_idx] in " \t":
                    next_non_ws_idx += 1
                if is_jsx and not _is_valid_ui_tag_name(tag_name, is_jsx=True) and tag_lower not in RAW_SKIP_TAGS:
                    i = tag_end + 1
                    continue
                if is_jsx and next_non_ws_idx < range_end and content[next_non_ws_idx] == "(":
                    i = tag_end + 1
                    continue

                if tag_lower not in RAW_SKIP_TAGS:
                    for attr_name, val_start, val_end, attr_quote in tag_attrs:
                        raw_val = content[val_start:val_end]
                        if _looks_like_clean_ui_text(raw_val, is_jsx=False):
                            entries.append(
                                {
                                    "file": rel_file,
                                    "mode": "ui_text",
                                    "format": "markup_attr",
                                    "tag": tag_name,
                                    "attribute": attr_name,
                                    "quote": attr_quote,
                                    "start": val_start,
                                    "end": val_end,
                                    "context": f"<{tag_name} {attr_name}=...>",
                                    "source_text": raw_val,
                                    "translated_text": "",
                                    "skip": False,
                                    "placeholders": dict(extract_placeholders(raw_val)),
                                    "html_tags": dict(extract_html_tags(raw_val)),
                                }
                            )
                    for attr_name, expr_s, expr_e in jsx_expr_attrs:
                        extract_jsx_expression_entries(
                            content,
                            expr_s,
                            expr_e,
                            rel_file,
                            f"<{tag_name} {attr_name}={{...}}>",
                            entries,
                        )

                if tag_lower in SKIP_INNER_TEXT_TAGS and not self_closing:
                    skip_tag_stack.append(tag_lower)
                    last_open_tag = None
                    i = tag_end + 1
                    continue

                if not self_closing and _is_valid_ui_tag_name(tag_name, is_jsx=is_jsx):
                    # Try whole-sentence inline tag stitching before falling back to segmented capture
                    stitched = _try_stitch_inline_container(
                        content, tag_end + 1, range_end, tag_name, is_jsx=is_jsx
                    )
                    if stitched is not None:
                        s_start, s_end, after_close = stitched
                        s_text = content[s_start:s_end]
                        entries.append(
                            {
                                "file": rel_file,
                                "mode": "ui_text",
                                "format": "markup_text",
                                "tag": tag_name,
                                "stitched_inline": True,
                                "start": s_start,
                                "end": s_end,
                                "context": f"Frase com tags inline em <{tag_name}>",
                                "source_text": s_text,
                                "translated_text": "",
                                "skip": False,
                                "placeholders": dict(extract_placeholders(s_text)),
                                "html_tags": dict(extract_html_tags(s_text)),
                                "html_code_spans": dict(extract_html_code_spans(s_text)),
                            }
                        )
                        i = after_close
                        if not skip_tag_stack and ui_tag_stack:
                            i = _capture_following_text(i, range_end, ui_tag_stack[-1])
                        continue

                    ui_tag_stack.append(tag_name)
                    last_open_tag = tag_name
                else:
                    last_open_tag = None

                i = tag_end + 1

                if last_open_tag and not skip_tag_stack:
                    i = _capture_following_text(i, range_end, last_open_tag)
                    last_open_tag = None
                continue

            i += 1


def _choose_preferred_resx_files(resx_files: list[Path], source_lang: str | None) -> list[Path]:
    if not resx_files:
        return []
    if source_lang and source_lang.lower() == "all":
        return resx_files

    grouped: dict[tuple[Path, str], list[tuple[str, Path]]] = {}
    for f in resx_files:
        m = re.match(r"^(.+)\.([A-Za-z]{2}(?:[-_][A-Za-z]{2,4})?)$", f.stem)
        if m and LOCALE_FILE_RE.match(m.group(2)):
            base_name, loc = m.group(1), m.group(2).lower().replace("_", "-")
        else:
            base_name, loc = f.stem, ""
        grouped.setdefault((f.parent, base_name), []).append((loc, f))

    priority = ["", "en", "en-us", "en-gb", "zh-cn", "zh", "ko", "ja", "es"]
    selected: list[Path] = []
    for _, items in sorted(grouped.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        by_loc = {loc: fp for loc, fp in items}
        if source_lang:
            want = source_lang.lower().replace("_", "-")
            for loc, fp in items:
                if loc == want or loc.startswith(want + "-"):
                    selected.append(fp)
                    break
            continue
        chosen = None
        for pref in priority:
            if pref in by_loc:
                chosen = by_loc[pref]
                break
        selected.append(chosen or items[0][1])
    return selected


def scan_project(
    project_root: Path,
    output_path: Path,
    mode: str = "auto",
    source_lang: str | None = None,
    include_code: bool = False,
    include_docs: bool = False,
    include_scripts: bool = False,
    include_tests: bool = False,
    include_locales: bool = False,
    include_css: bool = False,
    include_py_cli: bool = False,
) -> dict[str, Any]:
    project_root = project_root.resolve()
    if not project_root.is_dir():
        raise FileNotFoundError(f"Diretório do projeto não encontrado: {project_root}")

    if mode == "fullstack":
        include_code = True
        include_docs = True
        include_scripts = True
        include_locales = True
        include_css = True
        include_py_cli = True
    if include_code:
        include_py_cli = True

    all_files = _walk_project_files(project_root)

    # Level 1 (i18n) discovery
    i18n_json_files = _choose_preferred_locale_files(
        [f for f in all_files if _is_i18n_json(f, project_root)], project_root, source_lang
    )
    i18n_yaml_files = _choose_preferred_locale_files(
        [f for f in all_files if _is_i18n_yaml(f, project_root)], project_root, source_lang
    )
    i18n_js_ts_files = _choose_preferred_locale_files(
        [f for f in all_files if _is_i18n_js_ts(f, project_root)], project_root, source_lang
    )
    i18n_properties_files = [f for f in all_files if _is_i18n_properties(f, project_root)]
    po_files = [f for f in all_files if f.suffix.lower() == ".po" and not _is_portuguese_file(f)]
    android_xml_files = [
        f for f in all_files
        if f.name == "strings.xml" and not PORTUGUESE_LOCALE_RE.search(f.parent.name.replace("values-", ""))
    ]
    raw_resx_files = [f for f in all_files if f.suffix.lower() == ".resx" and not _is_portuguese_file(f)]
    resx_files = _choose_preferred_resx_files(raw_resx_files, source_lang)
    has_i18n = bool(
        i18n_json_files
        or i18n_yaml_files
        or i18n_js_ts_files
        or i18n_properties_files
        or po_files
        or android_xml_files
        or resx_files
    )

    # Level 2 (UI hardcoded & Desktop UI) discovery
    ui_exts = {".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx"}
    ui_files = [f for f in all_files if f.suffix.lower() in ui_exts]
    qt_ui_files = [f for f in all_files if f.suffix.lower() == ".ui"]
    py_files = [f for f in all_files if f.suffix.lower() == ".py"]
    rust_files = [
        f for f in all_files
        if f.suffix.lower() == ".rs"
        and (include_tests or ("tests" not in f.relative_to(project_root).parts and not f.name.endswith("_test.rs")))
    ]

    # Level 3 (Fullstack code / docs / scripts) discovery
    js_ts_code_exts = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
    i18n_js_ts_set = set(i18n_js_ts_files)
    js_ts_code_files = [
        f for f in all_files
        if f.suffix.lower() in js_ts_code_exts
        and f not in i18n_js_ts_set
        and (include_tests or not re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", f.name))
    ]
    go_files = [
        f for f in all_files
        if f.suffix.lower() == ".go"
        and (include_tests or not f.name.endswith("_test.go"))
    ]
    md_files = [
        f for f in all_files
        if f.suffix.lower() == ".md" and f.name.upper() != "CHANGELOG.MD"
    ]
    sh_files = [f for f in all_files if f.suffix.lower() == ".sh"]
    css_files = [f for f in all_files if f.suffix.lower() == ".css"]

    run_i18n = mode in {"i18n", "all", "fullstack"} or (mode == "auto" and has_i18n)
    run_ui = mode in {"ui", "all", "fullstack"} or (mode == "auto" and not has_i18n)

    files_meta: dict[str, dict[str, Any]] = {}
    entries: list[dict[str, Any]] = []
    occupied_spans_by_file: dict[str, list[tuple[int, int]]] = {}

    if run_i18n:
        for f in i18n_json_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            before = len(entries)
            _extract_json_entries(data, rel, [], entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "json",
                    "mode": "i18n",
                    "indent": detect_json_indent(raw),
                }

        for f in i18n_yaml_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_yaml_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "yaml",
                    "mode": "i18n",
                }

        for f in i18n_js_ts_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_js_ts_locale_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "js_locale",
                    "mode": "i18n",
                }

        for f in i18n_properties_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_properties_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "properties",
                    "mode": "i18n",
                }

        for f in po_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_po_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "po",
                    "mode": "i18n",
                }

        for f in android_xml_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_android_xml_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "android_xml",
                    "mode": "i18n",
                }

        for f in resx_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_resx_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "resx",
                    "mode": "i18n",
                }

    if run_ui:
        for f in ui_files:
            rel = f.relative_to(project_root).as_posix()
            try:
                raw = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            before = len(entries)
            _extract_ui_markup_entries(raw, rel, f.suffix.lower(), entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "markup",
                    "mode": "ui_text",
                }
                occupied_spans_by_file[rel] = [
                    (e["start"], e["end"]) for e in entries[before:] if "start" in e and "end" in e
                ]

        for f in py_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_python_ui_ast_entries(raw, rel, entries, include_cli=include_py_cli)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "python_ast",
                    "mode": "ui_text",
                }

        for f in qt_ui_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_qt_ui_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "qt_ui",
                    "mode": "ui_text",
                }

        for f in rust_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            is_rs_test = "tests" in f.relative_to(project_root).parts or f.name.endswith("_test.rs")
            before = len(entries)
            extract_rust_entries(
                raw,
                rel,
                entries,
                include_cli_code=include_code,
                is_test_file=is_rs_test,
            )
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "rust_literal",
                    "mode": "ui_text" if not include_code else "rust_code",
                }

    if include_py_cli and not run_ui:
        for f in py_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            _extract_python_ui_ast_entries(raw, rel, entries, include_cli=True)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "python_ast",
                    "mode": "py_cli",
                }

    if include_code:
        for f in ui_files:
            if f.suffix.lower() not in {".html", ".htm", ".vue", ".svelte"}:
                continue
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            for sm in re.finditer(r"<script\b[^>]*>(.*?)</script>", raw, re.IGNORECASE | re.DOTALL):
                script_body = sm.group(1)
                script_offset = sm.start(1)
                temp_entries: list[dict[str, Any]] = []
                extract_js_ts_code_entries(
                    script_body,
                    rel,
                    temp_entries,
                    existing_spans=None,
                    include_locales=include_locales,
                )
                for te in temp_entries:
                    te["start"] += script_offset
                    te["end"] += script_offset
                    te["mode"] = "ui_text" if f.suffix.lower() in {".html", ".htm"} else "js_code"
                    te["context"] = f"{f.suffix.upper().lstrip('.')} <script>: {te.get('context', '')}"
                    entries.append(te)
                if temp_entries and rel not in files_meta:
                    files_meta[rel] = {
                        "sha256": sha256_file(f),
                        "format": "markup",
                        "mode": "ui_text",
                    }

        for f in js_ts_code_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_js_ts_code_entries(
                raw,
                rel,
                entries,
                existing_spans=occupied_spans_by_file.get(rel),
                include_locales=include_locales,
            )
            if len(entries) > before and rel not in files_meta:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "js_code",
                    "mode": "js_code",
                }

        for f in go_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_go_literal_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "go_literal",
                    "mode": "go_code",
                }

        if not run_ui:
            for f in rust_files:
                rel = f.relative_to(project_root).as_posix()
                raw = _read_utf8_safe(f, rel)
                if raw is None:
                    continue
                is_rs_test = "tests" in f.relative_to(project_root).parts or f.name.endswith("_test.rs")
                before = len(entries)
                extract_rust_entries(
                    raw,
                    rel,
                    entries,
                    include_cli_code=True,
                    is_test_file=is_rs_test,
                )
                if len(entries) > before:
                    files_meta[rel] = {
                        "sha256": sha256_file(f),
                        "format": "rust_literal",
                        "mode": "rust_code",
                    }

    if include_docs:
        for f in md_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_markdown_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "markdown",
                    "mode": "docs",
                }

    if include_scripts:
        for f in sh_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_shell_entries(raw, rel, entries)
            if len(entries) > before:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "shell",
                    "mode": "script",
                }

    if include_css:
        for f in ui_files:
            if f.suffix.lower() not in {".html", ".htm", ".vue", ".svelte"}:
                continue
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            for stm in re.finditer(r"<style\b[^>]*>(.*?)</style>", raw, re.IGNORECASE | re.DOTALL):
                extract_css_content_entries(stm.group(1), rel, entries, base_offset=stm.start(1))
            if len(entries) > before and rel not in files_meta:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "markup",
                    "mode": "ui_text",
                }

        for f in css_files:
            rel = f.relative_to(project_root).as_posix()
            raw = _read_utf8_safe(f, rel)
            if raw is None:
                continue
            before = len(entries)
            extract_css_content_entries(raw, rel, entries, base_offset=0)
            if len(entries) > before and rel not in files_meta:
                files_meta[rel] = {
                    "sha256": sha256_file(f),
                    "format": "css",
                    "mode": "ui_text",
                }

    for idx, entry in enumerate(entries, start=1):
        entry["id"] = f"T{idx:05d}"

    effective_mode = (
        "fullstack"
        if mode == "fullstack"
        else ("i18n" if (run_i18n and not run_ui) else ("ui" if (run_ui and not run_i18n) else "all"))
    )
    cjk_count = sum(1 for e in entries if has_cjk(e["source_text"]))
    unique_count = len({e["source_text"] for e in entries})

    queue = {
        "version": "2.0",
        "project_root": str(project_root),
        "scan_mode": effective_mode,
        "summary": {
            "total_files": len(files_meta),
            "total_entries": len(entries),
            "unique_texts": unique_count,
            "i18n_entries": sum(1 for e in entries if e["mode"] == "i18n"),
            "ui_text_entries": sum(1 for e in entries if e["mode"] == "ui_text"),
            "code_entries": sum(1 for e in entries if e["mode"] in {"js_code", "js_test", "go_code", "go_test", "py_cli", "rust_code", "rust_test"}),
            "docs_entries": sum(1 for e in entries if e["mode"] == "docs"),
            "script_entries": sum(1 for e in entries if e["mode"] == "script"),
            "locale_entries": sum(1 for e in entries if e["mode"] == "locale"),
            "needs_review_entries": sum(1 for e in entries if e.get("needs_review")),
            "cjk_entries": cjk_count,
        },
        "files": files_meta,
        "entries": entries,
    }

    save_json(output_path, queue)
    return queue


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extrator seguro (somente leitura) de textos de UI/i18n/código/docs para tradução PT-BR."
    )
    parser.add_argument("project_dir", type=Path, help="Caminho do projeto baixado do GitHub")
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT_DIR / "work" / "translation_queue.json",
        help="Arquivo JSON de saída da fila de tradução",
    )
    parser.add_argument(
        "--mode",
        choices=["auto", "i18n", "ui", "all", "fullstack"],
        default="auto",
        help="auto: prioriza i18n; fullstack: inclui UI + código JS/TS/Go + Markdown + scripts + locales",
    )
    parser.add_argument(
        "--source-lang",
        type=str,
        default=None,
        help="Idioma de origem preferencial (ex: en, zh-CN, all)",
    )
    parser.add_argument("--include-code", action="store_true", help="Inclui strings em código JS/TS e Go")
    parser.add_argument("--include-docs", action="store_true", help="Inclui arquivos Markdown (exceto CHANGELOG.md)")
    parser.add_argument("--include-scripts", action="store_true", help="Inclui mensagens de scripts Shell (.sh)")
    parser.add_argument("--include-tests", action="store_true", help="Inclui arquivos de teste (*_test.go, *.test.*)")
    parser.add_argument("--include-locales", action="store_true", help="Detecta locales zh-CN/en-US para troca para pt-BR")
    parser.add_argument("--include-css", action="store_true", help="Inclui textos legíveis em CSS content: \"...\"")
    parser.add_argument("--include-py-cli", action="store_true", help="Inclui mensagens CLI Python (argparse/click/typer/rich) via AST")
    args = parser.parse_args()

    queue = scan_project(
        args.project_dir,
        args.output,
        mode=args.mode,
        source_lang=args.source_lang,
        include_code=args.include_code,
        include_docs=args.include_docs,
        include_scripts=args.include_scripts,
        include_tests=args.include_tests,
        include_locales=args.include_locales,
        include_css=args.include_css,
        include_py_cli=args.include_py_cli,
    )
    s = queue["summary"]
    print(f"[EXTRATOR] Projeto analisado (SOMENTE LEITURA): {queue['project_root']}")
    print(f"[EXTRATOR] Modo selecionado: {queue['scan_mode']}")
    print(
        f"[EXTRATOR] Arquivos: {s['total_files']} | "
        f"Entradas totais: {s['total_entries']} | "
        f"Textos únicos: {s['unique_texts']} "
        f"(i18n: {s['i18n_entries']}, UI: {s['ui_text_entries']}, código: {s['code_entries']}, "
        f"docs: {s['docs_entries']}, scripts: {s['script_entries']}, revisão: {s['needs_review_entries']}, CJK: {s['cjk_entries']})"
    )
    print(f"[EXTRATOR] Fila salva em: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
