#!/usr/bin/env python3
"""
Agente Aplicador Cirúrgico — src/applier.py

Aplica as traduções SOMENTE após aprovação criptográfica do validator.py.
Suporta:
  - --dry-run (padrão): mostra o diff exato sem alterar nenhum arquivo
  - --apply: cria backup completo + manifest SHA-256, aplica atomicamente e valida sintaxe
  - --verify-cmd "<cmd>": executa build/check real após aplicar e faz AUTO-ROLLBACK se falhar
  - --rollback: restaura o projeto ao estado original byte a byte
"""

from __future__ import annotations

import argparse
import ast
import copy
import difflib
import json
import os
import shlex
import shutil
import subprocess
import sys
import re
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import (  # noqa: E402
    LOCALE_FILE_RE,
    load_json,
    safe_resolve_under,
    save_json,
    sha256_file,
)
from src.extractors import verify_go_syntax, verify_rust_syntax  # noqa: E402


class SafetyError(RuntimeError):
    """Raised whenever a safety guardrail blocks or rolls back changes."""


def _verify_validation_certificate(queue_path: Path, report_path: Path) -> None:
    if not queue_path.is_file():
        raise SafetyError(f"Fila de tradução não encontrada: {queue_path}")
    if not report_path.is_file():
        raise SafetyError(
            f"Certificado de validação não encontrado ({report_path}). "
            "Execute src/validator.py antes de aplicar!"
        )

    report = load_json(report_path)
    if not report.get("passed") or report.get("error_count", 1) != 0:
        raise SafetyError(
            f"A validação NÃO foi aprovada (erros={report.get('error_count')}). "
            "Corrija todos os erros e rode src/validator.py novamente."
        )

    current_queue_hash = sha256_file(queue_path)
    if report.get("queue_sha256") != current_queue_hash:
        raise SafetyError(
            "A fila translation_queue.json foi alterada após a última validação! "
            "Execute src/validator.py novamente antes de aplicar."
        )


def _format_po_msgstr(text: str) -> str:
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\t", "\\t")
    )
    if "\n" not in escaped:
        return f'"{escaped}"'
    lines = escaped.split("\n")
    parts = ['""']
    for idx, line in enumerate(lines):
        suffix = "\\n" if idx < len(lines) - 1 else ""
        parts.append(f'"{line}{suffix}"')
    return "\n".join(parts)


def _escape_markup_attr(value: str, quote: str) -> str:
    if quote == '"':
        return value.replace('"', "&quot;")
    if quote == "'":
        return value.replace("'", "&#39;")
    return value


def _escape_js_string(value: str, quote: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    if quote == '"':
        return escaped.replace('"', '\\"')
    if quote == "'":
        return escaped.replace("'", "\\'")
    return escaped


def _escape_yaml_value(value: str, quote: str) -> str:
    if quote == '"':
        return value.replace("\\", "\\\\").replace('"', '\\"')
    if quote == "'":
        return value.replace("'", "''")
    # Unquoted YAML scalar: if translation introduces YAML-special syntax, wrap safely in double quotes
    if any(ch in value for ch in (": ", " #", "\t", "[", "]", "{", "}")) or value.startswith(
        ("-", "?", ":", ",", "&", "*", "!", "|", ">", "'", '"', "%", "@", "`")
    ):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def _format_go_string_literal(value: str, quote: str) -> str:
    if quote == "`":
        if "`" in value:
            raise SafetyError(f"Raw string Go não pode conter crase interna: {value!r}")
        return f"`{value}`"
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace('"', '\\"')
    )
    return f'"{escaped}"'


def _escape_js_template_chunk(value: str) -> str:
    escaped = re.sub(r"(?<!\\)`", r"\\`", value)
    return re.sub(r"(?<!\\)\$\{", r"\\${", escaped)


def _format_js_code_token(value: str, quote: str, token_kind: str) -> str:
    if token_kind == "template":
        return f"`{_escape_js_template_chunk(value)}`"
    if token_kind == "template_head":
        return f"`{_escape_js_template_chunk(value)}$" + "{"
    if token_kind == "template_middle":
        return "}" + f"{_escape_js_template_chunk(value)}$" + "{"
    if token_kind == "template_tail":
        return "}" + f"{_escape_js_template_chunk(value)}`"
    q = quote if quote in ('"', "'") else '"'
    return f"{q}{_escape_js_string(value, q)}{q}"


