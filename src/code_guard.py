#!/usr/bin/env python3
"""
Agente 05 — Revisor Matemático de Integridade de Código (src/code_guard.py)

Audita os arquivos aplicados comparando-os diretamente com o backup original byte a byte
para PROVAR matematicamente que NENHUMA linha/byte de código, lógica, chave ou estrutura
foi alterada fora das strings de interface aprovadas.

Provas executadas por formato:
  - JSON (.json): Isomorfismo total de schema (chaves, tipos, tamanhos de lista e valores
    não traduzidos 100% idênticos).
  - Python (.py): Isomorfismo de AST exato por posição de nó (ast.dump idêntico mascarando
    apenas os nós AST exatos dos spans UI aprovados) + prova de esqueleto byte a byte.
  - HTML/JSX/TSX/Vue/Svelte/XML/PO/JS-TS locale/YAML/.properties:
    Prova de esqueleto byte a byte — tudo fora dos intervalos [start:end] traduzidos
    deve ser 100% IDÊNTICO ao arquivo original (0 bytes alterados fora das traduções).
"""

from __future__ import annotations

import argparse
import ast
import copy
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.applier import (  # noqa: E402
    format_span_replacement,
    rollback_backup,
)
from src.common import load_json, safe_resolve_under, save_json  # noqa: E402
from src.extractors import verify_go_syntax, verify_rust_syntax  # noqa: E402
from src.scanner import _line_col_to_char_offset  # noqa: E402


def _compute_expected_and_spans(
    original: str,
    entries: list[dict[str, Any]],
    file_format: str,
) -> tuple[str, set[tuple[int, int]], set[tuple[int, int]]]:
    """
    Build the exact expected translated content and return both original spans
    and shifted new spans for exact AST node masking.
    """
    active = sorted(
        [e for e in entries if not e.get("skip")],
        key=lambda e: (e["start"], e["end"]),
    )

    expected_parts: list[str] = []
    orig_spans: set[tuple[int, int]] = set()
    new_spans: set[tuple[int, int]] = set()
    cursor = 0
    new_cursor = 0

    for entry in active:
        start = entry["start"]
        end = entry["end"]
        prefix = original[cursor:start]
        expected_parts.append(prefix)
        new_cursor += len(prefix)

        rep = format_span_replacement(entry, file_format=file_format)

        expected_parts.append(rep)
        orig_spans.add((start, end))
        new_spans.add((new_cursor, new_cursor + len(rep)))
        new_cursor += len(rep)
        cursor = end

    expected_parts.append(original[cursor:])
    return "".join(expected_parts), orig_spans, new_spans


def _check_json_isomorphism(
    orig_text: str,
    curr_text: str,
    entries: list[dict[str, Any]],
) -> list[str]:
    violations: list[str] = []
    try:
        orig_data = json.loads(orig_text)
        curr_data = json.loads(curr_text)
    except json.JSONDecodeError as exc:
        return [f"JSON inválido após aplicação: {exc}"]

    allowed_paths = {
        tuple(e["key_path"]): e["translated_text"]
        for e in entries
        if not e.get("skip")
    }

    def _walk(a: Any, b: Any, path: tuple[Any, ...]) -> None:
        if type(a) is not type(b):
            violations.append(f"Tipo alterado na chave {list(path)}: {type(a).__name__} -> {type(b).__name__}")
            return
        if isinstance(a, dict):
            if list(a.keys()) != list(b.keys()):
                violations.append(
                    f"Chaves JSON alteradas em {list(path)}: {list(a.keys())} != {list(b.keys())}"
                )
                return
            for k in a:
                _walk(a[k], b[k], path + (k,))
        elif isinstance(a, list):
            if len(a) != len(b):
                violations.append(f"Tamanho de lista alterado em {list(path)}: {len(a)} != {len(b)}")
                return
            for idx, (va, vb) in enumerate(zip(a, b)):
                _walk(va, vb, path + (idx,))
        else:
            if path in allowed_paths:
                if b != allowed_paths[path]:
                    violations.append(
                        f"Valor traduzido divergente em {list(path)}: esperado {allowed_paths[path]!r}, obtido {b!r}"
                    )
            else:
                if a != b:
                    violations.append(
                        f"Valor NÃO autorizado alterado em {list(path)}: {a!r} -> {b!r}"
                    )

    _walk(orig_data, curr_data, ())
    return violations


