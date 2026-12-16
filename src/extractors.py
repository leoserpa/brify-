"""Extratores léxicos puros (stdlib Python) para código JS/TS, Go, Markdown, Shell e locales.

Mantém 100% de aderência à ADR-004 (zero dependências externas) e inclui
detecção automática de strings funcionais (`needs_review`) para proteger
regexes, comparações em runtime, chaves de mapa e invariantes de runa.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any
from xml.sax.saxutils import unescape as xml_unescape

from src.common import (
    extract_html_tags,
    extract_placeholders,
    has_cjk,
    is_translatable_human_text,
)

# Go fmt format verbs (in exact order)
GO_FMT_VERB_RE = re.compile(
    r"%(?:\[\d+\])?[-+# 0]*(?:\*|\d+)?(?:\.(?:\*|\d+))?[vTtbcdoqxXUbeEfFgGspq%]"
)

# Functional context patterns (preceding context before a string literal)
_REGEX_CALL_RE = re.compile(
    r"(?:regexp\.(?:MustCompile|Compile)|new\s+RegExp|re\.compile)\s*\(\s*$"
)
_REPEAT_CALL_RE = re.compile(r"strings\.Repeat\s*\(\s*$")
_COMPARISON_CTX_RE = re.compile(
    r"(?:strings\.(?:Contains|HasPrefix|HasSuffix|EqualFold|Index|TrimPrefix|TrimSuffix)"
    r"|\.(?:includes|startsWith|endsWith|indexOf))\s*\([^()\n]*$"
    r"|(?:case\s+|==\s*|!=\s*|===\s*|!==\s*)$"
)
_IMPORT_CTX_RE = re.compile(r"(?:^|\n)\s*(?:import|export|from|require)\b[^\n]*$")
_GO_STRUCT_TAG_RE = re.compile(r'^`[a-zA-Z0-9_]+:"[^`"]*"(?:\s+[a-zA-Z0-9_]+:"[^`"]*")*`$')

# Locale literals commonly safe to switch to pt-BR when --include-locales is enabled
_LOCALE_LITERAL_RE = re.compile(r"^(zh-CN|zh_CN|en-US|en_US)$")
_LOCALE_CALL_CTX_RE = re.compile(
    r"(?:toLocale(?:Date|Time)?String|Intl\.(?:DateTimeFormat|NumberFormat|RelativeTimeFormat)|lang\s*=)\s*\(?\s*$"
)

# UI/human-oriented JS/TS property or call contexts
_JS_HUMAN_CTX_RE = re.compile(
    r"(?:\b(?:label|title|description|placeholder|message|text|subtitle|heading|tooltip|alt|error|warning|confirm|summary|content|emptyText|helperText)\s*:\s*$"
    r"|(?:toast(?:\.(?:success|error|info|warning|loading|message))?|alert|confirm|Error)\s*\(\s*$)"
)
_JS_SKIP_PROP_RE = re.compile(
    r"\b(?:className|class|id|key|name|type|href|src|path|url|route|method|icon|variant|size|color|role|aria-controls|data-[a-z-]+)\s*[:=]\s*$"
)
_I18N_KEY_CALL_RE = re.compile(
    r"(?:\buseTranslations|\bi18n\.t|\$t|(?<![A-Za-z0-9_.$])t)\s*\(\s*$"
)
_JSX_EXPR_UI_OP_RE = re.compile(r"(?:\?|:(?!:)|\|\||\?\?|&&)\s*$")
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_CONTENT_PROP_RE = re.compile(
    r"""\bcontent\s*:\s*(["'])((?:\\.|(?!\1)[^\\\n])+)\1""",
    re.IGNORECASE,
)
_CSS_ICON_ESCAPE_RE = re.compile(r"^\\[0-9a-fA-F]{2,6}$")

# Shell human-facing commands
_SH_MSG_RE = re.compile(
    r"""(?m)^(?P<indent>[ \t]*)(?P<cmd>(?:echo|printf|info|ok|warn|die|error|log)\b[^\n#]*?)(?P<q>"|')(?P<val>(?:\\.|(?!\3)[^\\\n])+)(?P=q)"""
)
_SH_READ_P_RE = re.compile(
    r"""(?m)(?P<prefix>\bread\b[^\n#]*?-p[ \t]+)(?P<q>"|')(?P<val>(?:\\.|(?!\2)[^\\\n])+)(?P=q)"""
)

# Markdown structural skip helpers
_MD_FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")
_MD_HEADING_RE = re.compile(r"^([ \t]*#{1,6}[ \t]+)(.+?)[ \t]*$")
_MD_LIST_RE = re.compile(r"^([ \t]*(?:[-*+]|\d+\.)[ \t]+(?:\[[ xX]\][ \t]+)?)(.+?)[ \t]*$")
_MD_BLOCKQUOTE_RE = re.compile(r"^([ \t]*>[ \t]*)(.+?)[ \t]*$")


def extract_go_fmt_verbs(text: str) -> list[str]:
    """Return Go fmt verbs in exact order (ignoring escaped %%)."""
    return [v for v in GO_FMT_VERB_RE.findall(text) if v != "%%"]


def _detect_functional_context(
    content: str, start: int, end: int, decoded_text: str, raw_token: str
) -> tuple[bool, str, bool]:
    """Detect whether a string literal plays a functional/runtime role.

    Returns (needs_review, review_reason, auto_skip).
    """
    prefix = content[max(0, start - 120) : start]
    suffix = content[end : min(len(content), end + 24)].lstrip()

    if _REGEX_CALL_RE.search(prefix):
        return True, "regex_matcher", True

    if _REPEAT_CALL_RE.search(prefix) and len(decoded_text) <= 2:
        return True, "single_rune_repeat_invariant", False

    if _COMPARISON_CTX_RE.search(prefix):
        return True, "runtime_comparison_or_key", False

    # Map/dict literal key: `"foo": value`
    if suffix.startswith(":") and not suffix.startswith(":="):
        line_start = content.rfind("\n", 0, start) + 1
        line_before = content[line_start:start].strip()
        if not line_before or line_before.endswith(("{", ",")):
            return True, "map_or_object_key", False

    return False, "", False


# ---------------------------------------------------------------------------
# 1. Go lexical scanner (pure stdlib)
# ---------------------------------------------------------------------------

def scan_go_tokens(text: str) -> list[tuple[str, int, int, str]]:
    """Tokenize comments, strings, raw strings, and runes in Go source code."""
    tokens: list[tuple[str, int, int, str]] = []
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            j = n if j == -1 else j
            tokens.append(("comment", i, j, text[i:j]))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            tokens.append(("comment", i, j, text[i:j]))
            i = j
        elif c == "`":
            j = text.find("`", i + 1)
            if j == -1:
                raise ValueError(f"Raw string Go não terminada no offset {i}")
            tokens.append(("raw_string", i, j + 1, text[i : j + 1]))
            i = j + 1
        elif c == '"':
            j = i + 1
            while j < n:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == '"':
                    break
                if ch == "\n":
                    raise ValueError(f"Quebra de linha ilegal em string Go no offset {i}")
                j += 1
            if j >= n or text[j] != '"':
                raise ValueError(f"String Go não terminada no offset {i}")
            tokens.append(("string", i, j + 1, text[i : j + 1]))
            i = j + 1
        elif c == "'":
            j = i + 1
            while j < n:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "'":
                    break
                j += 1
            if j >= n or text[j] != "'":
                raise ValueError(f"Rune Go não terminada no offset {i}")
            tokens.append(("rune", i, j + 1, text[i : j + 1]))
            i = j + 1
        else:
            i += 1
    return tokens


def verify_go_syntax(text: str) -> None:
    """Verify Go string/rune lexing and balanced braces/parens/brackets outside literals."""
    tokens = scan_go_tokens(text)
    cleaned: list[str] = []
    last = 0
    for _, s, e, _ in tokens:
        cleaned.append(text[last:s])
        last = e
    cleaned.append(text[last:])
    code_only = "".join(cleaned)
    for open_ch, close_ch in (("{", "}"), ("(", ")"), ("[", "]")):
        if code_only.count(open_ch) != code_only.count(close_ch):
            raise ValueError(
                f"Desbalanceamento Go para '{open_ch}{close_ch}': "
                f"{code_only.count(open_ch)} != {code_only.count(close_ch)}"
            )


def _decode_go_interpreted(raw: str) -> str:
    inner = raw[1:-1]
    return (
        inner.replace(r"\\", "\x00")
        .replace(r"\n", "\n")
        .replace(r"\r", "\r")
        .replace(r"\t", "\t")
        .replace(r"\"", '"')
        .replace("\x00", "\\")
    )


def _is_go_import_line(content: str, start: int) -> bool:
    line_start = content.rfind("\n", 0, start) + 1
    line = content[line_start:start].strip()
    if line.startswith("import "):
        return True
    # Inside import (...) block: look back up to 2000 chars for nearest unmatched `import (`
    window = content[max(0, start - 2000) : start]
    imp_idx = window.rfind("import (")
    if imp_idx != -1 and ")" not in window[imp_idx:]:
        return True
    return False


def extract_go_literal_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract translatable string literals from a Go file using exact lexing."""
    try:
        tokens = scan_go_tokens(content)
    except ValueError:
        return

    is_test_file = rel_file.endswith("_test.go")

    for kind, start, end, raw in tokens:
        if kind not in ("string", "raw_string"):
            continue
        if _is_go_import_line(content, start):
            continue
        if kind == "raw_string" and _GO_STRUCT_TAG_RE.match(raw):
            continue

        decoded = raw[1:-1] if kind == "raw_string" else _decode_go_interpreted(raw)
        if not decoded.strip():
            continue

        # Require either CJK or clear multi-word human message to avoid touching code tokens
        if not has_cjk(decoded):
            if not is_translatable_human_text(decoded) or " " not in decoded.strip():
                continue
            # Skip pure SQL queries without CJK
            upper = decoded.strip().upper()
            if upper.startswith(("SELECT ", "INSERT ", "UPDATE ", "DELETE ", "CREATE ", "ALTER ", "DROP ", "WITH ")):
                continue

        needs_review, review_reason, auto_skip = _detect_functional_context(
            content, start, end, decoded, raw
        )
        line_no = content.count("\n", 0, start) + 1
        quote = "`" if kind == "raw_string" else '"'
        entry: dict[str, Any] = {
            "file": rel_file,
            "mode": "go_test" if is_test_file else "go_code",
            "format": "go_literal",
            "quote": quote,
            "start": start,
            "end": end,
            "raw_token": raw,
            "context": f"Go {kind} em {rel_file}:{line_no}",
            "source_text": decoded,
            "translated_text": "",
            "skip": auto_skip,
            "placeholders": dict(extract_placeholders(decoded)),
            "html_tags": dict(extract_html_tags(decoded)),
            "go_fmt_verbs": extract_go_fmt_verbs(decoded),
            "is_test": is_test_file,
        }
        if needs_review:
            entry["needs_review"] = True
            entry["review_reason"] = review_reason
        entries.append(entry)


# ---------------------------------------------------------------------------
# 2. JS/TS code string & locale lexical extractor (pure stdlib)
# ---------------------------------------------------------------------------

def scan_js_ts_tokens(text: str) -> list[tuple[str, int, int, str]]:
    """Lex comments, quoted strings, and simple template literals in JS/TS/JSX/TSX."""
    tokens: list[tuple[str, int, int, str]] = []
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i + 2)
            j = n if j == -1 else j
            tokens.append(("comment", i, j, text[i:j]))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            tokens.append(("comment", i, j, text[i:j]))
            i = j
        elif c in ('"', "'"):
            q = c
            j = i + 1
            while j < n:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == q:
                    break
                if ch == "\n":
                    break
                j += 1
            if j < n and text[j] == q:
                tokens.append(("string", i, j + 1, text[i : j + 1]))
                i = j + 1
            else:
                i += 1
        elif c == "`":
            # Scan template literal, emitting segments outside ${...}
            j = i + 1
            has_expr = False
            seg_start = i
            while j < n:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "`":
                    kind = "template_tail" if has_expr else "template"
                    tokens.append((kind, seg_start, j + 1, text[seg_start : j + 1]))
                    j += 1
                    break
                if ch == "$" and j + 1 < n and text[j + 1] == "{":
                    kind = "template_middle" if has_expr else "template_head"
                    tokens.append((kind, seg_start, j + 2, text[seg_start : j + 2]))
                    has_expr = True
                    # Find balanced '}' for ${...} and recursively tokenize inner expression
                    j += 2
                    expr_start = j
                    depth = 1
                    while j < n and depth > 0:
                        ec = text[j]
                        if ec == "/" and j + 1 < n and text[j + 1] == "/":
                            nl = text.find("\n", j + 2)
                            j = n if nl == -1 else nl + 1
                            continue
                        if ec == "/" and j + 1 < n and text[j + 1] == "*":
                            end_c = text.find("*/", j + 2)
                            j = n if end_c == -1 else end_c + 2
                            continue
                        if ec in ('"', "'"):
                            eq = ec
                            j += 1
                            while j < n and text[j] not in (eq, "\n"):
                                if text[j] == "\\" and j + 1 < n:
                                    j += 2
                                else:
                                    j += 1
                            if j < n and text[j] == eq:
                                j += 1
                            continue
                        if ec == "`":
                            j += 1
                            tdepth = 0
                            while j < n:
                                tc = text[j]
                                if tc == "\\":
                                    j += 2
                                    continue
                                if tc == "`" and tdepth == 0:
                                    j += 1
                                    break
                                if tc == "$" and j + 1 < n and text[j + 1] == "{":
                                    tdepth += 1
                                    j += 2
                                    continue
                                if tc == "}" and tdepth > 0:
                                    tdepth -= 1
                                j += 1
                            continue
                        if ec == "{":
                            depth += 1
                        elif ec == "}":
                            depth -= 1
                            if depth == 0:
                                expr_end = j
                                for sk, ss, se, sraw in scan_js_ts_tokens(text[expr_start:expr_end]):
                                    tokens.append((sk, expr_start + ss, expr_start + se, sraw))
                                seg_start = j
                                j += 1
                                break
                        j += 1
                    continue
                j += 1
            i = j
        else:
            i += 1
    return tokens


def _decode_js_string(raw: str) -> str:
    inner = raw[1:-1]
    return (
        inner.replace(r"\\", "\x00")
        .replace(r"\n", "\n")
        .replace(r"\r", "\r")
        .replace(r"\t", "\t")
        .replace(r"\"", '"')
        .replace(r"\'", "'")
        .replace("\x00", "\\")
    )


def extract_js_ts_code_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
    existing_spans: list[tuple[int, int]] | None = None,
    include_locales: bool = False,
) -> None:
    """Extract human-facing JS/TS string literals outside already-extracted markup spans."""
    occupied = existing_spans or []
    tokens = scan_js_ts_tokens(content)
    is_test_file = bool(re.search(r"\.(test|spec)\.[cm]?[jt]sx?$", rel_file))

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied)

    for kind, start, end, raw in tokens:
        if kind == "comment" or _overlaps(start, end):
            continue

        prefix = content[max(0, start - 100) : start]
        if _IMPORT_CTX_RE.search(prefix):
            continue

        # Handle locale literals when explicitly requested
        if include_locales and kind == "string":
            decoded_loc = raw[1:-1]
            if _LOCALE_LITERAL_RE.match(decoded_loc) and _LOCALE_CALL_CTX_RE.search(prefix):
                line_no = content.count("\n", 0, start) + 1
                entries.append(
                    {
                        "file": rel_file,
                        "mode": "locale",
                        "format": "js_code",
                        "quote": raw[0],
                        "token_kind": kind,
                        "start": start,
                        "end": end,
                        "raw_token": raw,
                        "context": f"Locale JS/TS em {rel_file}:{line_no}",
                        "source_text": decoded_loc,
                        "translated_text": "pt-BR",
                        "skip": False,
                        "placeholders": {},
                        "html_tags": {},
                        "is_test": is_test_file,
                    }
                )
                continue

        if kind == "string":
            decoded = _decode_js_string(raw)
            quote = raw[0]
        elif kind == "template":
            decoded = raw[1:-1]
            quote = "`"
        elif kind == "template_head":
            decoded = raw[1:-2]
            quote = "`"
        elif kind == "template_middle":
            decoded = raw[1:-2]
            quote = "`"
        elif kind == "template_tail":
            decoded = raw[1:-1]
            quote = "`"
        else:
            continue

        if not decoded.strip():
            continue

        if _JS_SKIP_PROP_RE.search(prefix) or _I18N_KEY_CALL_RE.search(prefix):
            continue

        # Extract if CJK OR if inside an explicit human-UI property/toast context
        if not has_cjk(decoded):
            if not (_JS_HUMAN_CTX_RE.search(prefix) and is_translatable_human_text(decoded)):
                continue

        needs_review, review_reason, auto_skip = _detect_functional_context(
            content, start, end, decoded, raw
        )
        line_no = content.count("\n", 0, start) + 1
        entry: dict[str, Any] = {
            "file": rel_file,
            "mode": "js_test" if is_test_file else "js_code",
            "format": "js_code",
            "quote": quote,
            "token_kind": kind,
            "start": start,
            "end": end,
            "raw_token": raw,
            "context": f"JS/TS {kind} em {rel_file}:{line_no}",
            "source_text": decoded,
            "translated_text": "",
            "skip": auto_skip,
            "placeholders": dict(extract_placeholders(decoded)),
            "html_tags": dict(extract_html_tags(decoded)),
            "is_test": is_test_file,
        }
        if needs_review:
            entry["needs_review"] = True
            entry["review_reason"] = review_reason
        entries.append(entry)


# ---------------------------------------------------------------------------
# 3. Markdown extractor (protects frontmatter & fenced code blocks)
# ---------------------------------------------------------------------------

def extract_markdown_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract translatable lines from Markdown while skipping code fences & frontmatter."""
    lines = content.splitlines(keepends=True)
    offset = 0
    in_fence = False
    fence_char = ""
    in_frontmatter = False

    for idx, line in enumerate(lines):
        line_len = len(line)
        stripped = line.strip()

        # YAML frontmatter on line 0
        if idx == 0 and stripped == "---":
            in_frontmatter = True
            offset += line_len
            continue
        if in_frontmatter:
            if stripped in ("---", "..."):
                in_frontmatter = False
            offset += line_len
            continue

        # Fenced code blocks (``` or ~~~)
        fm = _MD_FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
            elif marker == fence_char:
                in_fence = False
                fence_char = ""
            offset += line_len
            continue
        if in_fence:
            offset += line_len
            continue

        # Skip blank lines, thematic breaks, table separator rows, raw HTML lines
        if not stripped or re.fullmatch(r"[-*_=\s|:]+", stripped) or stripped.startswith("<"):
            offset += line_len
            continue

        # Determine inner translatable span on the line
        text_start = offset
        text_end = offset + len(line.rstrip("\r\n"))
        m = _MD_HEADING_RE.match(line.rstrip("\r\n")) or _MD_LIST_RE.match(line.rstrip("\r\n")) or _MD_BLOCKQUOTE_RE.match(line.rstrip("\r\n"))
        if m:
            text_start = offset + len(m.group(1))
            text_end = offset + m.end(2)
        else:
            lead = len(line) - len(line.lstrip(" \t"))
            text_start = offset + lead

        segment = content[text_start:text_end]
        if segment.strip() and is_translatable_human_text(segment):
            entries.append(
                {
                    "file": rel_file,
                    "mode": "docs",
                    "format": "markdown",
                    "start": text_start,
                    "end": text_end,
                    "context": f"Markdown linha {idx + 1} em {rel_file}",
                    "source_text": segment,
                    "translated_text": "",
                    "skip": False,
                    "placeholders": dict(extract_placeholders(segment)),
                    "html_tags": dict(extract_html_tags(segment)),
                }
            )
        offset += line_len


# ---------------------------------------------------------------------------
# 4. Shell script extractor (.sh messages)
# ---------------------------------------------------------------------------

def extract_shell_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract quoted human-facing messages from shell scripts (echo/info/warn/die/read -p)."""
    seen_spans: set[tuple[int, int]] = set()
    for regex, ctx_label in ((_SH_MSG_RE, "Shell msg"), (_SH_READ_P_RE, "Shell prompt")):
        for m in regex.finditer(content):
            val = m.group("val")
            start, end = m.span("val")
            if (start, end) in seen_spans:
                continue
            if not is_translatable_human_text(val):
                continue
            seen_spans.add((start, end))
            line_no = content.count("\n", 0, start) + 1
            entries.append(
                {
                    "file": rel_file,
                    "mode": "script",
                    "format": "shell",
                    "quote": m.group("q"),
                    "start": start,
                    "end": end,
                    "context": f"{ctx_label} em {rel_file}:{line_no}",
                    "source_text": val,
                    "translated_text": "",
                    "skip": False,
                    "placeholders": dict(extract_placeholders(val)),
                    "html_tags": dict(extract_html_tags(val)),
                }
            )


def extract_jsx_expression_entries(
    full_content: str,
    expr_start: int,
    expr_end: int,
    rel_file: str,
    context_label: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract safe UI string branches (ternary ?/:, fallback ||/??/&&, or CJK) inside a JSX {...} expression."""
    expr_slice = full_content[expr_start:expr_end]
    tokens = scan_js_ts_tokens(expr_slice)

    for kind, sub_s, sub_e, raw in tokens:
        if kind != "string":
            continue
        abs_s = expr_start + sub_s
        abs_e = expr_start + sub_e
        local_prefix = expr_slice[:sub_s]
        local_suffix = expr_slice[sub_e:].lstrip()

        # Never touch i18n keys (`t("...")`), comparisons (`x === "foo"`), or object keys (`{ key: ... }`)
        if _I18N_KEY_CALL_RE.search(local_prefix) or _JS_SKIP_PROP_RE.search(local_prefix):
            continue
        if _COMPARISON_CTX_RE.search(local_prefix) or local_suffix.startswith(("===", "!==", "==", "!=")):
            continue
        needs_review, _, auto_skip = _detect_functional_context(
            full_content, abs_s, abs_e, _decode_js_string(raw), raw
        )
        if needs_review or auto_skip:
            continue

        decoded = _decode_js_string(raw)
        if not is_translatable_human_text(decoded):
            continue

        # Accept CJK, explicit human props (`label: "..."`), or ternary/logical branches (`? "..." : "..."`, `|| "..."`)
        stripped_expr = expr_slice.strip()
        is_branch = (
            has_cjk(decoded)
            or bool(_JSX_EXPR_UI_OP_RE.search(local_prefix))
            or local_suffix.startswith(("?", ":"))
            or _JS_HUMAN_CTX_RE.search(local_prefix)
            or stripped_expr == raw
        )
        if not is_branch:
            continue

        line_no = full_content.count("\n", 0, abs_s) + 1
        entries.append(
            {
                "file": rel_file,
                "mode": "ui_text",
                "format": "js_code",
                "quote": raw[0],
                "token_kind": "string",
                "start": abs_s,
                "end": abs_e,
                "raw_token": raw,
                "context": f"{context_label} em {rel_file}:{line_no}",
                "source_text": decoded,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(decoded)),
                "html_tags": dict(extract_html_tags(decoded)),
            }
        )