def _escape_shell_value(value: str, quote: str) -> str:
    if quote == '"':
        return value.replace('"', '\\"')
    if quote == "'":
        return value.replace("'", "'\"'\"'")
    return value


def format_span_replacement(entry: dict[str, Any], file_format: str) -> str:
    """Format the exact replacement text for a span-based entry (shared by applier & code_guard)."""
    dst = entry["translated_text"]
    entry_fmt = entry.get("format", file_format)
    if file_format == "po" or entry_fmt == "po":
        return _format_po_msgstr(dst)
    if entry_fmt in {"js_locale", "css_content"}:
        return _escape_js_string(dst, entry.get("quote", "'"))
    if entry_fmt == "js_code":
        return _format_js_code_token(dst, entry.get("quote", '"'), entry.get("token_kind", "string"))
    if entry_fmt == "go_literal":
        return _format_go_string_literal(dst, entry.get("quote", '"'))
    if entry_fmt == "yaml":
        return _escape_yaml_value(dst, entry.get("quote", ""))
    if file_format == "python_ast" or entry_fmt in {"python_ast", "python_ui_str", "python_ast_str"}:
        return _format_python_string_literal(dst, entry.get("quote", '"'))
    if entry_fmt == "markup_attr":
        return _escape_markup_attr(dst, entry.get("quote", '"'))
    if entry_fmt == "shell":
        return _escape_shell_value(dst, entry.get("quote", '"'))
    if entry_fmt in {"qt_ui", "resx"}:
        return xml_escape(dst)
    if entry_fmt == "rust_literal":
        return _format_rust_string_literal(
            dst,
            entry.get("rust_kind", "string"),
            int(entry.get("raw_hashes", 0)),
        )
    return dst


def _format_rust_string_literal(value: str, rust_kind: str, raw_hashes: int) -> str:
    if rust_kind == "raw_string":
        hashes = "#" * max(0, raw_hashes)
        close_seq = '"' + hashes
        if close_seq in value:
            raise SafetyError(
                f"Raw string Rust não pode conter delimitador {close_seq!r}: {value!r}"
            )
        return f'r{hashes}"{value}"{hashes}'
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace('"', '\\"')
    )
    return f'"{escaped}"'


def _format_python_string_literal(value: str, quote: str) -> str:
    q = quote if quote in ('"', "'") else '"'
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    if q == '"':
        escaped = escaped.replace('"', '\\"')
    else:
        escaped = escaped.replace("'", "\\'")
    return f"{q}{escaped}{q}"


def _derive_pt_br_path(rel_path: str) -> str:
    p = Path(rel_path)
    if LOCALE_FILE_RE.match(p.stem):
        return (p.parent / f"pt-BR{p.suffix}").as_posix()
    dotted = re.match(r"^(.+)\.([A-Za-z]{2}(?:[-_][A-Za-z]{2,4})?)$", p.stem)
    if dotted and LOCALE_FILE_RE.match(dotted.group(2)):
        return (p.parent / f"{dotted.group(1)}.pt-BR{p.suffix}").as_posix()
    parts = list(p.parts)
    for idx in range(len(parts) - 2, -1, -1):
        if LOCALE_FILE_RE.match(parts[idx]):
            parts[idx] = "pt-BR"
            return Path(*parts).as_posix()
    return (p.parent / f"{p.stem}.pt-BR{p.suffix}").as_posix()


def _apply_json_entries(
    raw_content: str,
    entries: list[dict[str, Any]],
    indent: int,
) -> str:
    data = json.loads(raw_content)
    updated = copy.deepcopy(data)

    for entry in entries:
        if entry.get("skip"):
            continue
        key_path: list[str | int] = entry["key_path"]
        src = entry["source_text"]
        dst = entry["translated_text"]

        node = updated
        for step in key_path[:-1]:
            node = node[step]
        leaf = key_path[-1]
        if node[leaf] != src:
            raise SafetyError(
                f"Divergência no JSON para chave {key_path}: esperado {src!r}, encontrado {node[leaf]!r}"
            )
        node[leaf] = dst

    rendered = json.dumps(updated, ensure_ascii=False, indent=indent) + "\n"
    json.loads(rendered)
    return rendered


