#!/usr/bin/env python3
"""
Inspetor de Registro i18n (Somente Leitura) — src/i18n_inspector.py

Detecta bibliotecas de internacionalização (i18next, vue-i18n, next-intl, next-i18next,
@nuxtjs/i18n, react-intl, svelte-i18n), localiza onde `defaultLocale`/`fallbackLng` e a
lista de idiomas suportados são registrados e informa se `pt-BR` já está habilitado.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import I18N_DIR_NAMES, IGNORED_DIRS, save_json  # noqa: E402

KNOWN_I18N_PACKAGES = (
    "i18next",
    "react-i18next",
    "next-i18next",
    "next-intl",
    "vue-i18n",
    "@nuxtjs/i18n",
    "react-intl",
    "svelte-i18n",
    "typesafe-i18n",
    "@lingui/core",
)

DEFAULT_LOCALE_RE = re.compile(
    r"""\b(fallbackLng|defaultLocale|defaultLanguage|lng)\s*[:=]\s*(["'])([A-Za-z]{2}(?:[-_][A-Za-z]{2,4})?)\2"""
)
SUPPORTED_LOCALES_RE = re.compile(
    r"""\b(supportedLngs|locales|availableLocales|supportedLocales|languages)\s*[:=]\s*\[([^\[\]]{1,400})\]"""
)
LOCALE_TOKEN_RE = re.compile(r"""["']([A-Za-z]{2}(?:[-_][A-Za-z]{2,4})?)["']""")
PT_LOCALE_RE = re.compile(r"^pt(?:[-_](?:BR|PT))?$", re.IGNORECASE)


def _is_candidate_wiring_file(path: Path, project_root: Path) -> bool:
    if path.suffix.lower() not in {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}:
        return False
    name_l = path.name.lower()
    rel_parts = {p.lower() for p in path.relative_to(project_root).parent.parts}
    if rel_parts & I18N_DIR_NAMES:
        return True
    if any(
        kw in name_l
        for kw in ("i18n", "locale", "lang", "next.config", "nuxt.config", "middleware")
    ):
        return True
    return False


def inspect_i18n_wiring(
    project_root: Path,
    report_path: Path | None = None,
) -> dict[str, Any]:
    project_root = project_root.resolve()
    if not project_root.is_dir():
        raise FileNotFoundError(f"Diretório não encontrado: {project_root}")

    detected_libraries: list[str] = []
    pkg_json = project_root / "package.json"
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
            all_deps: dict[str, Any] = {}
            for section in ("dependencies", "devDependencies", "peerDependencies"):
                if isinstance(pkg.get(section), dict):
                    all_deps.update(pkg[section])
            for lib in KNOWN_I18N_PACKAGES:
                if lib in all_deps:
                    detected_libraries.append(lib)
        except (OSError, json.JSONDecodeError):
            pass

    default_locale_sites: list[dict[str, Any]] = []
    supported_locales_sites: list[dict[str, Any]] = []
    existing_pt_files: list[str] = []

    for path in sorted(project_root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(project_root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        rel_posix = path.relative_to(project_root).as_posix()

        if PT_LOCALE_RE.match(path.stem) or any(PT_LOCALE_RE.match(p) for p in path.parent.parts):
            existing_pt_files.append(rel_posix)

        if not _is_candidate_wiring_file(path, project_root):
            continue

        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        for m in DEFAULT_LOCALE_RE.finditer(content):
            line_no = content.count("\n", 0, m.start()) + 1
            default_locale_sites.append(
                {
                    "file": rel_posix,
                    "line": line_no,
                    "key": m.group(1),
                    "current_value": m.group(3),
                }
            )

        for m in SUPPORTED_LOCALES_RE.finditer(content):
            locales = LOCALE_TOKEN_RE.findall(m.group(2))
            if not locales:
                continue
            line_no = content.count("\n", 0, m.start()) + 1
            supported_locales_sites.append(
                {
                    "file": rel_posix,
                    "line": line_no,
                    "key": m.group(1),
                    "locales": locales,
                    "has_pt": any(bool(PT_LOCALE_RE.match(loc)) for loc in locales),
                }
            )

    pt_in_registry = any(s["has_pt"] for s in supported_locales_sites)
    pt_br_registered = bool(pt_in_registry or existing_pt_files)

    if pt_br_registered:
        recommended_mode = "create-pt-br"
        guidance = (
            "O projeto já possui registro/arquivo de português. "
            "Você pode usar '--i18n-mode create-pt-br' (ou traduzir o locale padrão com 'in-place')."
        )
    elif default_locale_sites or supported_locales_sites:
        recommended_mode = "in-place"
        guidance = (
            "O projeto controla idiomas em código e 'pt-BR' ainda NÃO está registrado. "
            "Use '--i18n-mode in-place' para abrir direto em PT-BR sem tocar no código, "
            "ou adicione 'pt-BR' nos locais listados em 'supported_locales_sites' / 'default_locale_sites'."
        )
    else:
        recommended_mode = "in-place"
        guidance = (
            "Nenhum registro explícito de seletor i18n detectado. "
            "Use '--i18n-mode in-place' para traduzir a interface diretamente."
        )

    report = {
        "project_root": str(project_root),
        "detected_libraries": detected_libraries,
        "pt_br_registered": pt_br_registered,
        "existing_pt_files": existing_pt_files,
        "default_locale_sites": default_locale_sites,
        "supported_locales_sites": supported_locales_sites,
        "recommended_i18n_mode": recommended_mode,
        "guidance": guidance,
    }
    if report_path is not None:
        save_json(report_path, report)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inspetor somente-leitura de configuração e registro de idiomas i18n."
    )
    parser.add_argument("project_dir", type=Path, help="Caminho do projeto-alvo")
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT_DIR / "work" / "i18n_wiring_report.json",
        help="Relatório JSON de saída",
    )
    args = parser.parse_args()

    rep = inspect_i18n_wiring(args.project_dir, args.report)
    libs = ", ".join(rep["detected_libraries"]) if rep["detected_libraries"] else "nenhuma detectada no package.json"
    print(f"[I18N INSPECTOR] Projeto: {rep['project_root']}")
    print(f"[I18N INSPECTOR] Bibliotecas: {libs}")
    print(
        f"[I18N INSPECTOR] pt-BR registrado: {'SIM' if rep['pt_br_registered'] else 'NÃO'} | "
        f"Modo recomendado: --i18n-mode {rep['recommended_i18n_mode']}"
    )
    for site in rep["default_locale_sites"]:
        print(f"  - Default locale: {site['file']}:{site['line']} ({site['key']} = {site['current_value']!r})")
    for site in rep["supported_locales_sites"]:
        print(f"  - Idiomas suportados: {site['file']}:{site['line']} ({site['key']} = {site['locales']})")
    print(f"[I18N INSPECTOR] Orientação: {rep['guidance']}")
    print(f"[I18N INSPECTOR] Relatório salvo em: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