def extract_css_content_entries(
    css_text: str,
    rel_file: str,
    entries: list[dict[str, Any]],
    base_offset: int = 0,
) -> None:
    """Extract human-facing CSS `content: "..."` pseudo-element strings while skipping icons & comments."""
    comment_spans = [m.span() for m in _CSS_COMMENT_RE.finditer(css_text)]

    def _in_comment(pos: int) -> bool:
        return any(cs <= pos < ce for cs, ce in comment_spans)

    for m in _CSS_CONTENT_PROP_RE.finditer(css_text):
        if _in_comment(m.start()):
            continue
        quote = m.group(1)
        raw_val = m.group(2)
        if _CSS_ICON_ESCAPE_RE.match(raw_val.strip()):
            continue
        decoded = _decode_js_string(f"{quote}{raw_val}{quote}")
        if not is_translatable_human_text(decoded):
            continue

        val_start, val_end = m.span(2)
        abs_s = base_offset + val_start
        abs_e = base_offset + val_end
        entries.append(
            {
                "file": rel_file,
                "mode": "ui_text",
                "format": "css_content",
                "quote": quote,
                "raw_inner": raw_val,
                "start": abs_s,
                "end": abs_e,
                "context": f"CSS content em {rel_file}",
                "source_text": decoded,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(decoded)),
                "html_tags": dict(extract_html_tags(decoded)),
            }
        )