def _apply_span_entries(
    raw_content: str,
    entries: list[dict[str, Any]],
    file_format: str,
) -> str:
    active = [e for e in entries if not e.get("skip")]
    if not active:
        return raw_content

    sorted_asc = sorted(active, key=lambda e: (e["start"], e["end"]))
    prev_end = -1
    for entry in sorted_asc:
        start = entry["start"]
        end = entry["end"]
        if start < 0 or end > len(raw_content) or start > end:
            raise SafetyError(f"Intervalo inválido [{start}:{end}] em {entry['id']}")
        if start < prev_end:
            raise SafetyError(
                f"Sobreposição de spans detectada em {entry['file']} ({entry['id']}). Abortando por segurança!"
            )
        prev_end = end

        entry_fmt = entry.get("format", file_format)
        if file_format == "python_ast" or entry_fmt in {
            "python_ast",
            "python_ui_str",
            "python_ast_str",
            "go_literal",
            "js_code",
            "rust_literal",
        }:
            actual = raw_content[start:end]
            expected_raw = entry.get("raw_token")
            if actual != expected_raw:
                raise SafetyError(
                    f"Divergência exata no token {entry_fmt} [{start}:{end}] de {entry['file']} ({entry['id']}): "
                    f"esperado {expected_raw!r}, encontrado {actual!r}"
                )
        elif file_format != "po":
            actual = raw_content[start:end]
            expected_span = (
                entry.get("raw_inner", entry["source_text"])
                if entry_fmt in {"css_content", "qt_ui", "resx"}
                else entry["source_text"]
            )
            if actual != expected_span:
                raise SafetyError(
                    f"Divergência exata no span [{start}:{end}] de {entry['file']} ({entry['id']}): "
                    f"esperado {entry['source_text']!r}, encontrado {actual!r}"
                )

    result = raw_content
    for entry in reversed(sorted_asc):
        start = entry["start"]
        end = entry["end"]
        replacement = format_span_replacement(entry, file_format=file_format)
        result = result[:start] + replacement + result[end:]

    if file_format in {"android_xml", "qt_ui", "resx"}:
        try:
            ET.fromstring(result)
        except ET.ParseError as exc:
            raise SafetyError(f"XML inválido após tradução: {exc}") from exc
    elif file_format == "python_ast":
        try:
            ast.parse(result)
        except SyntaxError as exc:
            raise SafetyError(f"Sintaxe Python inválida após tradução: {exc}") from exc
    elif file_format == "go_literal":
        try:
            verify_go_syntax(result)
        except ValueError as exc:
            raise SafetyError(f"Sintaxe Go inválida após tradução: {exc}") from exc
    elif file_format == "rust_literal":
        try:
            verify_rust_syntax(result)
        except ValueError as exc:
            raise SafetyError(f"Sintaxe Rust inválida após tradução: {exc}") from exc

    return result


