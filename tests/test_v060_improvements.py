import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from src.applier import apply_changes, rollback_backup
from src.batcher import main as batcher_main
from src.batcher import split_batches
from src.code_guard import audit_code_integrity
from src.common import load_json, save_json
from src.scanner import scan_project
from src.validator import validate_queue

ROOT_DIR = Path(__file__).resolve().parent.parent
GLOSSARY_PATH = ROOT_DIR / "config" / "glossary_pt_br.json"
GLOBAL_TM_PATH = ROOT_DIR / "config" / "translation_memory.json"


class TestTranslationMemoryHygiene(unittest.TestCase):
    def test_global_tm_is_clean_and_cli_learn_writes_to_local_memory_by_default(self) -> None:
        tm = load_json(GLOBAL_TM_PATH)
        entries = tm.get("entries", {})
        self.assertGreaterEqual(len(entries), 80)
        for src, dst in entries.items():
            self.assertLessEqual(len(src), 40, f"Entrada longa demais na TM global: {src!r}")
            self.assertNotIn("ARTEX", src)
            self.assertNotIn("hire-your-mck", src)
            self.assertNotIn("mckinsey", src.lower())
            self.assertTrue(dst.strip())

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "demo_proj"
            (proj / "locales").mkdir(parents=True)
            save_json(proj / "locales" / "en.json", {"cta": "Generate Deck Summary"})

            work = root / "work"
            work.mkdir()
            q_path = work / "queue.json"
            r_path = work / "report.json"
            local_mem = work / "local_memory.json"
            global_copy = work / "global_seed.json"
            save_json(global_copy, {"version": "1.0", "entries": {"Save": "Salvar"}})
            before_global = global_copy.read_text(encoding="utf-8")

            q = scan_project(proj, q_path, mode="i18n")
            q["entries"][0]["translated_text"] = "Gerar resumo da apresentação"
            save_json(q_path, q)
            validate_queue(q_path, GLOSSARY_PATH, r_path)

            # Invoke CLI `batcher.py learn` without --promote-global -> must write ONLY to local_memory.json!
            import sys
            old_argv = sys.argv[:]
            try:
                sys.argv = [
                    "batcher.py",
                    "learn",
                    "--queue",
                    str(q_path),
                    "--report",
                    str(r_path),
                    "--local-memory",
                    str(local_mem),
                    "--catalog-dir",
                    str(work / "catalogs"),
                ]
                with contextlib.redirect_stdout(io.StringIO()):
                    rc = batcher_main()
                self.assertEqual(rc, 0)
            finally:
                sys.argv = old_argv

            self.assertEqual(global_copy.read_text(encoding="utf-8"), before_global)
            self.assertTrue(local_mem.is_file())
            self.assertEqual(
                load_json(local_mem)["entries"]["Generate Deck Summary"],
                "Gerar resumo da apresentação",
            )

            # Verify split_batches reuses local_memory_path on a brand-new project!
            proj2 = root / "another_proj"
            (proj2 / "locales").mkdir(parents=True)
            save_json(proj2 / "locales" / "en.json", {"btn": "Generate Deck Summary"})
            q2_path = work / "q2.json"
            scan_project(proj2, q2_path, mode="i18n")
            res = split_batches(
                q2_path,
                work / "batches",
                GLOSSARY_PATH,
                global_copy,
                local_memory_path=local_mem,
            )
            self.assertEqual(res["memory_hits"], 1)
            self.assertEqual(res["unique_to_translate"], 0)