# ---------------------------------------------------------------------------
# 7. Qt Designer .ui XML extractor (Desktop C++ / PyQt / PySide)
# ---------------------------------------------------------------------------

_QT_STRING_TAG_RE = re.compile(
    r"<string(?P<attrs>\s[^<>]*)?>(?P<val>.*?)</string>",
    re.DOTALL | re.IGNORECASE,
)
_QT_NOTR_RE = re.compile(r"""\bnotr\s*=\s*(["'])true\1""", re.IGNORECASE)
_QT_PROP_NAME_RE = re.compile(r"""<property\b[^<>]*\bname\s*=\s*(["'])([^"']+)\1""", re.IGNORECASE)
_QT_SHORTCUT_VALUE_RE = re.compile(
    r"^(?:(?:Ctrl|Alt|Shift|Meta|Cmd)\+)+[A-Za-z0-9_+-]+$|^F(?:[1-9]|1[0-2])$",
    re.IGNORECASE,
)
_QT_SKIP_PROPERTIES = {
    "stylesheet",
    "shortcut",
    "objectname",
    "icon",
    "pixmap",
    "url",
    "windowfilepath",
    "inputmask",
}


def extract_qt_ui_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract translatable <string>...</string> nodes from Qt Designer .ui XML files."""
    if not re.search(r"<ui\b", content[:800], re.IGNORECASE):
        return
    try:
        ET.fromstring(content)
    except ET.ParseError:
        return

    for m in _QT_STRING_TAG_RE.finditer(content):
        attrs = m.group("attrs") or ""
        if _QT_NOTR_RE.search(attrs):
            continue

        # Check enclosing <property name="..."> within preceding 300 chars
        lookback = content[max(0, m.start() - 300) : m.start()]
        prop_matches = list(_QT_PROP_NAME_RE.finditer(lookback))
        prop_name = prop_matches[-1].group(2) if prop_matches else ""
        if prop_name.lower() in _QT_SKIP_PROPERTIES:
            continue

        raw_inner = m.group("val")
        if not raw_inner or not raw_inner.strip():
            continue
        decoded = xml_unescape(raw_inner, {"&apos;": "'", "&quot;": '"'})
        if _QT_SHORTCUT_VALUE_RE.match(decoded.strip()):
            continue
        # Strip mnemonic '&' (e.g. '&File' -> 'File') only for human-text check
        probe = re.sub(r"&([A-Za-zÀ-ÿ])", r"\1", decoded)
        if not is_translatable_human_text(probe):
            continue

        val_start, val_end = m.span("val")
        ctx = f"Qt .ui property='{prop_name}'" if prop_name else f"Qt .ui <string> em {rel_file}"
        entries.append(
            {
                "file": rel_file,
                "mode": "ui_text",
                "format": "qt_ui",
                "raw_inner": raw_inner,
                "start": val_start,
                "end": val_end,
                "context": ctx,
                "source_text": decoded,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(decoded)),
                "html_tags": dict(extract_html_tags(decoded)),
            }
        )


# ---------------------------------------------------------------------------
# 8. .NET / C# .resx XML resource extractor (WinForms / WPF / MAUI / Blazor)
# ---------------------------------------------------------------------------

_RESX_DATA_RE = re.compile(
    r"<data\b(?P<attrs>[^<>]*?)>(?P<body>.*?)</data>",
    re.DOTALL | re.IGNORECASE,
)
_RESX_VALUE_RE = re.compile(
    r"<value(?:\s[^<>]*)?>(?P<val>.*?)</value>",
    re.DOTALL | re.IGNORECASE,
)
_RESX_COMMENT_RE = re.compile(
    r"<comment(?:\s[^<>]*)?>(?P<cmt>.*?)</comment>",
    re.DOTALL | re.IGNORECASE,
)
_XML_ATTR_RE = re.compile(r"""\b([A-Za-z_][A-Za-z0-9_.:-]*)\s*=\s*(["'])([^"']*)\2""")
_RESX_SKIP_KEY_SUFFIXES = (
    ".Name",
    ".Type",
    ".Parent",
    ".ZOrder",
    ".LayoutSettings",
    ".ImageStream",
)


def extract_resx_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
) -> None:
    """Extract human string <data><value>...</value></data> nodes from .NET .resx XML files."""
    try:
        ET.fromstring(content)
    except ET.ParseError:
        return

    for m in _RESX_DATA_RE.finditer(content):
        attrs_raw = m.group("attrs")
        attr_map = {am.group(1).lower(): am.group(3) for am in _XML_ATTR_RE.finditer(attrs_raw)}
        key_name = attr_map.get("name", "")
        if not key_name:
            continue
        if "mimetype" in attr_map:
            continue
        if "type" in attr_map and "system.string" not in attr_map["type"].lower():
            continue
        if key_name.startswith(">>"):
            continue
        if key_name.startswith("$this.") and not key_name.endswith((".Text", ".Title", ".ToolTip")):
            continue
        if key_name.endswith(_RESX_SKIP_KEY_SUFFIXES):
            continue

        body = m.group("body")
        vm = _RESX_VALUE_RE.search(body)
        if not vm:
            continue
        raw_inner = vm.group("val")
        if not raw_inner or not raw_inner.strip():
            continue
        decoded = xml_unescape(raw_inner, {"&apos;": "'", "&quot;": '"'})
        if not is_translatable_human_text(decoded):
            continue

        cm = _RESX_COMMENT_RE.search(body)
        cmt_txt = xml_unescape(cm.group("cmt").strip()) if cm and cm.group("cmt").strip() else ""
        ctx = f".resx '{key_name}' ({cmt_txt})" if cmt_txt else f".resx '{key_name}'"

        abs_s = m.start("body") + vm.start("val")
        abs_e = m.start("body") + vm.end("val")
        entries.append(
            {
                "file": rel_file,
                "mode": "i18n",
                "format": "resx",
                "raw_inner": raw_inner,
                "resx_key": key_name,
                "start": abs_s,
                "end": abs_e,
                "context": ctx,
                "source_text": decoded,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(decoded)),
                "html_tags": dict(extract_html_tags(decoded)),
            }
        )


