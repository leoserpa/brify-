#!/usr/bin/env python3
"""
Deduplicador, Loteador, Modo Incremental e Memória de Tradução — src/batcher.py

Permite traduzir projetos grandes e atualizações de versão (v1.0 -> v1.1) com 100% de consistência:
  - split: aplica catálogo incremental do projeto + memória + glossário, deduplica e divide em lotes
  - merge: aplica cada tradução única de volta em TODAS as ocorrências da fila (incluindo testes)
  - learn: salva frases curtas na memória global e 100% das traduções no catálogo incremental do projeto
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
    extract_html_code_spans,
    extract_html_tags,
    extract_inline_code,
    extract_placeholders,
    load_json,
    save_json,
    sha256_file,
)
from src.extractors import extract_go_fmt_verbs  # noqa: E402


def _project_slug(project_root: str) -> str:
    raw_name = Path(project_root).name.lower().strip() or "project"
    base = re.sub(r"[-_](?:main|master|dev|v?\d+(?:\.\d+)*)$", "", raw_name)
    slug = re.sub(r"[^a-z0-9_-]+", "-", base).strip("-")
    return slug or "project"


def _is_structurally_compatible(src: str, dst: str) -> bool:
    return (
        extract_placeholders(src) == extract_placeholders(dst)
        and extract_html_tags(src) == extract_html_tags(dst)
        and extract_html_code_spans(src) == extract_html_code_spans(dst)
        and extract_inline_code(src) == extract_inline_code(dst)
        and extract_go_fmt_verbs(src) == extract_go_fmt_verbs(dst)
    )


def _load_memory_map(
    glossary_path: Path,
    memory_path: Path,
    local_memory_path: Path | None = None,
) -> dict[str, str]:
    merged: dict[str, str] = {}
    if local_memory_path is not None and local_memory_path.is_file():
        lmem = load_json(local_memory_path)
        for k, v in lmem.get("entries", {}).items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k] = v
    if glossary_path.is_file():
        glossary = load_json(glossary_path)
        for k, v in glossary.get("preferred_translations", {}).items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k] = v
    if memory_path.is_file():
        mem = load_json(memory_path)
        for k, v in mem.get("entries", {}).items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                merged[k] = v
    return merged


def _load_incremental_maps(
    project_root: str,
    previous_queue_path: Path | None,
    catalog_dir: Path | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return (contextual_map, exact_text_map) from project catalog and/or previous queue."""
    ctx_map: dict[str, dict[str, Any]] = {}
    txt_map: dict[str, dict[str, Any]] = {}

    if catalog_dir is not None and project_root:
        cat_path = catalog_dir / f"{_project_slug(project_root)}.json"
        if cat_path.is_file():
            cat = load_json(cat_path)
            for k, rec in cat.get("contextual", {}).items():
                if isinstance(rec, dict):
                    ctx_map[k] = rec
            for k, rec in cat.get("by_text", {}).items():
                if isinstance(rec, dict):
                    txt_map[k] = rec

    if previous_queue_path is not None and previous_queue_path.is_file():
        prev_q = load_json(previous_queue_path)
        for e in prev_q.get("entries", []):
            src = e.get("source_text", "")
            dst = e.get("translated_text", "")
            skip = bool(e.get("skip", False))
            if not src:
                continue
            if not skip and not (isinstance(dst, str) and dst.strip()):
                continue
            rec = {"translated_text": dst, "skip": skip}
            ckey = f"{e.get('file', '')}::{e.get('context', '')}::{src}"
            ctx_map[ckey] = rec
            if not skip:
                txt_map[src] = rec

    return ctx_map, txt_map