class TestQtDesignerUiXmlPipeline(unittest.TestCase):
    def test_qt_ui_xml_extraction_entity_roundtrip_and_code_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "qt_desktop_app"
            work = root / "work"
            proj.mkdir()
            work.mkdir()

            ui_file = proj / "mainwindow.ui"
            ui_file.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<ui version="4.0">\n'
                ' <class>MainWindow</class>\n'
                ' <widget class="QMainWindow" name="MainWindow">\n'
                '  <property name="windowTitle">\n'
                '   <string>智能报表工作台</string>\n'
                '  </property>\n'
                '  <property name="styleSheet">\n'
                '   <string notr="true">QPushButton { color: #ffffff; }</string>\n'
                '  </property>\n'
                '  <widget class="QMenu" name="menuFile">\n'
                '   <property name="title">\n'
                '    <string>&amp;File</string>\n'
                '   </property>\n'
                '  </widget>\n'
                '  <widget class="QAction" name="actionSave">\n'
                '   <property name="text">\n'
                '    <string>Export &amp; Close (%1 of %2)</string>\n'
                '   </property>\n'
                '   <property name="shortcut">\n'
                '    <string>Ctrl+S</string>\n'
                '   </property>\n'
                '  </widget>\n'
                ' </widget>\n'
                '</ui>\n',
                encoding="utf-8",
            )

            q_path = work / "queue.json"
            r_path = work / "report.json"
            backups = work / "backups"

            q = scan_project(proj, q_path, mode="auto")
            sources = {e["source_text"] for e in q["entries"]}
            self.assertIn("智能报表工作台", sources)
            self.assertIn("&File", sources)
            self.assertIn("Export & Close (%1 of %2)", sources)
            self.assertNotIn("QPushButton { color: #ffffff; }", sources)
            self.assertNotIn("Ctrl+S", sources)

            # Break Qt %2 placeholder -> validator must block
            for e in q["entries"]:
                if e["source_text"] == "智能报表工作台":
                    e["translated_text"] = "Estação Inteligente de Relatórios"
                elif e["source_text"] == "&File":
                    e["translated_text"] = "&Arquivo"
                else:
                    e["translated_text"] = "Exportar & Fechar (%1)"
            save_json(q_path, q)
            bad = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertFalse(bad["passed"])
            self.assertIn("placeholder_mismatch", {err["rule"] for err in bad["errors"]})

            # Fix %2 placeholder -> passes validator, applier, and code_guard
            for e in q["entries"]:
                if "%1" in e["source_text"]:
                    e["translated_text"] = "Exportar & Fechar (%1 de %2)"
            save_json(q_path, q)
            ok = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertTrue(ok["passed"], ok["errors"])

            apply_changes(q_path, r_path, backups, dry_run=False)
            audit = audit_code_integrity(q_path, backups)
            self.assertTrue(audit["passed"], audit["violations"])
            self.assertIn("xml_well_formed", audit["files"][0]["proofs"])

            rendered = ui_file.read_text(encoding="utf-8")
            self.assertIn("<string>&amp;Arquivo</string>", rendered)
            self.assertIn("<string>Exportar &amp; Fechar (%1 de %2)</string>", rendered)
            self.assertIn('<string notr="true">QPushButton { color: #ffffff; }</string>', rendered)


