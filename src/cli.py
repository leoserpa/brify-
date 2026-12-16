#!/usr/bin/env python3
"""
BRify Unified CLI — src/cli.py

Ponto de entrada único para todas as etapas do pipeline determinístico BRify:
  scan         -> Agente 01: Mapeador de Strings, AST & i18n (src/scanner.py)
  inspect-i18n -> Inspetor de Registro de Idiomas i18n (src/i18n_inspector.py)
  split        -> Agente 03: Gerenciador de Lotes, TM & Catálogo Incremental (src/batcher.py split)
  merge        -> Agente 03: Mesclagem de Lotes Traduzidos (src/batcher.py merge)
  validate     -> Agente 04: Revisor de Integridade & Layout Estático (src/validator.py)
  apply        -> Agente 05: Aplicador Cirúrgico com Backup & Auto-Rollback (src/applier.py)
  rollback     -> Agente 05: Restauração Integral via Manifesto SHA-256 (src/applier.py --rollback)
  guard        -> Agente 05B: Guardião de Código Zero-Alteração (src/code_guard.py)
  visual       -> Agente 06: Auditor Visual DOM & CSS Headless (src/visual_guard.py)
  learn        -> Agente 03: Aprendizado de Memória & Catálogo Incremental (src/batcher.py learn)
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src import (  # noqa: E402
    applier,
    batcher,
    code_guard,
    i18n_inspector,
    scanner,
    validator,
    visual_guard,
)

VERSION = "0.6.0"

HELP_TEXT = f"""BRify v{VERSION} — Tradutor Cirúrgico de Software para Português do Brasil (PT-BR)

Uso:
  python3 src/cli.py <comando> [opções]

Comandos disponíveis:
  scan          Mapeia UI, i18n, JSX, AST Python, Rust, Qt .ui, .resx, HTML, CSS e Markdown
  inspect-i18n  Inspeciona bibliotecas i18n e registro de locale pt-BR (somente leitura)
  split         Aplica Memória + Catálogo Incremental e divide pendências em lotes
  merge         Reúne lotes traduzidos de volta na fila principal
  validate      Valida placeholders, JSON, tags HTML, spans <code> e grids estreitos
  apply         Aplica traduções cirurgicamente com backup SHA-256 e auto-rollback
  rollback      Restaura arquivos originais a partir do backup_manifest.json
  guard         Audita isomorfismo de código (AST Python, tokens JS/TS e DOM HTML)
  visual        Audita colisões visuais no DOM (Chrome Headless) e CSS estático
  learn         Salva traduções validadas na Translation Memory e Catálogo Incremental

Opções globais:
  -h, --help     Exibe esta ajuda (ou use 'python3 src/cli.py <comando> --help')
  -V, --version  Exibe a versão do BRify
"""


def _invoke(fn: Callable[[], int], prog: str, argv_args: list[str]) -> int:
    old_argv = sys.argv[:]
    try:
        sys.argv = [prog, *argv_args]
        return int(fn() or 0)
    finally:
        sys.argv = old_argv


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(HELP_TEXT.strip())
        return 0
    if args[0] in ("-V", "--version", "version"):
        print(f"BRify v{VERSION}")
        return 0

    cmd, rest = args[0], args[1:]
    dispatch_table: dict[str, tuple[Callable[[], int], str, list[str]]] = {
        "scan": (scanner.main, "brify scan", rest),
        "inspect-i18n": (i18n_inspector.main, "brify inspect-i18n", rest),
        "split": (batcher.main, "brify", ["split", *rest]),
        "merge": (batcher.main, "brify", ["merge", *rest]),
        "learn": (batcher.main, "brify", ["learn", *rest]),
        "validate": (validator.main, "brify validate", rest),
        "apply": (applier.main, "brify apply", rest),
        "rollback": (
            applier.main,
            "brify rollback",
            rest if "--rollback" in rest else ["--rollback", *rest],
        ),
        "guard": (code_guard.main, "brify guard", rest),
        "visual": (visual_guard.main, "brify visual", rest),
    }

    target = dispatch_table.get(cmd)
    if target is None:
        print(f"[BRIFY CLI] Comando desconhecido: {cmd!r}\n", file=sys.stderr)
        print(HELP_TEXT.strip(), file=sys.stderr)
        return 2

    fn, prog, call_args = target
    return _invoke(fn, prog, call_args)


if __name__ == "__main__":
    raise SystemExit(main())
