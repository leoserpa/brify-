#!/usr/bin/env python3
"""
Agente 06 — Auditor Visual DOM & CSS (Somente Leitura) — src/visual_guard.py

Detecta problemas visuais reais causados pela expansão de texto na tradução PT-BR
SEM modificar nenhum arquivo do projeto-alvo:
  1. Motor DOM Real (Chrome/Chromium Headless + Range.getBoundingClientRect):
     - Colisão real de tinta/pixels entre elementos irmãos (`sibling_text_overlap`,
       ex: `<b>Etiquetas</b>` invadindo `<span>none 70%</span>` em grids estreitos).
     - Corte de texto (`text_overflow_clipped`) em botões, abas e células com overflow hidden.
     - Caracteres CJK visíveis restantes no DOM renderizado ou em `::before` / `::after`.
  2. Motor Estático CSS/HTML (sempre executado + fallback sem navegador):
     - Colunas fixas estreitas (`grid-template-columns: <N>px 1fr` com N < 60).
     - Pseudo-elementos CSS `content: "..."` com texto humano ainda em CJK/inglês.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.common import (  # noqa: E402
    has_cjk,
    load_json,
    safe_resolve_under,
    save_json,
)

CHROME_CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
)

NARROW_GRID_RE = re.compile(r"grid-template-columns\s*:\s*(\d+)px\s+1fr", re.IGNORECASE)
CSS_CONTENT_RE = re.compile(r"""\bcontent\s*:\s*(["'])((?:\\.|(?!\1)[^\\\n])+)\1""", re.IGNORECASE)
REPORT_TAG_RE = re.compile(
    r'<script[^>]*id="__brify_visual_report__"[^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)

DOM_PROBE_SCRIPT = r"""
<script id="__brify_probe__">
(function () {
  function isVisible(el) {
    if (!el || el.nodeType !== 1) return false;
    var st = window.getComputedStyle(el);
    if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) {
      return false;
    }
    var r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  }

  function getInkRect(el) {
    var box = el.getBoundingClientRect();
    var st = window.getComputedStyle(el);
    var range = document.createRange();
    range.selectNodeContents(el);
    var rr = range.getBoundingClientRect();
    if (rr && rr.width > 0 && rr.height > 0 && (st.overflowX === "visible" || st.overflow === "visible")) {
      return {
        left: Math.min(box.left, rr.left),
        right: Math.max(box.right, rr.right),
        top: Math.min(box.top, rr.top),
        bottom: Math.max(box.bottom, rr.bottom),
        width: Math.max(box.width, rr.width),
        height: Math.max(box.height, rr.height)
      };
    }
    return {
      left: box.left,
      right: box.right,
      top: box.top,
      bottom: box.bottom,
      width: box.width,
      height: box.height
    };
  }

  function shortText(el) {
    return ((el.innerText || el.textContent || "").replace(/\s+/g, " ").trim()).slice(0, 60);
  }

  function runAudit() {
    var overlaps = [];
    var clipped = [];
    var cjkVisible = [];
    var cjkRe = /[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]/;

    // 1. Sibling ink bounding-box collision check
    var parents = document.querySelectorAll("li, tr, div, p, header, section, nav, button, a, label");
    for (var p = 0; p < parents.length; p++) {
      var parent = parents[p];
      if (!isVisible(parent)) continue;
      var kids = [];
      for (var c = 0; c < parent.children.length; c++) {
        var ch = parent.children[c];
        if (!isVisible(ch)) continue;
        var tag = ch.tagName.toLowerCase();
        if (tag === "script" || tag === "style" || tag === "svg") continue;
        var txt = shortText(ch);
        if (!txt) continue;
        kids.push({ el: ch, tag: tag, text: txt, rect: getInkRect(ch) });
      }
      for (var i = 0; i < kids.length; i++) {
        for (var j = i + 1; j < kids.length; j++) {
          var a = kids[i], b = kids[j];
          var xOverlap = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
          var yOverlap = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
          if (xOverlap > 2.5 && yOverlap > 4.0) {
            overlaps.push({
              parent_tag: parent.tagName.toLowerCase(),
              left_element: "<" + a.tag + "> " + a.text,
              right_element: "<" + b.tag + "> " + b.text,
              overlap_px: Math.round(xOverlap * 10) / 10
            });
          }
        }
      }
    }

    // 2. Clipped compact UI elements
    var compacts = document.querySelectorAll("button, a, th, td, label, [role='button'], [role='tab']");
    for (var k = 0; k < compacts.length; k++) {
      var cel = compacts[k];
      if (!isVisible(cel)) continue;
      var cst = window.getComputedStyle(cel);
      if ((cst.overflowX === "hidden" || cst.overflowX === "clip") && cel.scrollWidth > cel.clientWidth + 4) {
        clipped.push({
          tag: cel.tagName.toLowerCase(),
          text: shortText(cel),
          scroll_width: cel.scrollWidth,
          client_width: cel.clientWidth
        });
      }
    }

    // 3. Visible CJK in rendered body or ::before / ::after pseudo-elements
    var bodyText = (document.body && document.body.innerText) || "";
    var lines = bodyText.split("\n");
    for (var l = 0; l < lines.length; l++) {
      var ln = lines[l].trim();
      if (ln && cjkRe.test(ln) && cjkVisible.length < 15) {
        cjkVisible.push({ source: "innerText", sample: ln.slice(0, 80) });
      }
    }
    var allEls = document.querySelectorAll("*");
    for (var m = 0; m < allEls.length && cjkVisible.length < 20; m++) {
      var el = allEls[m];
      var bef = window.getComputedStyle(el, "::before").content;
      var aft = window.getComputedStyle(el, "::after").content;
      if (bef && bef !== "none" && cjkRe.test(bef)) {
        cjkVisible.push({ source: "::before", sample: bef.slice(0, 80) });
      }
      if (aft && aft !== "none" && cjkRe.test(aft)) {
        cjkVisible.push({ source: "::after", sample: aft.slice(0, 80) });
      }
    }

    var prev = document.getElementById("__brify_visual_report__");
    if (prev && prev.parentNode) {
      prev.parentNode.removeChild(prev);
    }
    var out = document.createElement("script");
    out.type = "application/json";
    out.id = "__brify_visual_report__";
    out.textContent = JSON.stringify({
      overlaps: overlaps.slice(0, 30),
      clipped: clipped.slice(0, 30),
      cjk_visible: cjkVisible
    });
    (document.body || document.documentElement).appendChild(out);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", runAudit);
  } else {
    runAudit();
  }
  window.addEventListener("load", runAudit);
})();
</script>
"""


def find_chrome_binary() -> str | None:
    for name in CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _run_static_css_checks(html_content: str, rel_file: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    for m in NARROW_GRID_RE.finditer(html_content):
        px = int(m.group(1))
        if px < 60:
            issues.append(
                {
                    "file": rel_file,
                    "severity": "warning",
                    "rule": "narrow_fixed_grid_column",
                    "message": (
                        f"Coluna CSS fixa estreita ('grid-template-columns: {px}px 1fr') "
                        "pode encavalar rótulos traduzidos em PT-BR."
                    ),
                }
            )
    for stm in re.finditer(r"<style\b[^>]*>(.*?)</style>", html_content, re.IGNORECASE | re.DOTALL):
        style_body = stm.group(1)
        for cm in CSS_CONTENT_RE.finditer(style_body):
            val = cm.group(2).strip()
            if not val or val.startswith("\\"):
                continue
            if has_cjk(val):
                issues.append(
                    {
                        "file": rel_file,
                        "severity": "error",
                        "rule": "untranslated_css_content_cjk",
                        "message": f"Pseudo-elemento CSS content ainda contém CJK: {val!r}",
                    }
                )
    return issues


def _inject_probe_html(raw_html: str, base_dir: Path) -> str:
    base_uri = base_dir.resolve().as_uri().rstrip("/") + "/"
    base_tag = f'<base href="{html.escape(base_uri, quote=True)}">'
    if re.search(r"<head\b[^>]*>", raw_html, re.IGNORECASE):
        injected = re.sub(
            r"(<head\b[^>]*>)",
            rf"\1\n{base_tag}",
            raw_html,
            count=1,
            flags=re.IGNORECASE,
        )
    else:
        injected = base_tag + "\n" + raw_html

    if re.search(r"</body\s*>", injected, re.IGNORECASE):
        injected = re.sub(
            r"(</body\s*>)",
            lambda m: f"{DOM_PROBE_SCRIPT}\n{m.group(1)}",
            injected,
            count=1,
            flags=re.IGNORECASE,
        )
    else:
        injected = injected + "\n" + DOM_PROBE_SCRIPT
    return injected


def _run_headless_dom_probe(
    chrome_bin: str,
    html_path: Path,
    viewport: str = "1280,900",
    timeout: int = 20,
) -> tuple[dict[str, Any] | None, str | None]:
    raw_html = html_path.read_text(encoding="utf-8", errors="ignore")
    probe_html = _inject_probe_html(raw_html, html_path.parent)

    with tempfile.TemporaryDirectory(prefix="brify_visual_") as tmpdir:
        tmp_path = Path(tmpdir)
        wrapper = tmp_path / "probe.html"
        wrapper.write_text(probe_html, encoding="utf-8")
        profile_dir = tmp_path / "chrome_profile"
        profile_dir.mkdir()

        argv = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--no-first-run",
            "--no-default-browser-check",
            "--allow-file-access-from-files",
            f"--user-data-dir={profile_dir}",
            f"--window-size={viewport}",
            "--virtual-time-budget=1200",
            "--dump-dom",
            wrapper.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                argv,
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"Falha ao executar Chrome Headless: {exc}"

        m = REPORT_TAG_RE.search(proc.stdout)
        if not m:
            return None, f"Relatório DOM não encontrado na saída do Chrome (code={proc.returncode})."
        try:
            return json.loads(m.group(1)), None
        except json.JSONDecodeError as exc:
            return None, f"JSON inválido no relatório DOM: {exc}"


def audit_visual_layout(
    html_paths: list[tuple[Path, str]],
    report_path: Path | None = None,
    static_only: bool = False,
    viewport: str = "1280,900",
) -> dict[str, Any]:
    chrome_bin = None if static_only else find_chrome_binary()
    engine = "chromium-dom+static-css" if chrome_bin else "static-css"

    file_reports: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for full_path, rel_label in html_paths:
        raw = full_path.read_text(encoding="utf-8", errors="ignore")
        static_issues = _run_static_css_checks(raw, rel_label)
        dom_result: dict[str, Any] | None = None
        dom_note: str | None = None

        if chrome_bin:
            dom_result, dom_note = _run_headless_dom_probe(chrome_bin, full_path, viewport=viewport)

        file_errors: list[dict[str, Any]] = []
        file_warnings: list[dict[str, Any]] = []

        for iss in static_issues:
            if iss["severity"] == "error":
                file_errors.append(iss)
            else:
                file_warnings.append(iss)

        if dom_result is not None:
            for ov in dom_result.get("overlaps", []):
                file_errors.append(
                    {
                        "file": rel_label,
                        "severity": "error",
                        "rule": "sibling_text_overlap",
                        "message": (
                            f"Colisão visual ({ov['overlap_px']}px) em <{ov['parent_tag']}>: "
                            f"{ov['left_element']!r} sobrepõe {ov['right_element']!r}"
                        ),
                    }
                )
            for cl in dom_result.get("clipped", []):
                file_warnings.append(
                    {
                        "file": rel_label,
                        "severity": "warning",
                        "rule": "text_overflow_clipped",
                        "message": (
                            f"Texto cortado em <{cl['tag']}> ({cl['scroll_width']}px > {cl['client_width']}px): "
                            f"{cl['text']!r}"
                        ),
                    }
                )
            for cj in dom_result.get("cjk_visible", []):
                file_errors.append(
                    {
                        "file": rel_label,
                        "severity": "error",
                        "rule": "visible_residual_cjk",
                        "message": f"CJK visível renderizado ({cj['source']}): {cj['sample']!r}",
                    }
                )

        errors.extend(file_errors)
        warnings.extend(file_warnings)
        file_reports.append(
            {
                "file": rel_label,
                "passed": len(file_errors) == 0,
                "dom_probed": dom_result is not None,
                "dom_note": dom_note or "",
                "error_count": len(file_errors),
                "warning_count": len(file_warnings),
                "errors": file_errors,
                "warnings": file_warnings,
            }
        )

    summary = {
        "passed": len(errors) == 0,
        "engine": engine,
        "files_audited": len(file_reports),
        "error_count": len(errors),
        "warning_count": len(warnings),
        "files": file_reports,
        "errors": errors,
        "warnings": warnings,
    }
    if report_path is not None:
        save_json(report_path, summary)
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Auditor Visual DOM & CSS (detecta texto sobreposto, cortes e CJK visível)."
    )
    parser.add_argument(
        "--html",
        type=Path,
        action="append",
        default=None,
        help="Arquivo(s) HTML específico(s) para auditar",
    )
    parser.add_argument(
        "--queue",
        type=Path,
        default=ROOT_DIR / "work" / "translation_queue.json",
        help="Fila de tradução (audita todos os arquivos .html/.htm presentes na fila)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT_DIR / "work" / "visual_audit.json",
        help="Relatório JSON de auditoria visual",
    )
    parser.add_argument("--viewport", type=str, default="1280,900", help="Viewport LARGURA,ALTURA")
    parser.add_argument("--static-only", action="store_true", help="Usa apenas análise estática CSS sem navegador")
    args = parser.parse_args()

    targets: list[tuple[Path, str]] = []
    if args.html:
        for hp in args.html:
            resolved = hp.resolve()
            if not resolved.is_file():
                print(f"[AUDITOR VISUAL] Arquivo não encontrado: {hp}", file=sys.stderr)
                return 1
            targets.append((resolved, resolved.name))
    elif args.queue.is_file():
        q = load_json(args.queue)
        proj = Path(q.get("project_root", "")).resolve()
        for rel_file in sorted(q.get("files", {}).keys()):
            if rel_file.lower().endswith((".html", ".htm")):
                fp = safe_resolve_under(proj, rel_file)
                if fp.is_file():
                    targets.append((fp, rel_file))

    if not targets:
        print("[AUDITOR VISUAL] Nenhum arquivo .html/.htm para auditar.")
        save_json(
            args.report,
            {
                "passed": True,
                "engine": "none",
                "files_audited": 0,
                "error_count": 0,
                "warning_count": 0,
                "files": [],
                "errors": [],
                "warnings": [],
            },
        )
        return 0

    rep = audit_visual_layout(
        targets,
        report_path=args.report,
        static_only=args.static_only,
        viewport=args.viewport,
    )
    status = "APROVADO (LAYOUT ÍNTEGRO)" if rep["passed"] else "REPROVADO (COLISÃO / CJK VISUAL DETECTADO)"
    print(f"[AUDITOR VISUAL] Status: {status} | Motor: {rep['engine']}")
    print(
        f"[AUDITOR VISUAL] Arquivos: {rep['files_audited']} | "
        f"Erros visuais: {rep['error_count']} | Avisos: {rep['warning_count']}"
    )
    for err in rep["errors"][:20]:
        print(f"  [ERRO] ({err['file']}) [{err['rule']}] {err['message']}")
    for warn in rep["warnings"][:20]:
        print(f"  [AVISO] ({warn['file']}) [{warn['rule']}] {warn['message']}")
    print(f"[AUDITOR VISUAL] Relatório salvo em: {args.report}")
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