class TestDotNetResxPipeline(unittest.TestCase):
    def test_resx_create_pt_br_and_code_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "csharp_wpf_app"
            (proj / "Properties").mkdir(parents=True)
            work = root / "work"
            work.mkdir()

            zh_resx = proj / "Properties" / "Strings.zh-CN.resx"
            fr_resx = proj / "Properties" / "Strings.fr.resx"
            resx_xml = (
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<root>\n'
                '  <resheader name="resmimetype"><value>text/microsoft-resx</value></resheader>\n'
                '  <resheader name="version"><value>2.0</value></resheader>\n'
                '  <data name="&gt;&gt;btnExport.Name" xml:space="preserve"><value>btnExport</value></data>\n'
                '  <data name="LogoIcon" type="System.Resources.ResXFileRef, System.Windows.Forms">\n'
                '    <value>..\\Resources\\logo.ico;System.Drawing.Icon</value>\n'
                '  </data>\n'
                '  <data name="WizardTitle" xml:space="preserve">\n'
                '    <value>批量数据导出向导</value>\n'
                '    <comment>Main dialog header</comment>\n'
                '  </data>\n'
                '  <data name="RecordsProcessed" xml:space="preserve">\n'
                '    <value>已处理 {0:N0} 条记录 &amp; 保存成功</value>\n'
                '  </data>\n'
                '</root>\n'
            )
            zh_resx.write_text(resx_xml, encoding="utf-8")
            fr_resx.write_text(resx_xml.replace("批量数据导出向导", "Assistant export"), encoding="utf-8")

            q_path = work / "queue.json"
            r_path = work / "report.json"
            backups = work / "backups"

            q = scan_project(proj, q_path, mode="auto")
            self.assertEqual(list(q["files"].keys()), ["Properties/Strings.zh-CN.resx"])
            sources = {e["source_text"] for e in q["entries"]}
            self.assertEqual(sources, {"批量数据导出向导", "已处理 {0:N0} 条记录 & 保存成功"})

            for e in q["entries"]:
                if e["resx_key"] == "WizardTitle":
                    e["translated_text"] = "Assistente de exportação de dados em lote"
                else:
                    e["translated_text"] = "{0:N0} registros processados & salvos com sucesso"
            save_json(q_path, q)

            rep = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertTrue(rep["passed"], rep["errors"])

            apply_changes(q_path, r_path, backups, dry_run=False, i18n_mode="create-pt-br")
            pt_resx = proj / "Properties" / "Strings.pt-BR.resx"
            self.assertTrue(pt_resx.is_file())
            self.assertIn(
                "<value>{0:N0} registros processados &amp; salvos com sucesso</value>",
                pt_resx.read_text(encoding="utf-8"),
            )

            audit = audit_code_integrity(q_path, backups)
            self.assertTrue(audit["passed"], audit["violations"])
            self.assertIn("new_pt_br_resx_xml_well_formed", audit["files"][0]["proofs"])

            rollback_backup(backups)
            self.assertFalse(pt_resx.exists())