# ---------------------------------------------------------------------------
# 9. Rust UI & CLI lexical extractor (egui / iced / tauri / clap / thiserror)
# ---------------------------------------------------------------------------

_RUST_EXCLUDED_PREFIX_RE = re.compile(
    r"(?:include_str!|include_bytes!|env!|option_env!|concat!|cfg!|asm!|format_args!"
    r"|Regex::new|RegexBuilder::new|RegexSet::new)\s*\(\s*$"
    r"|#\[\s*(?:serde|cfg|derive|allow|warn|deny|repr|link)\b[^\]]*$"
    r"|\bextern\s+$"
    r"|\b(?:long|short|name|id|value_name|env|default_value|default_value_t|alias)\s*=\s*$"
    r"|(?:MenuItem::with_id|Submenu::with_id|CustomMenuItem::new)\s*\(\s*$"
    r"|\.(?:starts_with|ends_with|contains|find|trim_start_matches|trim_end_matches)\s*\(\s*$"
    r"|(?:==|!=)\s*$"
)

_RUST_UI_CTX_RE = re.compile(
    r"\bui\s*\.\s*(?:heading|label|button|small_button|selectable_label|hyperlink_to|collapsing|menu_button)\s*\(\s*$"
    r"|\bui\s*\.\s*(?:checkbox|radio_value|selectable_value)\s*\([^()\n]*,\s*$"
    r"|\.\s*(?:on_hover_text|hint_text|title|window_title|with_title|placeholder|tooltip|label|caption|set_title|set_description)\s*\(\s*$"
    r"|(?:MenuItem::with_id|Submenu::with_id|CustomMenuItem::new)\s*\([^,\n]+,\s*$"
    r"|\bSubmenu::new\s*\(\s*$"
)