def build_planned_changes(
    queue_path: Path,
    report_path: Path,
    i18n_mode: str = "in-place",
) -> tuple[Path, list[dict[str, Any]]]:
    _verify_validation_certificate(queue_path, report_path)
    queue = load_json(queue_path)
    project_root = Path(queue["project_root"]).resolve()
    files_meta: dict[str, dict[str, Any]] = queue.get("files", {})
    entries: list[dict[str, Any]] = queue.get("entries", [])

    entries_by_file: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if entry.get("skip"):
            continue
        entries_by_file.setdefault(entry["file"], []).append(entry)

    planned: list[dict[str, Any]] = []

    for rel_file, file_entries in sorted(entries_by_file.items()):
        meta = files_meta[rel_file]
        try:
            src_path = safe_resolve_under(project_root, rel_file)
        except ValueError as exc:
            raise SafetyError(str(exc)) from exc
        if not src_path.is_file():
            raise SafetyError(f"Arquivo original não encontrado: {src_path}")

        current_hash = sha256_file(src_path)
        if current_hash != meta["sha256"]:
            raise SafetyError(
                f"Arquivo '{rel_file}' mudou desde o scan! Abortando para proteger o código."
            )

        raw_content = src_path.read_text(encoding="utf-8")
        fmt = meta["format"]

        if fmt == "json":
            new_content = _apply_json_entries(raw_content, file_entries, indent=meta.get("indent", 2))
            if i18n_mode == "create-pt-br":
                target_rel = _derive_pt_br_path(rel_file)
                target_path = safe_resolve_under(project_root, target_rel)
                is_new = not target_path.exists()
                planned.append(
                    {
                        "source_rel": rel_file,
                        "target_rel": target_rel,
                        "format": fmt,
                        "is_new_file": is_new,
                        "original_content": "" if is_new else target_path.read_text(encoding="utf-8"),
                        "new_content": new_content,
                        "entries_count": len(file_entries),
                    }
                )
            else:
                planned.append(
                    {
                        "source_rel": rel_file,
                        "target_rel": rel_file,
                        "format": fmt,
                        "is_new_file": False,
                        "original_content": raw_content,
                        "new_content": new_content,
                        "entries_count": len(file_entries),
                    }
                )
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
            new_content = _apply_span_entries(raw_content, file_entries, file_format=fmt)
            if fmt in {"js_locale", "yaml", "resx"} and i18n_mode == "create-pt-br":
                target_rel = _derive_pt_br_path(rel_file)
                target_path = safe_resolve_under(project_root, target_rel)
                is_new = not target_path.exists()
                planned.append(
                    {
                        "source_rel": rel_file,
                        "target_rel": target_rel,
                        "format": fmt,
                        "is_new_file": is_new,
                        "original_content": "" if is_new else target_path.read_text(encoding="utf-8"),
                        "new_content": new_content,
                        "entries_count": len(file_entries),
                    }
                )
            else:
                planned.append(
                    {
                        "source_rel": rel_file,
                        "target_rel": rel_file,
                        "format": fmt,
                        "is_new_file": False,
                        "original_content": raw_content,
                        "new_content": new_content,
                        "entries_count": len(file_entries),
                    }
                )
        else:
            raise SafetyError(f"Formato não suportado: {fmt}")

    return project_root, planned