def _normalize_python_ast_by_spans(
    source: str,
    allowed_spans: set[tuple[int, int]],
) -> tuple[str | None, str | None]:
    """Parse Python AST and mask ONLY Constant string nodes at the exact approved character spans."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return None, f"Erro de sintaxe Python: {exc}"

    line_offsets: list[int] = [0]
    for line in source.splitlines(keepends=True):
        line_offsets.append(line_offsets[-1] + len(line))

    class _MaskExactSpan(ast.NodeTransformer):
        def visit_Constant(self, node: ast.Constant) -> ast.AST:
            if (
                isinstance(node.value, str)
                and node.end_lineno is not None
                and node.end_col_offset is not None
            ):
                s = _line_col_to_char_offset(source, line_offsets, node.lineno, node.col_offset)
                e = _line_col_to_char_offset(source, line_offsets, node.end_lineno, node.end_col_offset)
                if (s, e) in allowed_spans:
                    return ast.copy_location(ast.Constant(value="__MASKED_UI_STR__"), node)
            return node

    masked = _MaskExactSpan().visit(copy.deepcopy(tree))
    return ast.dump(masked, include_attributes=False), None


def _check_python_ast_isomorphism(
    orig_text: str,
    curr_text: str,
    orig_spans: set[tuple[int, int]],
    new_spans: set[tuple[int, int]],
) -> list[str]:
    violations: list[str] = []
    dump_orig, err1 = _normalize_python_ast_by_spans(orig_text, orig_spans)
    dump_curr, err2 = _normalize_python_ast_by_spans(curr_text, new_spans)
    if err1:
        violations.append(f"Original: {err1}")
    if err2:
        violations.append(f"Atual: {err2}")
    if dump_orig is not None and dump_curr is not None and dump_orig != dump_curr:
        violations.append(
            "AST Python DIVERGENTE! Alguma estrutura lógica, função, variável ou string interna foi alterada!"
        )
    return violations


def audit_code_integrity(
    queue_path: Path,
    backups_root: Path,
    audit_report_path: Path | None = None,
    backup_id: str | None = None,
) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")

    candidates = sorted(
        [p for p in backups_root.iterdir() if p.is_dir() and (p / "manifest.json").is_file()]
    ) if backups_root.is_dir() else []
    if not candidates:
        raise FileNotFoundError(f"Nenhum backup encontrado em {backups_root} para auditoria.")

    backup_dir = safe_resolve_under(backups_root, backup_id) if backup_id else candidates[-1]
    manifest = load_json(backup_dir / "manifest.json")
    queue = load_json(queue_path)

    project_root = Path(manifest["project_root"]).resolve()
    files_meta: dict[str, dict[str, Any]] = queue.get("files", {})

    entries_by_source: dict[str, list[dict[str, Any]]] = {}
    for entry in queue.get("entries", []):
        if not entry.get("skip"):
            entries_by_source.setdefault(entry["file"], []).append(entry)

    file_results: list[dict[str, Any]] = []
    all_violations: list[dict[str, Any]] = []

    for item in manifest.get("modified_files", []):
        rel_path = item["rel_path"]
        backup_file = safe_resolve_under(backup_dir, item["backup_rel"])
        current_file = safe_resolve_under(project_root, rel_path)
        meta = files_meta.get(rel_path, {})
        fmt = meta.get("format", "unknown")
        file_entries = entries_by_source.get(rel_path, [])

        violations: list[str] = []
        proofs: list[str] = []

        if not current_file.is_file():
            violations.append(f"Arquivo desapareceu após aplicação: {rel_path}")
        else:
            orig_text = backup_file.read_text(encoding="utf-8")
            curr_text = current_file.read_text(encoding="utf-8")

            if fmt == "json":
                v = _check_json_isomorphism(orig_text, curr_text, file_entries)
                violations.extend(v)
                if not v:
                    proofs.append("json_schema_isomorphic_100pct")
            elif fmt in {
                "markup",
                "po",
                "android_xml",
                "qt_ui",
                "resx",
                "rust_literal",
                "js_locale",
                "js_code",
                "go_literal",
                "markdown",
                "shell",
                "yaml",
                "properties",
                "python_ast",
                "css",
            }:
                expected_text, orig_spans, new_spans = _compute_expected_and_spans(
                    orig_text, file_entries, file_format=fmt
                )
                if curr_text != expected_text:
                    violations.append(
                        f"ALTERAÇÃO FORA DOS SPANS DE UI DETECTADA em '{rel_path}'! "
                        "Um ou mais bytes fora das traduções aprovadas foram modificados."
                    )
                else:
                    proofs.append("non_translation_bytes_identical_100pct")

                if fmt == "python_ast":
                    pv = _check_python_ast_isomorphism(orig_text, curr_text, orig_spans, new_spans)
                    violations.extend(pv)
                    if not pv:
                        proofs.append("python_ast_isomorphic_100pct")
                elif fmt == "go_literal":
                    try:
                        verify_go_syntax(curr_text)
                        proofs.append("go_lexical_syntax_verified")
                    except ValueError as exc:
                        violations.append(f"Sintaxe Go inválida: {exc}")
                elif fmt == "rust_literal":
                    try:
                        verify_rust_syntax(curr_text)
                        proofs.append("rust_lexical_syntax_verified")
                    except ValueError as exc:
                        violations.append(f"Sintaxe Rust inválida: {exc}")
                elif fmt in {"android_xml", "qt_ui", "resx"}:
                    try:
                        ET.fromstring(curr_text)
                        proofs.append("xml_well_formed")
                    except ET.ParseError as exc:
                        violations.append(f"XML inválido: {exc}")
            else:
                violations.append(f"Formato desconhecido na auditoria: {fmt}")

        file_results.append(
            {
                "file": rel_path,
                "format": fmt,
                "entries_translated": len(file_entries),
                "passed": len(violations) == 0,
                "proofs": proofs,
                "violations": violations,
            }
        )
        for vmsg in violations:
            all_violations.append({"file": rel_path, "message": vmsg})

    created_meta_map = {
        m["rel_path"]: m for m in manifest.get("created_files_meta", [])
    }
    for rel_created in manifest.get("created_files", []):
        current_file = safe_resolve_under(project_root, rel_created)
        cmeta = created_meta_map.get(rel_created, {})
        source_rel = cmeta.get("source_rel")
        violations = []
        proofs = []
        if not current_file.is_file():
            violations.append(f"Arquivo criado não encontrado: {rel_created}")
        elif current_file.suffix.lower() == ".json":
            curr_text = current_file.read_text(encoding="utf-8")
            if source_rel:
                src_file = safe_resolve_under(project_root, source_rel)
                if src_file.is_file():
                    v = _check_json_isomorphism(
                        src_file.read_text(encoding="utf-8"),
                        curr_text,
                        entries_by_source.get(source_rel, []),
                    )
                    violations.extend(v)
                    if not v:
                        proofs.append("new_pt_br_json_schema_isomorphic_100pct")
                else:
                    violations.append(f"Arquivo fonte de idioma não encontrado: {source_rel}")
            else:
                try:
                    json.loads(curr_text)
                    proofs.append("new_pt_br_json_valid")
                except json.JSONDecodeError as exc:
                    violations.append(f"Novo arquivo JSON inválido ({rel_created}): {exc}")
        elif current_file.suffix.lower() == ".resx":
            curr_text = current_file.read_text(encoding="utf-8")
            try:
                ET.fromstring(curr_text)
                proofs.append("new_pt_br_resx_xml_well_formed")
            except ET.ParseError as exc:
                violations.append(f"Novo arquivo .resx XML inválido ({rel_created}): {exc}")
            if source_rel:
                src_file = safe_resolve_under(project_root, source_rel)
                if src_file.is_file():
                    exp_txt, _, _ = _compute_expected_and_spans(
                        src_file.read_text(encoding="utf-8"),
                        entries_by_source.get(source_rel, []),
                        file_format="resx",
                    )
                    if curr_text != exp_txt:
                        violations.append(
                            f"Alteração fora dos spans de tradução detectada em '{rel_created}'!"
                        )
                    else:
                        proofs.append("new_pt_br_non_translation_bytes_identical_100pct")
        else:
            proofs.append("new_locale_file_present")

        file_results.append(
            {
                "file": rel_created,
                "format": "created_locale",
                "entries_translated": 0,
                "passed": len(violations) == 0,
                "proofs": proofs,
                "violations": violations,
            }
        )
        for vmsg in violations:
            all_violations.append({"file": rel_created, "message": vmsg})

    report = {
        "passed": len(all_violations) == 0,
        "code_logic_altered": len(all_violations) > 0,
        "non_translation_bytes_changed": 0 if len(all_violations) == 0 else -1,
        "backup_id": manifest["timestamp"],
        "project_root": str(project_root),
        "files_audited": len(file_results),
        "violation_count": len(all_violations),
        "files": file_results,
        "violations": all_violations,
    }
    if audit_report_path is not None:
        save_json(audit_report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Revisor matemático de integridade: prova que ZERO linhas de código foram alteradas."
    )
    parser.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    parser.add_argument("--backups-dir", type=Path, default=ROOT_DIR / "work" / "backups")
    parser.add_argument("--backup-id", type=str, default=None)
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT_DIR / "work" / "integrity_audit.json",
        help="Laudo JSON de auditoria de integridade de código",
    )
    parser.add_argument(
        "--auto-rollback",
        action="store_true",
        help="Se detectar QUALQUER violação de código, executa rollback automático imediatamente",
    )
    args = parser.parse_args()

    report = audit_code_integrity(
        args.queue,
        args.backups_dir,
        args.report,
        backup_id=args.backup_id,
    )

    status = "APROVADO (0 BYTES DE CÓDIGO ALTERADOS)" if report["passed"] else "REPROVADO (VIOLAÇÃO DETECTADA!)"
    print(f"[REVISOR DE INTEGRIDADE] Status: {status}")
    print(
        f"[REVISOR DE INTEGRIDADE] Arquivos auditados: {report['files_audited']} | "
        f"Violações: {report['violation_count']} | Backup ref: {report['backup_id']}"
    )
    for f in report["files"]:
        mark = "OK" if f["passed"] else "FALHA"
        proofs = ", ".join(f["proofs"]) if f["proofs"] else "-"
        print(f"  [{mark}] {f['file']} ({f['format']}) -> provas: {proofs}")
        for v in f["violations"]:
            print(f"       ERRO: {v}")

    if not report["passed"] and args.auto_rollback:
        rb = rollback_backup(args.backups_dir, backup_id=report["backup_id"])
        print(
            f"[REVISOR DE INTEGRIDADE] AUTO-ROLLBACK EXECUTADO (backup {rb['backup_id']}) — "
            f"Arquivos restaurados: {len(rb['restored_files'])}"
        )

    print(f"[REVISOR DE INTEGRIDADE] Laudo salvo em: {args.report}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