_RUST_CLI_CTX_RE = re.compile(
    r"\b(?:help|long_help|about|long_about|after_help|before_help)\s*=\s*$"
    r"|\.\s*(?:about|long_about|help|long_help|after_help|before_help)\s*\(\s*$"
    r"|#\[\s*error\s*\(\s*$"
    r"|\b(?:println|eprintln|bail|anyhow|eyre)!\s*\(\s*$"
)


def _decode_rust_normal_string(inner: str) -> tuple[str | None, bool]:
    """Decode a normal Rust string body (without outer quotes). Returns (decoded, has_binary_escape)."""
    out: list[str] = []
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            return None, True
        nxt = inner[i + 1]
        if nxt == "n":
            out.append("\n")
            i += 2
        elif nxt == "r":
            out.append("\r")
            i += 2
        elif nxt == "t":
            out.append("\t")
            i += 2
        elif nxt == "\\":
            out.append("\\")
            i += 2
        elif nxt == '"':
            out.append('"')
            i += 2
        elif nxt == "'":
            out.append("'")
            i += 2
        elif nxt == "0":
            return None, True
        elif nxt in ("x", "u"):
            # Skip binary/ANSI hex or explicit unicode codepoint escapes to preserve exact bytes
            return None, True
        elif nxt == "\n":
            # Rust string line-continuation backslash: skips newline and leading whitespace
            i += 2
            while i < n and inner[i] in " \t\r\n":
                i += 1
        else:
            out.append(nxt)
            i += 2
    return "".join(out), False


