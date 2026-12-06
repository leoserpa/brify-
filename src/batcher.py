#!/usr/bin/env python3
"""
Deduplicador, Loteador e Memória de Tradução — src/batcher.py

Permite traduzir projetos grandes com 100% de consistência:
  - split: aplica memória de tradução + glossário, deduplica textos repetidos e divide em lotes pequenos
  - merge: aplica cada tradução única de volta em TODAS as ocorrências da fila
  - learn: salva novas traduções validadas na memória persistente para futuros projetos
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import (  # noqa: E402
    extract_html_tags,
    extract_placeholders,
    load_json,
    save_json,
    sha256_file,
)


def _load_memory_map(glossary_path: Path, memory_path: Path) -> dict[str, str]:
    merged: dict[str, str] = {}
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


def split_batches(
    queue_path: Path,
    batches_dir: Path,
    glossary_path: Path,
    memory_path: Path,
    batch_size: int = 60,
) -> dict[str, Any]:
    if not queue_path.is_file():
        raise FileNotFoundError(f"Fila de tradução não encontrada: {queue_path}")

    queue = load_json(queue_path)
    memory_map = _load_memory_map(glossary_path, memory_path)

    memory_hits = 0
    unique_groups: dict[str, dict[str, Any]] = {}

    for entry in queue.get("entries", []):
        if entry.get("skip"):
            continue
        src = entry["source_text"]
        if entry.get("translated_text", "").strip():
            continue

        # Try exact match from Translation Memory / Preferred Glossary
        mem_val = memory_map.get(src)
        if (
            mem_val
            and extract_placeholders(src) == extract_placeholders(mem_val)
            and extract_html_tags(src) == extract_html_tags(mem_val)
        ):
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

    # Save queue updated with memory hits
    save_json(queue_path, queue)

    # Clean old batch files and generate fresh batches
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

    # Propagate production translations consistently to matching test entries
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
    for entry in queue.get("entries", []):
        if entry.get("skip"):
            continue
        src = entry.get("source_text", "").strip()
        dst = entry.get("translated_text", "").strip()
        # Only store clean, short/medium reusable UI phrases without HTML/placeholders
        if not src or not dst or len(src) > 80:
            continue
        if extract_placeholders(src) or extract_html_tags(src):
            continue
        if src not in entries_map:
            entries_map[src] = dst
            added += 1

    save_json(memory_path, mem_doc)
    return {"added": added, "total_memory_entries": len(entries_map)}


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Deduplicador, loteador e memória de tradução PT-BR."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_split = sub.add_parser("split", help="Aplica memória, deduplica e gera lotes em work/batches/")
    p_split.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_split.add_argument("--batches-dir", type=Path, default=ROOT_DIR / "work" / "batches")
    p_split.add_argument("--glossary", type=Path, default=ROOT_DIR / "config" / "glossary_pt_br.json")
    p_split.add_argument("--memory", type=Path, default=ROOT_DIR / "config" / "translation_memory.json")
    p_split.add_argument("--batch-size", type=int, default=60)

    p_merge = sub.add_parser("merge", help="Mescla os lotes traduzidos de volta para a fila principal")
    p_merge.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_merge.add_argument("--batches-dir", type=Path, default=ROOT_DIR / "work" / "batches")

    p_learn = sub.add_parser("learn", help="Salva novas traduções validadas na memória persistente")
    p_learn.add_argument("--queue", type=Path, default=ROOT_DIR / "work" / "translation_queue.json")
    p_learn.add_argument("--report", type=Path, default=ROOT_DIR / "work" / "validation_report.json")
    p_learn.add_argument("--memory", type=Path, default=ROOT_DIR / "config" / "translation_memory.json")

    args = parser.parse_args()

    if args.command == "split":
        res = split_batches(args.queue, args.batches_dir, args.glossary, args.memory, args.batch_size)
        print(
            f"[BATCHER] Entradas totais: {res['total_entries']} | "
            f"Preenchidas pela memória: {res['memory_hits']} | "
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
        res = learn_memory(args.queue, args.report, args.memory)
        print(
            f"[BATCHER] Memória atualizada: +{res['added']} novas entradas "
            f"(total armazenado: {res['total_memory_entries']})"
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
