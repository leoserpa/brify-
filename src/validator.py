#!/usr/bin/env python3
"""
Agente Auditor de Segurança e Qualidade — src/validator.py

Valida 100% da fila de tradução antes que qualquer alteração possa ser aplicada:
  - Placeholders exatos ({name}, {{count}}, %s, %d, $1, ${var})
  - Tags HTML e código inline (`...`) intactos
  - Ausência de caracteres CJK residuais
  - Segurança estrutural para HTML/JSX, XML, YAML, .properties, JS/TS e Python AST
  - Conformidade com glossário do_not_translate
  - Alerta de comprimento visual em botões/labels curtos (evita quebrar layout)
Emite certificado criptográfico (work/validation_report.json) vinculado ao SHA-256 da fila.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import (  # noqa: E402
    CJK_RE,
    extract_html_code_spans,
    extract_html_tags,
    extract_inline_code,
    extract_placeholders,
    has_cjk,
    load_json,
    safe_resolve_under,
    save_json,
    sha256_file,
)
from src.extractors import extract_go_fmt_verbs  # noqa: E402

RAW_AMP_RE = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)")
COMPACT_UI_TAGS = {"button", "a", "th", "option", "tab", "label"}


def _compile_dnt_patterns(
    dnt_terms: list[str],
) -> list[tuple[str, re.Pattern[str], re.Pattern[str]]]:
    compiled: list[tuple[str, re.Pattern[str], re.Pattern[str]]] = []
    for term in dnt_terms:
        src_pat = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        # Allow natural plural inflection (e.g., Token -> Tokens, URL -> URLs, ID -> IDs)
        dst_pat = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(term)}(?:e?s)?(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        compiled.append((term, src_pat, dst_pat))
    return compiled


def _find_missing_dnt_terms(
    source: str,
    translated: str,
    compiled_dnt: list[tuple[str, re.Pattern[str], re.Pattern[str]]],
) -> list[str]:
    missing: list[str] = []
    for term, src_pat, dst_pat in compiled_dnt:
        if src_pat.search(source) and not dst_pat.search(translated):
            missing.append(term)
    return missing


def _effective_visual_width(text: str) -> float:
    """Estimate visual width accounting for CJK characters being ~2.8x wider/denser than Latin chars."""
    cjk_chars = len(CJK_RE.findall(text))
    other_chars = len(text) - cjk_chars
    return (cjk_chars * 2.8) + other_chars


def _is_compact_ui_element(entry: dict[str, Any]) -> bool:
    tag = str(entry.get("tag", "")).lower()
    ctx = str(entry.get("context", "")).lower()
    if tag in COMPACT_UI_TAGS:
        return True
    if any(word in ctx for word in ("button", "tab", "menu", "nav")):
        return True
    return len(entry.get("source_text", "")) <= 16


def validate_queue(
    queue_path: Path,
    glossary_path: Path,
    report_path: Path,
    strict_glossary: bool = False,
) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")

    queue = load_json(queue_path)
    glossary = load_json(glossary_path) if glossary_path.is_file() else {}
    dnt_terms: list[str] = glossary.get("do_not_translate", [])
    compiled_dnt = _compile_dnt_patterns(dnt_terms)

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    entries: list[dict[str, Any]] = queue.get("entries", [])
    project_root = Path(queue.get("project_root", ""))
    files_meta: dict[str, dict[str, Any]] = queue.get("files", {})

    # 1. Verify target files are strictly inside project_root and have not changed since scanning
    for rel_file, meta in files_meta.items():
        try:
            full_path = safe_resolve_under(project_root, rel_file)
        except ValueError as exc:
            errors.append(
                {
                    "id": "SECURITY",
                    "file": rel_file,
                    "rule": "path_traversal_blocked",
                    "message": str(exc),
                }
            )
            continue
        if not full_path.is_file():
            errors.append(
                {
                    "id": "FILE",
                    "file": rel_file,
                    "rule": "file_missing",
                    "message": f"Arquivo original não encontrado: {rel_file}",
                }
            )
            continue
        current_hash = sha256_file(full_path)
        if current_hash != meta.get("sha256"):
            errors.append(
                {
                    "id": "FILE",
                    "file": rel_file,
                    "rule": "file_modified_since_scan",
                    "message": (
                        f"O arquivo '{rel_file}' foi modificado após o scan. "
                        "Execute o scanner.py novamente para evitar desalinhamento."
                    ),
                }
            )

    translated_count = 0
    skipped_count = 0

    for entry in entries:
        eid = entry.get("id", "?")
        rel_file = entry.get("file", "?")
        fmt = entry.get("format", "")
        src = entry.get("source_text", "")
        dst = entry.get("translated_text", "")

        if entry.get("skip") is True:
            skipped_count += 1
            continue

        # 2. Completeness check
        if not isinstance(dst, str) or not dst.strip():
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "empty_translation",
                    "message": f"Tradução vazia para o texto: {src!r}",
                }
            )
            continue

        translated_count += 1

        # 3. Exact placeholder preservation
        src_ph = extract_placeholders(src)
        dst_ph = extract_placeholders(dst)
        if src_ph != dst_ph:
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "placeholder_mismatch",
                    "message": (
                        f"Placeholders divergentes! Esperado={dict(src_ph)}, Obtido={dict(dst_ph)} "
                        f"| Origem={src!r} -> Tradução={dst!r}"
                    ),
                }
            )

        # 4. Exact HTML/XML tag preservation
        src_tags = extract_html_tags(src)
        dst_tags = extract_html_tags(dst)
        if src_tags != dst_tags:
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "html_tag_mismatch",
                    "message": (
                        f"Tags HTML divergentes! Esperado={dict(src_tags)}, Obtido={dict(dst_tags)} "
                        f"| Origem={src!r} -> Tradução={dst!r}"
                    ),
                }
            )

        # 4b. Exact <code>...</code> inner code preservation inside stitched HTML
        src_hcode = extract_html_code_spans(src)
        dst_hcode = extract_html_code_spans(dst)
        if src_hcode != dst_hcode:
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "html_code_span_mismatch",
                    "message": (
                        f"Conteúdo de <code>...</code> alterado! "
                        f"Esperado={dict(src_hcode)}, Obtido={dict(dst_hcode)}"
                    ),
                }
            )

        # 5. Exact inline markdown code preservation
        src_code = extract_inline_code(src)
        dst_code = extract_inline_code(dst)
        if src_code != dst_code:
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "inline_code_mismatch",
                    "message": (
                        f"Código inline (`...`) alterado! Esperado={dict(src_code)}, Obtido={dict(dst_code)}"
                    ),
                }
            )

        # 6. Residual CJK check
        if has_cjk(src) and has_cjk(dst):
            errors.append(
                {
                    "id": eid,
                    "file": rel_file,
                    "rule": "residual_cjk",
                    "message": f"Ainda há caracteres CJK sem traduzir em: {dst!r}",
                }
            )

        # 7. Format-specific structural safety
        if fmt == "markup_text":
            for ch in ("<", ">", "{", "}"):
                if dst.count(ch) != src.count(ch):
                    errors.append(
                        {
                            "id": eid,
                            "file": rel_file,
                            "rule": "unsafe_markup_char",
                            "message": (
                                f"Caractere estrutural '{ch}' alterado em texto de UI "
                                f"(origem={src.count(ch)}, tradução={dst.count(ch)}): {dst!r}"
                            ),
                        }
                    )
        elif fmt == "go_literal":
            src_verbs = extract_go_fmt_verbs(src)
            dst_verbs = extract_go_fmt_verbs(dst)
            if src_verbs != dst_verbs:
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "go_fmt_verb_mismatch",
                        "message": (
                            f"Verbos Go fmt divergentes em ordem/quantidade! "
                            f"Esperado={src_verbs}, Obtido={dst_verbs} | Origem={src!r} -> Tradução={dst!r}"
                        ),
                    }
                )
            if entry.get("quote") == "`" and "`" in dst:
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "unsafe_go_raw_backtick",
                        "message": f"Raw string Go (`...`) não pode conter crase interna: {dst!r}",
                    }
                )
        elif fmt == "rust_literal":
            if entry.get("rust_kind") == "raw_string":
                close_seq = '"' + ("#" * int(entry.get("raw_hashes", 0)))
                if close_seq in dst:
                    errors.append(
                        {
                            "id": eid,
                            "file": rel_file,
                            "rule": "rust_raw_delimiter_collision",
                            "message": (
                                f"Raw string Rust não pode conter seu delimitador de fechamento "
                                f"({close_seq!r}): {dst!r}"
                            ),
                        }
                    )
        elif fmt in {"markup_attr", "yaml", "properties", "shell", "markdown", "css_content"}:
            if "\n" in dst or "\r" in dst:
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "newline_forbidden",
                        "message": f"Quebra de linha proibida em formato {fmt}: {dst!r}",
                    }
                )
        elif fmt == "android_xml":
            if "<" in dst and "<" not in src:
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "unsafe_xml_char",
                        "message": f"Caractere '<' não escapado em strings.xml: {dst!r}",
                    }
                )
            if RAW_AMP_RE.search(dst) and not RAW_AMP_RE.search(src):
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "unsafe_xml_amp",
                        "message": f"Caractere '&' deve ser escapado como '&amp;' em strings.xml: {dst!r}",
                    }
                )

        # 7b. Functional string guardrails
        if entry.get("needs_review"):
            reason = entry.get("review_reason", "functional_string")
            if reason == "single_rune_repeat_invariant" and len(dst) != len(src):
                errors.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "rune_length_invariant_broken",
                        "message": (
                            f"String usada em Repeat mudou de tamanho em runas "
                            f"(origem={len(src)}, tradução={len(dst)}): {src!r} -> {dst!r}"
                        ),
                    }
                )
            else:
                warnings.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "functional_string_needs_review",
                        "message": (
                            f"String funcional traduzida ({reason}); confirme compatibilidade em runtime: "
                            f"{src!r} -> {dst!r}"
                        ),
                    }
                )

        # 8. Glossary Do-Not-Translate check
        missing_dnt = _find_missing_dnt_terms(src, dst, compiled_dnt)
        if missing_dnt:
            issue = {
                "id": eid,
                "file": rel_file,
                "rule": "glossary_dnt_translated",
                "message": (
                    f"Termo(s) do glossário 'do_not_translate' alterados/removidos: {missing_dnt} "
                    f"| Origem={src!r} -> Tradução={dst!r}"
                ),
            }
            if strict_glossary:
                errors.append(issue)
            else:
                warnings.append(issue)

        # 9. Button / compact UI layout overflow warning
        if _is_compact_ui_element(entry):
            src_width = max(4.0, _effective_visual_width(src.strip()))
            dst_width = float(len(dst.strip()))
            if dst_width > 24 and dst_width > (src_width * 2.5):
                warnings.append(
                    {
                        "id": eid,
                        "file": rel_file,
                        "rule": "ui_length_overflow",
                        "message": (
                            f"Tradução muito longa para elemento curto de UI ({len(dst.strip())} chars vs "
                            f"largura base {src_width:.1f}): {src!r} -> {dst!r}"
                        ),
                    }
                )

    # 10. Check HTML files for narrow fixed-width CSS grid columns that may overlap translated labels
    narrow_grid_re = re.compile(r"grid-template-columns\s*:\s*(\d+)px\s+1fr", re.IGNORECASE)
    for rel_file, meta in files_meta.items():
        if meta.get("format") != "markup" or not rel_file.lower().endswith((".html", ".htm")):
            continue
        try:
            full_path = safe_resolve_under(project_root, rel_file)
        except ValueError:
            continue
        if not full_path.is_file():
            continue
        html_raw = full_path.read_text(encoding="utf-8", errors="ignore")
        for m in narrow_grid_re.finditer(html_raw):
            px = int(m.group(1))
            if px < 60:
                warnings.append(
                    {
                        "id": "LAYOUT",
                        "file": rel_file,
                        "rule": "narrow_fixed_grid_column",
                        "message": (
                            f"CSS 'grid-template-columns: {px}px 1fr' pode causar sobreposição de rótulos "
                            f"em PT-BR; considere usar 'minmax({px}px, max-content) 1fr'."
                        ),
                    }
                )

    report = {
        "passed": len(errors) == 0,
        "queue_path": str(queue_path.resolve()),
        "queue_sha256": sha256_file(queue_path),
        "total_entries": len(entries),
        "translated_entries": translated_count,
        "skipped_entries": skipped_count,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
    }
    save_json(report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validador rigoroso (guardrails) para a fila de tradução PT-BR."
    )
    parser.add_argument(
        "--queue",
        type=Path,
        default=ROOT_DIR / "work" / "translation_queue.json",
        help="Caminho da fila de tradução",
    )
    parser.add_argument(
        "--glossary",
        type=Path,
        default=ROOT_DIR / "config" / "glossary_pt_br.json",
        help="Caminho do glossário PT-BR",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT_DIR / "work" / "validation_report.json",
        help="Arquivo de saída do relatório/certificado de validação",
    )
    parser.add_argument(
        "--strict-glossary",
        action="store_true",
        help="Trata violações de 'do_not_translate' como ERRO bloqueante",
    )
    args = parser.parse_args()

    report = validate_queue(
        args.queue,
        args.glossary,
        args.report,
        strict_glossary=args.strict_glossary,
    )

    status = "APROVADO" if report["passed"] else "REPROVADO"
    print(f"[AUDITOR QA] Status: {status}")
    print(
        f"[AUDITOR QA] Entradas: {report['total_entries']} | "
        f"Traduzidas: {report['translated_entries']} | "
        f"Puladas: {report['skipped_entries']} | "
        f"Erros: {report['error_count']} | Avisos: {report['warning_count']}"
    )

    if report["errors"]:
        print("\n--- ERROS BLOQUEANTES ---")
        for err in report["errors"][:30]:
            print(f"  [{err['id']}] ({err['file']}) [{err['rule']}] {err['message']}")
        if len(report["errors"]) > 30:
            print(f"  ... e mais {len(report['errors']) - 30} erro(s). Veja {args.report}")

    if report["warnings"]:
        print("\n--- AVISOS (GLOSSÁRIO / LAYOUT) ---")
        for warn in report["warnings"][:20]:
            print(f"  [{warn['id']}] ({warn['file']}) [{warn['rule']}] {warn['message']}")
        if len(report["warnings"]) > 20:
            print(f"  ... e mais {len(report['warnings']) - 20} aviso(s). Veja {args.report}")

    print(f"[AUDITOR QA] Relatório salvo em: {args.report}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