def split_batches(
    queue_path: Path,
    batches_dir: Path,
    glossary_path: Path,
    memory_path: Path,
    batch_size: int = 60,
    previous_queue_path: Path | None = None,
    catalog_dir: Path | None = None,
    local_memory_path: Path | None = None,
) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")

    queue = load_json(queue_path)
    memory_map = _load_memory_map(glossary_path, memory_path, local_memory_path=local_memory_path)
    ctx_inc_map, txt_inc_map = _load_incremental_maps(
        queue.get("project_root", ""), previous_queue_path, catalog_dir
    )

    memory_hits = 0
    incremental_hits = 0
    unique_groups: dict[str, dict[str, Any]] = {}

    for entry in queue.get("entries", []):
        if entry.get("skip"):
            continue
        src = entry["source_text"]
        if entry.get("translated_text", "").strip():
            continue

        # 1. Incremental match (contextual first, then exact text across the project)
        ckey = f"{entry.get('file', '')}::{entry.get('context', '')}::{src}"
        inc_rec = ctx_inc_map.get(ckey) or (None if entry.get("needs_review") else txt_inc_map.get(src))
        if inc_rec is not None:
            if inc_rec.get("skip") is True and ckey in ctx_inc_map:
                entry["skip"] = True
                entry["from_incremental"] = True
                incremental_hits += 1
                continue
            inc_dst = inc_rec.get("translated_text", "")
            if isinstance(inc_dst, str) and inc_dst.strip() and _is_structurally_compatible(src, inc_dst):
                entry["translated_text"] = inc_dst
                entry["from_incremental"] = True
                incremental_hits += 1
                continue

        # 2. Exact match from global Translation Memory / Preferred Glossary
        mem_val = memory_map.get(src)
        if mem_val and _is_structurally_compatible(src, mem_val):
            entry["translated_text"] = mem_val
            entry["from_memory"] = True
            memory_hits += 1
            continue

        group = unique_groups.get(src)
        if group is None:
            item_obj: dict[str, Any] = {
                "source_text": src,
                "translated_text": "",
                "skip": False,
                "occurrences": 1,
                "sample_contexts": [entry.get("context", "")],
                "placeholders": entry.get("placeholders", {}),
                "html_tags": entry.get("html_tags", {}),
            }
            if entry.get("needs_review"):
                item_obj["needs_review"] = True
                item_obj["review_reason"] = entry.get("review_reason", "")
            unique_groups[src] = item_obj
        else:
            group["occurrences"] += 1
            if entry.get("needs_review") and not group.get("needs_review"):
                group["needs_review"] = True
                group["review_reason"] = entry.get("review_reason", "")
            ctx = entry.get("context", "")
            if ctx and ctx not in group["sample_contexts"] and len(group["sample_contexts"]) < 3:
                group["sample_contexts"].append(ctx)

    save_json(queue_path, queue)

    batches_dir.mkdir(parents=True, exist_ok=True)
    for old in batches_dir.glob("batch_*.json"):
        old.unlink()

    unique_list = list(unique_groups.values())
    batch_files: list[str] = []
    for idx in range(0, len(unique_list), max(1, batch_size)):
        chunk = unique_list[idx : idx + max(1, batch_size)]
        batch_num = (idx // max(1, batch_size)) + 1
        batch_path = batches_dir / f"batch_{batch_num:03d}.json"
        save_json(
            batch_path,
            {
                "batch_number": batch_num,
                "total_items": len(chunk),
                "items": chunk,
            },
        )
        batch_files.append(str(batch_path))

    return {
        "total_entries": len(queue.get("entries", [])),
        "memory_hits": memory_hits,
        "incremental_hits": incremental_hits,
        "unique_to_translate": len(unique_list),
        "batch_count": len(batch_files),
        "batch_files": batch_files,
    }


def merge_batches(queue_path: Path, batches_dir: Path) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")

    queue = load_json(queue_path)
    translated_map: dict[str, tuple[str, bool]] = {}

    batch_paths = sorted(batches_dir.glob("batch_*.json")) if batches_dir.is_dir() else []
    for bp in batch_paths:
        batch = load_json(bp)
        for item in batch.get("items", []):
            src = item["source_text"]
            dst = item.get("translated_text", "")
            skip = bool(item.get("skip", False))
            if skip or (isinstance(dst, str) and dst.strip()):
                translated_map[src] = (dst, skip)

    applied_count = 0
    remaining_count = 0
    prod_translations: dict[str, str] = {}
    for entry in queue.get("entries", []):
        if entry.get("skip"):
            continue
        src = entry["source_text"]
        if src in translated_map:
            dst, skip = translated_map[src]
            if skip:
                entry["skip"] = True
            else:
                entry["translated_text"] = dst
                if not entry.get("is_test"):
                    prod_translations[src] = dst
            applied_count += 1
        elif entry.get("translated_text", "").strip():
            if not entry.get("is_test"):
                prod_translations[src] = entry["translated_text"]
        else:
            remaining_count += 1

    test_entries_synced = 0
    for entry in queue.get("entries", []):
        if entry.get("is_test") and not entry.get("skip"):
            src = entry["source_text"]
            if src in prod_translations and entry.get("translated_text") != prod_translations[src]:
                entry["translated_text"] = prod_translations[src]
                test_entries_synced += 1

    save_json(queue_path, queue)
    return {
        "batches_read": len(batch_paths),
        "entries_updated": applied_count,
        "test_entries_synced": test_entries_synced,
        "remaining_untranslated": remaining_count,
    }


def learn_memory(
    queue_path: Path,
    report_path: Path,
    memory_path: Path,
    catalog_dir: Path | None = None,
) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")
    if not report_path.is_file():
        raise RuntimeError("Relatório de validação não encontrado. Valide antes de gravar na memória.")
    report = load_json(report_path)
    if not report.get("passed") or report.get("queue_sha256") != sha256_file(queue_path):
        raise RuntimeError("Somente traduções 100% validadas podem ser gravadas na memória de tradução.")

    queue = load_json(queue_path)
    if memory_path.is_file():
        mem_doc = load_json(memory_path)
    else:
        mem_doc = {
            "version": "1.0",
            "description": "Memória de tradução reutilizável entre projetos.",
            "entries": {},
        }

    entries_map: dict[str, str] = mem_doc.setdefault("entries", {})
    added = 0

    catalog_saved = 0
    cat_path: Path | None = None
    cat_doc: dict[str, Any] = {}
    if catalog_dir is not None and queue.get("project_root"):
        slug = _project_slug(queue["project_root"])
        cat_path = catalog_dir / f"{slug}.json"
        if cat_path.is_file():
            cat_doc = load_json(cat_path)
        else:
            cat_doc = {
                "version": "1.0",
                "project_slug": slug,
                "contextual": {},
                "by_text": {},
            }

    for entry in queue.get("entries", []):
        src_raw = entry.get("source_text", "")
        dst_raw = entry.get("translated_text", "")
        is_skip = bool(entry.get("skip", False))

        if cat_path is not None and src_raw:
            ckey = f"{entry.get('file', '')}::{entry.get('context', '')}::{src_raw}"
            if is_skip:
                cat_doc.setdefault("contextual", {})[ckey] = {"translated_text": "", "skip": True}
                catalog_saved += 1
            elif isinstance(dst_raw, str) and dst_raw.strip():
                rec = {"translated_text": dst_raw, "skip": False}
                cat_doc.setdefault("contextual", {})[ckey] = rec
                if not entry.get("needs_review"):
                    cat_doc.setdefault("by_text", {})[src_raw] = rec
                catalog_saved += 1

        if is_skip:
            continue
        src = src_raw.strip()
        dst = dst_raw.strip() if isinstance(dst_raw, str) else ""
        if not src or not dst or len(src) > 80:
            continue
        if extract_placeholders(src) or extract_html_tags(src):
            continue
        if src not in entries_map:
            entries_map[src] = dst
            added += 1

    save_json(memory_path, mem_doc)
    if cat_path is not None:
        save_json(cat_path, cat_doc)

    return {
        "added": added,
        "total_memory_entries": len(entries_map),
        "catalog_saved_entries": catalog_saved,
        "catalog_path": str(cat_path) if cat_path else "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deduplicador, loteador, modo incremental e memória de tradução PT-BR."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_split = sub.add_parser("split", help="Aplica catálogo incremental + memória, deduplica e gera lotes")
    p_split.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_split.add_argument("--batches-dir", type=Path, default=ROOT_DIR / "work" / "batches")
    p_split.add_argument("--glossary", type=Path, default=ROOT_DIR / "config" / "glossary_pt_br.json")
    p_split.add_argument("--memory", type=Path, default=ROOT_DIR / "config" / "translation_memory.json")
    p_split.add_argument(
        "--local-memory",
        type=Path,
        default=ROOT_DIR / "work" / "local_memory.json",
        help="Memória local aprendida (ignorada pelo Git para não poluir o repositório global)",
    )
    p_split.add_argument("--batch-size", type=int, default=60)
    p_split.add_argument(
        "--previous-queue",
        type=Path,
        default=None,
        help="Fila validada de versão anterior (v1.0) para reaproveitamento incremental na v1.1",
    )
    p_split.add_argument(
        "--catalog-dir",
        type=Path,
        default=ROOT_DIR / "work" / "catalogs",
        help="Diretório de catálogos incrementais por projeto",
    )
    p_split.add_argument(
        "--no-incremental",
        action="store_true",
        help="Ignora o catálogo incremental do projeto durante o split",
    )

    p_merge = sub.add_parser("merge", help="Mescla os lotes traduzidos de volta para a fila principal")
    p_merge.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_merge.add_argument("--batches-dir", type=Path, default=ROOT_DIR / "work" / "batches")

    p_learn = sub.add_parser("learn", help="Salva novas traduções validadas na memória local e catálogo incremental")
    p_learn.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_learn.add_argument("--report", type=Path, default=ROOT_DIR / "work" / "validation_report.json")
    p_learn.add_argument("--memory", type=Path, default=None, help="Caminho explícito de memória destino")
    p_learn.add_argument(
        "--local-memory",
        type=Path,
        default=ROOT_DIR / "work" / "local_memory.json",
        help="Memória local aprendida (padrão; ignorada pelo Git)",
    )
    p_learn.add_argument(
        "--promote-global",
        action="store_true",
        help="Promove entradas curtas aprendidas diretamente para config/translation_memory.json",
    )
    p_learn.add_argument("--catalog-dir", type=Path, default=ROOT_DIR / "work" / "catalogs")

    args = parser.parse_args()

    if args.command == "split":
        cat_dir = None if args.no_incremental else args.catalog_dir
        res = split_batches(
            args.queue,
            args.batches_dir,
            args.glossary,
            args.memory,
            args.batch_size,
            previous_queue_path=args.previous_queue,
            catalog_dir=cat_dir,
            local_memory_path=args.local_memory,
        )
        print(
            f"[BATCHER] Entradas totais: {res['total_entries']} | "
            f"Incremental: {res['incremental_hits']} | "
            f"Memória global: {res['memory_hits']} | "
            f"Textos únicos restantes: {res['unique_to_translate']} | "
            f"Lotes criados: {res['batch_count']}"
        )
        return 0
    if args.command == "merge":
        res = merge_batches(args.queue, args.batches_dir)
        print(
            f"[BATCHER] Lotes lidos: {res['batches_read']} | "
            f"Entradas atualizadas na fila: {res['entries_updated']} | "
            f"Pendentes: {res['remaining_untranslated']}"
        )
        return 0
    if args.command == "learn":
        if args.memory is not None:
            target_mem = args.memory
            mem_label = "Memória customizada"
        elif args.promote_global:
            target_mem = ROOT_DIR / "config" / "translation_memory.json"
            mem_label = "Memória global"
        else:
            target_mem = args.local_memory
            mem_label = "Memória local"
        res = learn_memory(args.queue, args.report, target_mem, catalog_dir=args.catalog_dir)
        print(
            f"[BATCHER] {mem_label}: +{res['added']} novas entradas (total: {res['total_memory_entries']}) | "
            f"Catálogo incremental salvo: {res['catalog_saved_entries']} entradas"
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