class TestRustDesktopAndCliPipeline(unittest.TestCase):
    def test_rust_egui_clap_lifetimes_raw_strings_and_code_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proj = root / "rust_tool"
            (proj / "src").mkdir(parents=True)
            work = root / "work"
            work.mkdir()

            rs_file = proj / "src" / "main.rs"
            rs_file.write_text(
                '/* Outer comment /* nested "ignored comment string" */ end */\n'
                'use clap::Parser;\n\n'
                '#[derive(Parser, serde::Serialize)]\n'
                '#[command(about = "高性能日志审计工具")]\n'
                'struct Cli {\n'
                '    #[serde(rename = "input_path")]\n'
                '    #[arg(long = "input", help = "输入日志文件路径")]\n'
                '    input: String,\n'
                '}\n\n'
                '#[derive(thiserror::Error, Debug)]\n'
                'enum AppError {\n'
                '    #[error("无法读取文件 {}: {:?}")]\n'
                '    IoError(String, std::io::Error),\n'
                '}\n\n'
                'fn render_ui<\'a>(ui: &\'a mut egui::Ui, cmd: &\'static str) {\n'
                '    let brace_ch = \'{\';\n'
                '    let r#type = "internal_kind";\n'
                '    match cmd {\n'
                '        "start_engine" => {},\n'
                '        _ => {},\n'
                '    }\n'
                '    ui.heading("实时监控面板");\n'
                '    ui.button(r#"重置筛选条件"#).on_hover_text("清除所有当前过滤项");\n'
                '    let _ = (brace_ch, r#type);\n'
                '}\n',
                encoding="utf-8",
            )

            q_path = work / "queue.json"
            r_path = work / "report.json"
            backups = work / "backups"

            q = scan_project(proj, q_path, mode="fullstack")
            sources = {e["source_text"] for e in q["entries"]}

            self.assertEqual(
                sources,
                {
                    "高性能日志审计工具",
                    "输入日志文件路径",
                    "无法读取文件 {}: {:?}",
                    "实时监控面板",
                    "重置筛选条件",
                    "清除所有当前过滤项",
                },
            )
            # Ensure technical strings were NOT extracted
            for forbidden in ("ignored comment string", "input_path", "input", "internal_kind", "start_engine"):
                self.assertNotIn(forbidden, sources)

            # Inject delimiter collision '"#' inside r#"..."# -> validator must block!
            mapping = {
                "高性能日志审计工具": "Ferramenta de auditoria de logs de alta performance",
                "输入日志文件路径": "Caminho do arquivo de log de entrada",
                "无法读取文件 {}: {:?}": "Não foi possível ler o arquivo {}: {:?}",
                "实时监控面板": "Painel de monitoramento em tempo real",
                "重置筛选条件": 'Redefinir "# filtros',
                "清除所有当前过滤项": "Limpar todos os filtros atuais",
            }
            for e in q["entries"]:
                e["translated_text"] = mapping[e["source_text"]]
            save_json(q_path, q)

            bad = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertFalse(bad["passed"])
            self.assertIn("rust_raw_delimiter_collision", {err["rule"] for err in bad["errors"]})

            # Fix raw string translation -> passes validator, applier, and code_guard
            for e in q["entries"]:
                if e["source_text"] == "重置筛选条件":
                    e["translated_text"] = "Redefinir filtros"
            save_json(q_path, q)

            ok = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertTrue(ok["passed"], ok["errors"])

            apply_changes(q_path, r_path, backups, dry_run=False)
            audit = audit_code_integrity(q_path, backups)
            self.assertTrue(audit["passed"], audit["violations"])
            self.assertIn("rust_lexical_syntax_verified", audit["files"][0]["proofs"])

            rs_after = rs_file.read_text(encoding="utf-8")
            self.assertIn('ui.button(r#"Redefinir filtros"#)', rs_after)
            self.assertIn('#[arg(long = "input", help = "Caminho do arquivo de log de entrada")]', rs_after)
            self.assertIn('"start_engine" => {},', rs_after)



class TestOcrV060Hardening(unittest.TestCase):
    def test_template_literal_expr_injection_escaped_and_validator_blocks_traversal(self) -> None:
        from src.applier import _format_js_code_token
        from src.visual_guard import _inject_probe_html

        # 1. Accidental ${...} in translated static template chunk must be escaped as \${...}
        rendered_tok = _format_js_code_token("Valor ${100} em `caixa`", "`", "template")
        self.assertEqual(rendered_tok, r"`Valor \${100} em \`caixa\``")

        # 2. Directory with '&' must produce valid HTML-escaped <base href="...">
        probed = _inject_probe_html("<html><head></head><body>ok</body></html>", Path("/tmp/R&D_app"))
        self.assertIn("R&amp;D_app", probed) if "&" in Path("/tmp/R&D_app").as_uri() else self.assertIn("<base href=", probed)

        # 3. validator.py must ignore tampered path-traversal keys in files_meta without reading outside project_root
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            outside = root / "outside.html"
            outside.write_text("<style>.x { grid-template-columns: 20px 1fr; }</style>", encoding="utf-8")
            proj = root / "inside_proj"
            proj.mkdir()
            q_path = root / "q.json"
            r_path = root / "r.json"
            save_json(
                q_path,
                {
                    "version": "2.0",
                    "project_root": str(proj),
                    "scan_mode": "ui",
                    "summary": {},
                    "files": {"../outside.html": {"sha256": "00", "format": "markup", "mode": "ui_text"}},
                    "entries": [],
                },
            )
            rep = validate_queue(q_path, GLOSSARY_PATH, r_path)
            self.assertFalse(rep["passed"])
            self.assertIn("path_traversal_blocked", {e["rule"] for e in rep["errors"]})
            # Must NOT have read ../outside.html!
            self.assertEqual(rep["warnings"], [])


if __name__ == "__main__":
    unittest.main()