def _verify_written_files(project_root: Path, planned: list[dict[str, Any]]) -> None:
    """Built-in post-write syntax verification for JSON, XML/.ui/.resx, Python, Go, Rust, and Shell files."""
    bash_path = shutil.which("bash")
    for item in planned:
        target = safe_resolve_under(project_root, item["target_rel"])
        content = target.read_text(encoding="utf-8")
        suffix = target.suffix.lower()
        if suffix == ".json":
            json.loads(content)
        elif suffix in {".xml", ".ui", ".resx"}:
            ET.fromstring(content)
        elif suffix == ".py":
            ast.parse(content)
        elif suffix == ".go":
            verify_go_syntax(content)
        elif suffix == ".rs":
            verify_rust_syntax(content)
        elif suffix == ".sh" and bash_path:
            proc = subprocess.run(
                [bash_path, "-n", str(target)],
                shell=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode != 0:
                raise SafetyError(f"Sintaxe Shell inválida em {item['target_rel']}: {proc.stderr.strip()}")


def _run_external_verify(project_root: Path, verify_cmd: str, timeout: int = 120) -> tuple[bool, str]:
    try:
        argv = shlex.split(verify_cmd)
    except ValueError as exc:
        return False, f"Comando de verificação inválido: {exc}"
    if not argv:
        return False, "Comando de verificação vazio."
    try:
        proc = subprocess.run(
            argv,
            shell=False,
            cwd=str(project_root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return False, f"Executável não encontrado no comando de verificação: {argv[0]}"
    except subprocess.TimeoutExpired:
        return False, f"Comando de verificação excedeu o limite de {timeout}s."
    output = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, output


def apply_changes(
    queue_path: Path,
    report_path: Path,
    backups_root: Path,
    i18n_mode: str = "in-place",
    dry_run: bool = True,
    verify_cmd: str | None = None,
) -> dict[str, Any]:
    project_root, planned = build_planned_changes(queue_path, report_path, i18n_mode=i18n_mode)

    diffs: list[str] = []
    for item in planned:
        diff_lines = list(
            difflib.unified_diff(
                item["original_content"].splitlines(keepends=True),
                item["new_content"].splitlines(keepends=True),
                fromfile=f"a/{item['target_rel']}",
                tofile=f"b/{item['target_rel']}",
                n=2,
            )
        )
        if diff_lines:
            diffs.append("".join(diff_lines))

    if dry_run:
        return {
            "mode": "dry-run",
            "project_root": str(project_root),
            "files_affected": len(planned),
            "total_entries": sum(p["entries_count"] for p in planned),
            "diffs": diffs,
        }

    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup_dir = backups_root / ts
    backup_files_dir = backup_dir / "files"
    backup_files_dir.mkdir(parents=True, exist_ok=True)

    modified_manifest: list[dict[str, str]] = []
    created_manifest: list[str] = []
    created_meta_manifest: list[dict[str, str]] = []

    for item in planned:
        try:
            target_path = safe_resolve_under(project_root, item["target_rel"])
        except ValueError as exc:
            raise SafetyError(str(exc)) from exc
        if item["is_new_file"]:
            created_manifest.append(item["target_rel"])
            created_meta_manifest.append(
                {
                    "rel_path": item["target_rel"],
                    "source_rel": item["source_rel"],
                    "format": item.get("format", "unknown"),
                }
            )
        else:
            backup_target = safe_resolve_under(backup_files_dir, item["target_rel"])
            backup_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target_path, backup_target)
            modified_manifest.append(
                {
                    "rel_path": item["target_rel"],
                    "original_sha256": sha256_file(target_path),
                    "backup_rel": f"files/{item['target_rel']}",
                }
            )

    manifest = {
        "timestamp": ts,
        "project_root": str(project_root),
        "i18n_mode": i18n_mode,
        "modified_files": modified_manifest,
        "created_files": created_manifest,
        "created_files_meta": created_meta_manifest,
    }
    save_json(backup_dir / "manifest.json", manifest)

    # Atomic write + mandatory post-write verification + code-integrity proof (auto-rollback on ANY failure)
    try:
        for item in planned:
            target_path = safe_resolve_under(project_root, item["target_rel"])
            target_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = target_path.with_name(target_path.name + ".translator.tmp")
            try:
                with tmp_path.open("w", encoding="utf-8", newline="") as f:
                    f.write(item["new_content"])
                os.replace(tmp_path, target_path)
            except Exception:
                if tmp_path.exists():
                    tmp_path.unlink()
                raise

        _verify_written_files(project_root, planned)
        from src.code_guard import audit_code_integrity
        integrity = audit_code_integrity(queue_path, backups_root, audit_report_path=None, backup_id=ts)
        if not integrity["passed"]:
            raise RuntimeError(f"Auditoria de integridade de código falhou: {integrity['violations']}")
        verify_output = ""
        if verify_cmd:
            ok, verify_output = _run_external_verify(project_root, verify_cmd)
            if not ok:
                raise RuntimeError(f"Comando de verificação falhou ({verify_cmd}):\n{verify_output}")
    except Exception as exc:
        rollback_backup(backups_root, backup_id=ts)
        raise SafetyError(
            f"VERIFICAÇÃO PÓS-APLICAÇÃO FALHOU! Auto-rollback executado com sucesso (backup {ts}). "
            f"Motivo: {exc}"
        ) from exc

    return {
        "mode": "applied",
        "project_root": str(project_root),
        "backup_id": ts,
        "backup_dir": str(backup_dir),
        "files_affected": len(planned),
        "total_entries": sum(p["entries_count"] for p in planned),
        "verified_with": f"code-guard + {verify_cmd}" if verify_cmd else "code-guard + builtin-syntax",
        "diffs": diffs,
    }


def rollback_backup(backups_root: Path, backup_id: str | None = None) -> dict[str, Any]:
    if not backups_root.is_dir():
        raise SafetyError(f"Nenhum diretório de backup encontrado em: {backups_root}")

    candidates = sorted(
        [p for p in backups_root.iterdir() if p.is_dir() and (p / "manifest.json").is_file()]
    )
    if not candidates:
        raise SafetyError("Nenhum backup disponível para rollback.")

    try:
        backup_dir = safe_resolve_under(backups_root, backup_id) if backup_id else candidates[-1]
    except ValueError as exc:
        raise SafetyError(str(exc)) from exc
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise SafetyError(f"Manifesto de backup não encontrado: {manifest_path}")

    manifest = load_json(manifest_path)
    project_root = Path(manifest["project_root"]).resolve()

    restored: list[str] = []
    removed: list[str] = []

    for entry in manifest.get("modified_files", []):
        rel_path = entry["rel_path"]
        try:
            backup_file = safe_resolve_under(backup_dir, entry["backup_rel"])
            target_path = safe_resolve_under(project_root, rel_path)
        except ValueError as exc:
            raise SafetyError(str(exc)) from exc
        shutil.copy2(backup_file, target_path)
        actual_hash = sha256_file(target_path)
        if actual_hash != entry["original_sha256"]:
            raise SafetyError(
                f"Falha na verificação SHA-256 após rollback de {rel_path}!"
            )
        restored.append(rel_path)

    for rel_path in manifest.get("created_files", []):
        try:
            target_path = safe_resolve_under(project_root, rel_path)
        except ValueError as exc:
            raise SafetyError(str(exc)) from exc
        if target_path.exists():
            target_path.unlink()
            removed.append(rel_path)

    return {
        "backup_id": manifest["timestamp"],
        "project_root": str(project_root),
        "restored_files": restored,
        "removed_files": removed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Aplicador cirúrgico com validação obrigatória, auto-rollback e backup SHA-256."
    )
    parser.add_argument(
        "--queue",
        type=Path,
        default=ROOT_DIR / "work" / "translation_queue.json",
        help="Caminho da fila de tradução",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT_DIR / "work" / "validation_report.json",
        help="Caminho do certificado de validação gerado pelo validator.py",
    )
    parser.add_argument(
        "--backups-dir",
        type=Path,
        default=ROOT_DIR / "work" / "backups",
        help="Diretório onde os backups automáticos são salvos",
    )
    parser.add_argument(
        "--i18n-mode",
        choices=["in-place", "create-pt-br"],
        default="in-place",
        help=(
            "in-place: traduz os valores do arquivo de idioma ativo para abrir direto em PT-BR; "
            "create-pt-br: cria um novo arquivo pt-BR ao lado do original"
        ),
    )
    parser.add_argument(
        "--verify-cmd",
        type=str,
        default=None,
        help="Comando de build/check (ex: 'npx tsc --noEmit' ou 'npm run build'); se falhar, faz auto-rollback!",
    )

    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true", help="Mostra o diff sem modificar arquivos (padrão)")
    action.add_argument("--apply", action="store_true", help="Cria backup automático e aplica com verificação")
    action.add_argument("--rollback", action="store_true", help="Desfaz a última aplicação byte a byte")
    parser.add_argument("--backup-id", type=str, default=None, help="ID de backup específico para --rollback")

    args = parser.parse_args()

    try:
        if args.rollback:
            res = rollback_backup(args.backups_dir, backup_id=args.backup_id)
            print(f"[APLICADOR] ROLLBACK CONCLUÍDO (backup {res['backup_id']})")
            print(f"[APLICADOR] Projeto: {res['project_root']}")
            print(
                f"[APLICADOR] Arquivos restaurados: {len(res['restored_files'])} | "
                f"Arquivos criados removidos: {len(res['removed_files'])}"
            )
            return 0

        is_dry_run = not args.apply
        res = apply_changes(
            args.queue,
            args.report,
            args.backups_dir,
            i18n_mode=args.i18n_mode,
            dry_run=is_dry_run,
            verify_cmd=args.verify_cmd,
        )

        if is_dry_run:
            print("[APLICADOR] DRY-RUN (NENHUM ARQUIVO FOI ALTERADO)")
            print(
                f"[APLICADOR] Arquivos a alterar: {res['files_affected']} | "
                f"Textos a traduzir: {res['total_entries']}"
            )
            for diff in res["diffs"]:
                print(diff)
            print("[APLICADOR] Para aplicar de fato (com backup automático), execute com --apply.")
        else:
            print("[APLICADOR] TRADUÇÃO APLICADA E VERIFICADA COM SUCESSO!")
            print(f"[APLICADOR] Verificação pós-aplicação: {res['verified_with']} (OK)")
            print(f"[APLICADOR] Backup seguro salvo em: {res['backup_dir']}")
            print(
                f"[APLICADOR] Arquivos atualizados: {res['files_affected']} | "
                f"Textos aplicados: {res['total_entries']}"
            )
            print(
                f"[APLICADOR] Para desfazer tudo a qualquer momento: "
                f"python3 src/applier.py --rollback --backup-id {res['backup_id']}"
            )
        return 0
    except SafetyError as exc:
        print(f"[APLICADOR][BLOQUEADO POR SEGURANÇA] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