def scan_rust_tokens(
    content: str,
    strict: bool = False,
) -> list[tuple[str, int, int, str, str, int]]:
    """
    Tokenize Rust string literals safely while skipping comments (including nested /* ... */),
    lifetimes ('a, 'static), char literals ('x', '{', '\\''), raw identifiers (r#type), and byte/C strings.
    Returns tuples of (kind, start, end, raw_token, decoded_value, raw_hashes).
    """
    tokens: list[tuple[str, int, int, str, str, int]] = []
    n = len(content)
    i = 0
    delim_stack: list[str] = []
    match_open = {")": "(", "]": "[", "}": "{"}

    while i < n:
        # 1. Line comment
        if content.startswith("//", i):
            nl = content.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue

        # 2. Nested block comment /* ... /* ... */ ... */
        if content.startswith("/*", i):
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if content.startswith("/*", j):
                    depth += 1
                    j += 2
                elif content.startswith("*/", j):
                    depth -= 1
                    j += 2
                else:
                    j += 1
            if strict and depth != 0:
                raise ValueError("Comentário de bloco Rust não fechado")
            i = j
            continue

        ch = content[i]

        # 3. Byte / C raw strings: br#"..."# or cr#"..."#
        if content[i : i + 2] in ("br", "cr") and (i == 0 or not (content[i - 1].isalnum() or content[i - 1] == "_")):
            k = i + 2
            while k < n and content[k] == "#":
                k += 1
            if k < n and content[k] == '"':
                hashes = k - (i + 2)
                close_seq = '"' + ("#" * hashes)
                end_pos = content.find(close_seq, k + 1)
                if end_pos == -1:
                    if strict:
                        raise ValueError("Raw byte/c-string Rust não fechada")
                    return tokens
                i = end_pos + len(close_seq)
                continue

        # 4. Byte / C normal strings or byte char: b"...", c"...", b'...'
        if ch in ("b", "c") and (i == 0 or not (content[i - 1].isalnum() or content[i - 1] == "_")):
            if i + 1 < n and content[i + 1] == '"':
                j = i + 2
                closed = False
                while j < n:
                    if content[j] == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if content[j] == '"':
                        j += 1
                        closed = True
                        break
                    j += 1
                if strict and not closed:
                    raise ValueError("Byte/C string Rust não fechada")
                i = j
                continue
            if ch == "b" and i + 1 < n and content[i + 1] == "'":
                j = i + 2
                if j < n and content[j] == "\\":
                    j += 2
                    while j < n and content[j] != "'":
                        j += 1
                    i = j + 1 if j < n else n
                else:
                    i = min(n, j + 2)
                continue

        # 5. Raw string literal: r"..." or r#"..."# (must be followed by #* + '"', not r#ident!)
        if ch == "r" and (i == 0 or not (content[i - 1].isalnum() or content[i - 1] == "_")):
            k = i + 1
            while k < n and content[k] == "#":
                k += 1
            if k < n and content[k] == '"':
                hashes = k - (i + 1)
                close_seq = '"' + ("#" * hashes)
                end_pos = content.find(close_seq, k + 1)
                if end_pos == -1:
                    if strict:
                        raise ValueError("Raw string Rust não fechada")
                    return tokens
                tok_end = end_pos + len(close_seq)
                raw_tok = content[i:tok_end]
                inner_val = content[k + 1 : end_pos]
                tokens.append(("raw_string", i, tok_end, raw_tok, inner_val, hashes))
                i = tok_end
                continue
            if k > i + 1 and k < n and (content[k].isalpha() or content[k] == "_"):
                # Raw identifier like r#type
                j = k + 1
                while j < n and (content[j].isalnum() or content[j] == "_"):
                    j += 1
                i = j
                continue

        # 6. Normal string literal: "..."
        if ch == '"':
            j = i + 1
            closed = False
            while j < n:
                if content[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if content[j] == '"':
                    closed = True
                    break
                j += 1
            if not closed:
                if strict:
                    raise ValueError("String Rust não fechada")
                return tokens
            tok_end = j + 1
            raw_tok = content[i:tok_end]
            inner_raw = content[i + 1 : j]
            decoded, has_bin = _decode_rust_normal_string(inner_raw)
            if not has_bin and decoded is not None:
                tokens.append(("string", i, tok_end, raw_tok, decoded, 0))
            i = tok_end
            continue

        # 7. Char literal ('x', '{', '\'') vs Lifetime ('a, 'static, '_)
        if ch == "'":
            if i + 1 < n and content[i + 1] == "\\":
                j = i + 2
                while j < n and content[j] not in ("'", "\n"):
                    j += 1
                if strict and (j >= n or content[j] != "'"):
                    raise ValueError("Char literal escapado Rust inválido")
                i = j + 1 if j < n else n
                continue
            if i + 2 < n and content[i + 2] == "'" and content[i + 1] not in ("'", "\n", "\r"):
                i += 3
                continue
            # Lifetime / loop label
            j = i + 1
            if j < n and content.startswith("r#", j):
                j += 2
            while j < n and (content[j].isalnum() or content[j] == "_"):
                j += 1
            i = j if j > i + 1 else i + 1
            continue

        # 8. Delimiter balance tracking for verify_rust_syntax
        if ch in "([{":
            delim_stack.append(ch)
            i += 1
            continue
        if ch in ")]}":
            if strict:
                if not delim_stack or delim_stack[-1] != match_open[ch]:
                    raise ValueError(f"Delimitador Rust desbalanceado: {ch!r}")
                delim_stack.pop()
            elif delim_stack and delim_stack[-1] == match_open[ch]:
                delim_stack.pop()
            i += 1
            continue

        # 9. Identifier step
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (content[j].isalnum() or content[j] == "_"):
                j += 1
            i = j
            continue

        i += 1

    if strict and delim_stack:
        raise ValueError(f"Delimitadores Rust não fechados: {delim_stack!r}")
    return tokens


def verify_rust_syntax(content: str) -> None:
    """Verify lexical & delimiter integrity of a Rust source file (raises ValueError on corruption)."""
    scan_rust_tokens(content, strict=True)


def extract_rust_entries(
    content: str,
    rel_file: str,
    entries: list[dict[str, Any]],
    include_cli_code: bool = False,
    is_test_file: bool = False,
) -> None:
    """Extract safe UI (egui/iced/tauri) and CLI (clap/thiserror/println!) strings from Rust .rs files."""
    tokens = scan_rust_tokens(content, strict=False)
    for kind, start, end, raw_tok, val, raw_hashes in tokens:
        if not is_translatable_human_text(val):
            continue

        prefix = content[max(0, start - 180) : start]
        suffix = content[end : min(len(content), end + 40)].lstrip()

        # Never touch match arms (`"cmd" =>`), comparisons, serde/cfg attributes, or technical macros
        if suffix.startswith(("=>", "==", "!=")):
            continue
        if _RUST_EXCLUDED_PREFIX_RE.search(prefix):
            continue

        is_ui = bool(_RUST_UI_CTX_RE.search(prefix))
        is_cli = bool(_RUST_CLI_CTX_RE.search(prefix)) or (include_cli_code and has_cjk(val))

        if not is_ui and not (include_cli_code and is_cli):
            continue

        line_no = content.count("\n", 0, start) + 1
        entry_mode = "ui_text" if is_ui else ("rust_test" if is_test_file else "rust_code")
        entries.append(
            {
                "file": rel_file,
                "mode": entry_mode,
                "format": "rust_literal",
                "rust_kind": kind,
                "raw_hashes": raw_hashes,
                "raw_token": raw_tok,
                "start": start,
                "end": end,
                "is_test": is_test_file,
                "context": f"Rust {'UI' if is_ui else 'CLI'} em {rel_file}:{line_no}",
                "source_text": val,
                "translated_text": "",
                "skip": False,
                "placeholders": dict(extract_placeholders(val)),
                "html_tags": dict(extract_html_tags(val)),
            }
        )
