import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from src.applier import apply_changes
from src.batcher import learn_memory, split_batches
from src.cli import VERSION, main as cli_main
from src.code_guard import audit_code_integrity
from src.common import load_json, save_json
from src.i18n_inspector import inspect_i18n_wiring
from src.scanner import scan_project
from src.validator import validate_queue
from src.visual_guard import audit_visual_layout, find_chrome_binary


class TestContextStitchingAndCodeSpanProtection(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "html_app"
        self.work = self.root / "work"
        self.proj.mkdir()
        self.work.mkdir()
        self.glossary_path = Path(__file__).resolve().parent.parent / "config" / "glossary_pt_br.json"

        (self.proj / "catalog.html").write_text(
            '<!doctype html>\n'
            '<html><body>\n'
            '  <p>전체 목록은 <code>docs/principles.md</code>에 있습니다.</p>\n'
            '  <li><b>제목</b>은 2줄 이내여야 합니다.</li>\n'
            '  <p>콘텐츠 슬라이드 비율 (2022년 이후 78%)</p>\n'
            '</body></html>\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_inline_context_stitching_and_code_span_lock(self) -> None:
        queue_path = self.work / "queue.json"
        report_path = self.work / "report.json"
        backup_dir = self.work / "backups"
        audit_path = self.work / "audit.json"

        q = scan_project(self.proj, queue_path, mode="ui")
        entries = [e for e in q["entries"] if e["file"] == "catalog.html"]
        sources = [e["source_text"] for e in entries]

        self.assertIn("전체 목록은 <code>docs/principles.md</code>에 있습니다.", sources)
        self.assertIn("<b>제목</b>은 2줄 이내여야 합니다.", sources)

        # 1. Tampering with <code>...</code> inner path must be blocked by validator
        for e in entries:
            if "<code>docs/principles.md</code>" in e["source_text"]:
                e["translated_text"] = "A lista completa está em <code>docs/principios.md</code>."
            elif "<b>제목</b>" in e["source_text"]:
                e["translated_text"] = "O <b>título</b> deve ter até 2 linhas."
            else:
                e["translated_text"] = "Proporção de slides de conteúdo (78% desde 2022)"
        save_json(queue_path, q)

        bad_rep = validate_queue(queue_path, self.glossary_path, report_path)
        self.assertFalse(bad_rep["passed"])
        rules = {err["rule"] for err in bad_rep["errors"]}
        self.assertIn("html_code_span_mismatch", rules)
        # Ensure "78% desde" does NOT trigger a false-positive printf placeholder error
        self.assertNotIn("placeholder_mismatch", rules)

        # 2. Restoring exact <code>docs/principles.md</code> passes validator, applier, and code_guard
        for e in entries:
            if "<code>docs/principles.md</code>" in e["source_text"]:
                e["translated_text"] = "A lista completa está em <code>docs/principles.md</code>."
        save_json(queue_path, q)

        ok_rep = validate_queue(queue_path, self.glossary_path, report_path)
        self.assertTrue(ok_rep["passed"], ok_rep["errors"])

        apply_changes(queue_path, report_path, backup_dir, dry_run=False)
        rendered = (self.proj / "catalog.html").read_text(encoding="utf-8")
        self.assertIn("<p>A lista completa está em <code>docs/principles.md</code>.</p>", rendered)
        self.assertIn("<li>O <b>título</b> deve ter até 2 linhas.</li>", rendered)
        self.assertIn("78% desde 2022", rendered)

        audit = audit_code_integrity(queue_path, backup_dir, audit_path)
        self.assertTrue(audit["passed"], audit["violations"])


class TestDeepJsxVueAndCssContentExtraction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "web_app"
        self.work = self.root / "work"
        (self.proj / "src").mkdir(parents=True)
        self.work.mkdir()
        self.glossary_path = Path(__file__).resolve().parent.parent / "config" / "glossary_pt_br.json"

        (self.proj / "src" / "Editor.tsx").write_text(
            'export function Editor({ isEdit, loading, errorMsg, userName, isQuant, t }: any) {\n'
            '  const summary = `비교 유형${isQuant ? " · 정량 비교" : " · 정성 비교"}`;\n'
            '  return (\n'
            '    <section title={isEdit ? "编辑项目" : "新建项目"}>\n'
            '      <p>Welcome {userName}, review your project</p>\n'
            '      <div>{errorMsg || "加载失败，请重试"}</div>\n'
            '      <button>{loading ? "正在提交" : "立即保存"}</button>\n'
            '      <span>{t("editor.untranslated_key")}</span>\n'
            '      <small>{summary}</small>\n'
            '    </section>\n'
            '  );\n'
            '}\n',
            encoding="utf-8",
        )

        (self.proj / "src" / "Badge.vue").write_text(
            '<template>\n'
            '  <div class="badge">{{ $t("badge.key_name") }}</div>\n'
            '</template>\n'
            '<script setup lang="ts">\n'
            'const toastTitle = "保存成功";\n'
            '</script>\n'
            '<style scoped>\n'
            '.badge::after { content: "示例标签"; }\n'
            '.icon::before { content: "\\f00c"; }\n'
            '</style>\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_deep_jsx_expressions_template_literals_vue_script_and_css(self) -> None:
        queue_path = self.work / "queue.json"
        report_path = self.work / "report.json"
        backup_dir = self.work / "backups"
        audit_path = self.work / "audit.json"

        q = scan_project(
            self.proj,
            queue_path,
            mode="ui",
            include_code=True,
            include_css=True,
        )
        tsx_entries = [e for e in q["entries"] if e["file"] == "src/Editor.tsx"]
        tsx_sources = {e["source_text"] for e in tsx_entries}

        # JSX ternary attributes & children
        self.assertIn("编辑项目", tsx_sources)
        self.assertIn("新建项目", tsx_sources)
        self.assertIn("加载失败，请重试", tsx_sources)
        self.assertIn("正在提交", tsx_sources)
        self.assertIn("立即保存", tsx_sources)
        # Trailing text after {userName}
        self.assertTrue(any("review your project" in s for s in tsx_sources))
        # Nested ${...} template literal branches
        self.assertIn(" · 정량 비교", tsx_sources)
        self.assertIn(" · 정성 비교", tsx_sources)
        # i18n lookup key must NEVER be extracted
        self.assertNotIn("editor.untranslated_key", tsx_sources)

        vue_entries = [e for e in q["entries"] if e["file"] == "src/Badge.vue"]
        vue_sources = {e["source_text"] for e in vue_entries}
        self.assertIn("保存成功", vue_sources)
        self.assertIn("示例标签", vue_sources)
        self.assertNotIn("badge.key_name", vue_sources)
        self.assertNotIn("\\f00c", vue_sources)

        translations = {
            "비교 유형": "Tipo de comparação",
            " · 정량 비교": " · comparação quantitativa",
            " · 정성 비교": " · comparação qualitativa",
            "编辑项目": "Editar projeto",
            "新建项目": "Novo projeto",
            "Welcome": "Bem-vindo",
            ", review your project": ", revise seu projeto",
            "review your project": "revise seu projeto",
            "加载失败，请重试": "Falha ao carregar, tente novamente",
            "正在提交": "Enviando",
            "立即保存": "Salvar agora",
            "保存成功": "Salvo com sucesso",
            "示例标签": "Rótulo de exemplo",
        }
        for e in q["entries"]:
            src_strip = e["source_text"].strip().lstrip(",").strip()
            if e["source_text"] in translations:
                e["translated_text"] = translations[e["source_text"]]
            elif e["source_text"].strip() in translations:
                e["translated_text"] = translations[e["source_text"].strip()]
            elif src_strip in translations:
                e["translated_text"] = ", " + translations[src_strip]
            else:
                e["skip"] = True
        save_json(queue_path, q)

        rep = validate_queue(queue_path, self.glossary_path, report_path)
        self.assertTrue(rep["passed"], rep["errors"])

        apply_changes(queue_path, report_path, backup_dir, dry_run=False)
        audit = audit_code_integrity(queue_path, backup_dir, audit_path)
        self.assertTrue(audit["passed"], audit["violations"])

        vue_after = (self.proj / "src" / "Badge.vue").read_text(encoding="utf-8")
        self.assertIn('const toastTitle = "Salvo com sucesso";', vue_after)
        self.assertIn('.badge::after { content: "Rótulo de exemplo"; }', vue_after)
        self.assertIn('{{ $t("badge.key_name") }}', vue_after)


class TestPythonAstDesktopAndCliExtraction(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.proj = self.root / "py_desktop_cli"
        self.work = self.root / "work"
        self.proj.mkdir()
        self.work.mkdir()
        self.glossary_path = Path(__file__).resolve().parent.parent / "config" / "glossary_pt_br.json"

        (self.proj / "app_qt_cli.py").write_text(
            'import argparse\n'
            'import tkinter as tk\n'
            'from tkinter import ttk\n'
            'import click\n'
            'from PyQt6.QtWidgets import QPushButton, QMainWindow\n\n'
            'def build_parser():\n'
            '    parser = argparse.ArgumentParser(description="批量报表转换工具")\n'
            '    parser.add_argument("--input", "-i", help="输入数据文件路径")\n'
            '    return parser\n\n'
            '@click.command()\n'
            '@click.option("--verbose", help="显示详细执行日志")\n'
            'def run_cli(verbose: bool):\n'
            '    win = QMainWindow()\n'
            '    win.setWindowTitle("智能数据分析面板")\n'
            '    btn = QPushButton("开始生成报告")\n'
            '    root = tk.Tk()\n'
            '    lbl = ttk.Label(root, text="选择导出文件夹")\n'
            '    return win, btn, lbl\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_python_desktop_and_cli_ast_isomorphism(self) -> None:
        queue_path = self.work / "queue.json"
        report_path = self.work / "report.json"
        backup_dir = self.work / "backups"
        audit_path = self.work / "audit.json"

        q = scan_project(self.proj, queue_path, mode="ui", include_py_cli=True)
        entries = [e for e in q["entries"] if e["file"] == "app_qt_cli.py"]
        sources = {e["source_text"] for e in entries}

        self.assertIn("批量报表转换工具", sources)
        self.assertIn("输入数据文件路径", sources)
        self.assertIn("显示详细执行日志", sources)
        self.assertIn("智能数据分析面板", sources)
        self.assertIn("开始生成报告", sources)
        self.assertIn("选择导出文件夹", sources)
        # CLI option flags must NEVER be extracted
        self.assertNotIn("--input", sources)
        self.assertNotIn("-i", sources)
        self.assertNotIn("--verbose", sources)

        mapping = {
            "批量报表转换工具": "Ferramenta de conversão de relatórios em lote",
            "输入数据文件路径": "Caminho do arquivo de dados de entrada",
            "显示详细执行日志": "Exibir logs detalhados de execução",
            "智能数据分析面板": "Painel inteligente de análise de dados",
            "开始生成报告": "Iniciar geração de relatório",
            "选择导出文件夹": "Selecionar pasta de exportação",
        }
        for e in entries:
            e["translated_text"] = mapping[e["source_text"]]
        save_json(queue_path, q)

        rep = validate_queue(queue_path, self.glossary_path, report_path)
        self.assertTrue(rep["passed"], rep["errors"])

        apply_changes(queue_path, report_path, backup_dir, dry_run=False)
        audit = audit_code_integrity(queue_path, backup_dir, audit_path)
        self.assertTrue(audit["passed"], audit["violations"])
        proofs = audit["files"][0]["proofs"]
        self.assertIn("python_ast_isomorphic_100pct", proofs)


class TestI18nWiringInspector(unittest.TestCase):
    def test_detects_unregistered_vs_registered_pt_br(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = Path(td) / "next_app"
            (proj / "src" / "i18n").mkdir(parents=True)
            (proj / "package.json").write_text(
                '{"name": "demo", "dependencies": {"i18next": "^23.0.0", "react-i18next": "^14.0.0"}}',
                encoding="utf-8",
            )
            cfg = proj / "src" / "i18n" / "config.ts"
            cfg.write_text(
                'export const i18nConfig = {\n'
                '  fallbackLng: "en",\n'
                '  supportedLngs: ["en", "zh-CN"],\n'
                '};\n',
                encoding="utf-8",
            )

            rep1 = inspect_i18n_wiring(proj)
            self.assertEqual(rep1["detected_libraries"], ["i18next", "react-i18next"])
            self.assertFalse(rep1["pt_br_registered"])
            self.assertEqual(rep1["recommended_i18n_mode"], "in-place")
            self.assertEqual(rep1["default_locale_sites"][0]["current_value"], "en")

            # Now register pt-BR in supportedLngs
            cfg.write_text(
                'export const i18nConfig = {\n'
                '  fallbackLng: "en",\n'
                '  supportedLngs: ["en", "zh-CN", "pt-BR"],\n'
                '};\n',
                encoding="utf-8",
            )
            rep2 = inspect_i18n_wiring(proj)
            self.assertTrue(rep2["pt_br_registered"])
            self.assertEqual(rep2["recommended_i18n_mode"], "create-pt-br")


class TestIncrementalCatalogWorkflow(unittest.TestCase):
    def test_incremental_reuse_across_version_bump(self) -> None:
        glossary_path = Path(__file__).resolve().parent.parent / "config" / "glossary_pt_br.json"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "my-saas-tool"
            (proj / "locales").mkdir(parents=True)
            work = root / "work"
            work.mkdir()
            catalogs = work / "catalogs"
            empty_tm = work / "empty_tm.json"
            save_json(empty_tm, {"entries": {}})

            long_intro = (
                "Welcome to our analytical engine. It processes {count} decks per batch and "
                "validates every chart against <code>rules/qa.yaml</code> automatically across all teams "
                "without modifying your underlying formulas or database connections."
            )
            # v1.0 locale file
            save_json(
                proj / "locales" / "en.json",
                {
                    "title": "Executive Overview",
                    "intro": long_intro,
                    "internal_code": "Execute Global Export",
                },
            )

            q1_path = work / "q1.json"
            r1_path = work / "r1.json"
            scan_project(proj, q1_path, mode="i18n")
            q1 = load_json(q1_path)
            for e in q1["entries"]:
                if e["context"] == "title":
                    e["translated_text"] = "Visão Executiva"
                elif e["context"] == "intro":
                    e["translated_text"] = (
                        "Bem-vindo ao nosso motor analítico. Ele processa {count} apresentações por lote e "
                        "valida cada gráfico contra <code>rules/qa.yaml</code> automaticamente em todas as equipes "
                        "sem modificar suas fórmulas ou conexões de banco de dados."
                    )
                else:
                    e["skip"] = True
            save_json(q1_path, q1)

            rep1 = validate_queue(q1_path, glossary_path, r1_path)
            self.assertTrue(rep1["passed"], rep1["errors"])

            learned = learn_memory(q1_path, r1_path, empty_tm, catalog_dir=catalogs)
            self.assertEqual(learned["catalog_saved_entries"], 3)

            # Wipe global TM so ONLY incremental catalog is tested!
            save_json(empty_tm, {"entries": {}})

            # Simulate upstream v1.1: 'intro' & 'internal_code' unchanged, 'title' changed, 'new_cta' added
            save_json(
                proj / "locales" / "en.json",
                {
                    "title": "Executive Overview v2",
                    "intro": long_intro,
                    "internal_code": "Execute Global Export",
                    "new_cta": "Export Final Summary",
                },
            )
            q2_path = work / "q2.json"
            batches_dir = work / "batches"
            scan_project(proj, q2_path, mode="i18n")

            split_summary = split_batches(
                q2_path,
                batches_dir,
                empty_tm,
                 empty_tm,
                batch_size=50,
                catalog_dir=catalogs,
            )
            # 'intro' (>180 chars + {count} + <code>) and 'internal_code' (skip: True) reused!
            self.assertEqual(split_summary["incremental_hits"], 2)
            self.assertEqual(split_summary["unique_to_translate"], 2)

            b1 = load_json(batches_dir / "batch_001.json")
            pending_sources = {item["source_text"] for item in b1["items"]}
            self.assertEqual(pending_sources, {"Executive Overview v2", "Export Final Summary"})


class TestVisualGuardAndUnifiedCli(unittest.TestCase):
    def test_static_css_checks_and_unified_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            hp = Path(td) / "narrow.html"
            hp.write_text(
                '<!doctype html><html><head><style>\n'
                '.row { display: grid; grid-template-columns: 34px 1fr; }\n'
                '.badge::after { content: "未翻译标签"; }\n'
                '</style></head><body><div class="row"><b>Etiquetas</b><span>70%</span></div></body></html>',
                encoding="utf-8",
            )
            rep = audit_visual_layout([(hp, "narrow.html")], static_only=True)
            self.assertFalse(rep["passed"])
            err_rules = {e["rule"] for e in rep["errors"]}
            warn_rules = {w["rule"] for w in rep["warnings"]}
            self.assertIn("untranslated_css_content_cjk", err_rules)
            self.assertIn("narrow_fixed_grid_column", warn_rules)

        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli_main(["--version"]), 0)
            self.assertEqual(cli_main(["--help"]), 0)
        out = buf.getvalue()
        self.assertIn(f"BRify v{VERSION}", out)
        self.assertIn("visual", out)
        self.assertIn("inspect-i18n", out)

    def test_headless_chrome_dom_overlap_detection_if_available(self) -> None:
        if not find_chrome_binary():
            self.skipTest("Chrome/Chromium headless não disponível neste ambiente")

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "overlap.html"
            good = Path(td) / "clean.html"
            template = (
                '<!doctype html><html><head><style>'
                'ul {{ list-style: none; padding: 0; width: 420px; font-family: sans-serif; font-size: 14px; }}'
                'li {{ display: grid; grid-template-columns: {col} 1fr; gap: 6px; }}'
                '</style></head><body><ul>'
                '<li><b>Etiquetas</b><span>none 70% · text-only 27%</span></li>'
                '</ul></body></html>'
            )
            bad.write_text(template.format(col="34px"), encoding="utf-8")
            good.write_text(template.format(col="92px"), encoding="utf-8")

            rep_bad = audit_visual_layout([(bad, "overlap.html")])
            self.assertFalse(rep_bad["passed"])
            self.assertIn("sibling_text_overlap", {e["rule"] for e in rep_bad["errors"]})

            rep_good = audit_visual_layout([(good, "clean.html")])
            self.assertTrue(rep_good["passed"], rep_good["errors"])


if __name__ == "__main__":
    unittest.main()
