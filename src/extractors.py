"""Extratores léxicos puros (stdlib Python) para código JS/TS, Go, Markdown, Shell e locales.

Mantém 100% de aderência à ADR-004 (zero dependências externas) e inclui
detecção automática de strings funcionais (`needs_review`) para proteger
regexes, comparações em runtime, chaves de mapa e invariantes de runa.
"""

from __future__ import annotations

import re
from typing import Any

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
                            while j < n and text[j] != eq:
                                if text[j] == "\\":
                                    j += 2
                                else:
                                    j += 1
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

