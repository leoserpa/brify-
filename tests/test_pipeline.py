"""Testes ponta a ponta e de guardrails de segurança do pipeline de tradução."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.applier import SafetyError, apply_changes, rollback_backup
from src.common import load_json, save_json, sha256_file
from src.scanner import scan_project
from src.validator import validate_queue

GLOSSARY_PATH = Path(__file__).resolve().parent.parent / "config" / "glossary_pt_br.json"


class TestI18nPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "chinese_app"
        self.work = self.root / "work"
        (self.project / "locales").mkdir(parents=True)
        (self.project / "src").mkdir(parents=True)

        self.zh_file = self.project / "locales" / "zh-CN.json"
        self.zh_data = {
            "app": {
                "title": "欢迎使用 Dashboard",
                "greeting": "你好 {{username}}，你有 <b>{count}</b> 条新消息",
            },
            "auth.login.button": "点击 Login 登录并获取 API Token",
            "actions": {
                "save": "保存更改",
                "cancel": "取消",
            },
            "meta": {
                "url": "https://example.com",
                "color": "#ff00aa",
                "version": "1.0.0",
            },
        }
        self.zh_file.write_text(
            json.dumps(self.zh_data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        # Code file that must NEVER be touched when i18n exists
        self.code_file = self.project / "src" / "app.js"
        self.code_file.write_text(
            'export function start() { return "Hello World"; }\n',
            encoding="utf-8",
        )
        self.orig_zh_hash = sha256_file(self.zh_file)
        self.orig_code_hash = sha256_file(self.code_file)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_chinese_i18n_in_place_apply_and_rollback(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"

        queue = scan_project(self.project, queue_path, mode="auto")
        self.assertEqual(queue["scan_mode"], "i18n")
        # Code file must NOT be scanned in auto mode when i18n exists
        self.assertNotIn("src/app.js", queue["files"])
        # URLs, hex colors, and version strings must be skipped automatically
        sources = [e["source_text"] for e in queue["entries"]]
        self.assertNotIn("https://example.com", sources)
        self.assertNotIn("#ff00aa", sources)
        self.assertNotIn("1.0.0", sources)
        self.assertEqual(len(queue["entries"]), 5)

        # Simulate Agente 02 translating the queue naturally into PT-BR
        translations = {
            "欢迎使用 Dashboard": "Bem-vindo ao Dashboard",
            "你好 {{username}}，你有 <b>{count}</b> 条新消息": "Olá {{username}}, você tem <b>{count}</b> novas mensagens",
            "点击 Login 登录并获取 API Token": "Clique em Login para entrar e obter o API Token",
            "保存更改": "Salvar alterações",
            "取消": "Cancelar",
        }
        for entry in queue["entries"]:
            entry["translated_text"] = translations[entry["source_text"]]
        save_json(queue_path, queue)

        # Agente 03 validates strictly
        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Unexpected errors: {report['errors']}")
        self.assertEqual(report["error_count"], 0)

        # Agente 04 dry-run must NOT modify any file
        dry = apply_changes(queue_path, report_path, backups_dir, i18n_mode="in-place", dry_run=True)
        self.assertEqual(dry["mode"], "dry-run")
        self.assertEqual(sha256_file(self.zh_file), self.orig_zh_hash)
        self.assertEqual(sha256_file(self.code_file), self.orig_code_hash)

        # Agente 04 apply
        applied = apply_changes(queue_path, report_path, backups_dir, i18n_mode="in-place", dry_run=False)
        self.assertEqual(applied["mode"], "applied")

        # Verify code file was NEVER touched
        self.assertEqual(sha256_file(self.code_file), self.orig_code_hash)

        # Verify JSON structure, dot-keys, non-translatable metadata, and PT-BR values
        updated = load_json(self.zh_file)
        self.assertEqual(updated["app"]["title"], "Bem-vindo ao Dashboard")
        self.assertEqual(
            updated["app"]["greeting"],
            "Olá {{username}}, você tem <b>{count}</b> novas mensagens",
        )
        self.assertEqual(
            updated["auth.login.button"],
            "Clique em Login para entrar e obter o API Token",
        )
        self.assertEqual(updated["meta"], self.zh_data["meta"])

        # Rollback must restore byte-for-byte original file
        rb = rollback_backup(backups_dir)
        self.assertEqual(rb["restored_files"], ["locales/zh-CN.json"])
        self.assertEqual(sha256_file(self.zh_file), self.orig_zh_hash)

    def test_chinese_i18n_create_pt_br_and_rollback(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"

        queue = scan_project(self.project, queue_path, mode="auto")
        translations = {
            "欢迎使用 Dashboard": "Bem-vindo ao Dashboard",
            "你好 {{username}}，你有 <b>{count}</b> 条新消息": "Olá {{username}}, você tem <b>{count}</b> novas mensagens",
            "点击 Login 登录并获取 API Token": "Clique em Login para entrar e obter o API Token",
            "保存更改": "Salvar alterações",
            "取消": "Cancelar",
        }
        for entry in queue["entries"]:
            entry["translated_text"] = translations[entry["source_text"]]
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"])

        apply_changes(queue_path, report_path, backups_dir, i18n_mode="create-pt-br", dry_run=False)
        pt_file = self.project / "locales" / "pt-BR.json"
        self.assertTrue(pt_file.is_file())
        # Original zh-CN.json must remain untouched
        self.assertEqual(sha256_file(self.zh_file), self.orig_zh_hash)
        self.assertEqual(load_json(pt_file)["actions"]["save"], "Salvar alterações")

        # Rollback removes newly created pt-BR.json
        rb = rollback_backup(backups_dir)
        self.assertEqual(rb["removed_files"], ["locales/pt-BR.json"])
        self.assertFalse(pt_file.exists())


class TestHardcodedUIPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "web_ui_app"
        self.work = self.root / "work"
        (self.project / "src").mkdir(parents=True)

        self.tsx_file = self.project / "src" / "Panel.tsx"
        self.tsx_content = (
            'import React, { useState } from "react";\n'
            "\n"
            "// Save changes helper comment\n"
            "export function Panel() {\n"
            '  const [items, setItems] = useState<string[]>(["internal_id"]);\n'
            "  const isValid = items.length > 0 && items.length < 10;\n"
            '  const rawHtml = "<div>Internal JS string</div>";\n'
            "  return (\n"
            '    <div className="panel-wrapper" data-testid="main-panel">\n'
            "      <h1>Welcome to Dashboard</h1>\n"
            '      <input type="text" placeholder="Enter your API Token" />\n'
            '      <button title="Save changes" onClick={() => setItems([])}>\n'
            "        Save changes\n"
            "      </button>\n"
            "    </div>\n"
            "  );\n"
            "}\n"
        )
        self.tsx_file.write_text(self.tsx_content, encoding="utf-8")

        self.vue_file = self.project / "src" / "Card.vue"
        self.vue_content = (
            "<template>\n"
            '  <section class="card">\n'
            "    <h2>设置中心</h2>\n"
            '    <button aria-label="Close modal">关闭</button>\n'
            "  </section>\n"
            "</template>\n"
            "\n"
            "<script setup>\n"
            'const secretMessage = "Do not translate script variables";\n'
            "</script>\n"
            "\n"
            "<style scoped>\n"
            '.card::after { content: "Do not translate CSS"; }\n'
            "</style>\n"
        )
        self.vue_file.write_text(self.vue_content, encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_tsx_and_vue_surgical_translation_preserves_all_code(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"

        orig_tsx_hash = sha256_file(self.tsx_file)
        orig_vue_hash = sha256_file(self.vue_file)

        queue = scan_project(self.project, queue_path, mode="auto")
        self.assertEqual(queue["scan_mode"], "ui")

        extracted_sources = [e["source_text"] for e in queue["entries"]]
        # Must extract ONLY visible UI text and safe UI attributes
        self.assertIn("Welcome to Dashboard", extracted_sources)
        self.assertIn("Enter your API Token", extracted_sources)
        self.assertIn("Save changes", extracted_sources)
        self.assertIn("设置中心", extracted_sources)
        self.assertIn("Close modal", extracted_sources)
        self.assertIn("关闭", extracted_sources)

        # Must NEVER extract TS generics, JS logic, comments, CSS, <script>, <style>, or testids
        for forbidden in [
            "internal_id",
            "panel-wrapper",
            "main-panel",
            "Do not translate script variables",
            "Do not translate CSS",
            "Save changes helper comment",
            "Internal JS string",
        ]:
            self.assertNotIn(forbidden, extracted_sources)

        translations = {
            "Welcome to Dashboard": "Bem-vindo ao Dashboard",
            "Enter your API Token": 'Digite seu "API Token"',
            "Save changes": "Salvar alterações",
            "设置中心": "Central de Configurações",
            "Close modal": "Fechar janela",
            "关闭": "Fechar",
        }
        for entry in queue["entries"]:
            entry["translated_text"] = translations[entry["source_text"]]
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Errors: {report['errors']}")

        apply_changes(queue_path, report_path, backups_dir, dry_run=False)

        new_tsx = self.tsx_file.read_text(encoding="utf-8")
        new_vue = self.vue_file.read_text(encoding="utf-8")

        # Verify ALL JS/TS logic and structure remained 100% intact
        self.assertIn('const [items, setItems] = useState<string[]>(["internal_id"]);', new_tsx)
        self.assertIn("const isValid = items.length > 0 && items.length < 10;", new_tsx)
        self.assertIn('className="panel-wrapper" data-testid="main-panel"', new_tsx)
        self.assertIn("onClick={() => setItems([])}", new_tsx)

        # Verify UI translations applied cleanly (including quote escaping in attribute!)
        self.assertIn("<h1>Bem-vindo ao Dashboard</h1>", new_tsx)
        self.assertIn('placeholder="Digite seu &quot;API Token&quot;"', new_tsx)
        self.assertIn('title="Salvar alterações"', new_tsx)
        self.assertIn("        Salvar alterações\n", new_tsx)

        # Verify Vue <script> and <style> untouched and <template> translated
        self.assertIn("<h2>Central de Configurações</h2>", new_vue)
        self.assertIn('<button aria-label="Fechar janela">Fechar</button>', new_vue)
        self.assertIn('const secretMessage = "Do not translate script variables";', new_vue)
        self.assertIn('.card::after { content: "Do not translate CSS"; }', new_vue)

        # Rollback restores exact byte-for-byte hashes
        rollback_backup(backups_dir)
        self.assertEqual(sha256_file(self.tsx_file), orig_tsx_hash)
        self.assertEqual(sha256_file(self.vue_file), orig_vue_hash)


class TestSecurityGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "guardrail_app"
        self.work = self.root / "work"
        (self.project / "locales").mkdir(parents=True)

        self.en_file = self.project / "locales" / "en.json"
        self.en_file.write_text(
            json.dumps(
                {
                    "welcome": "Hello {name}, open your <b>Dashboard</b> with %s",
                    "cn": "连接失败",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_validator_blocks_broken_placeholders_tags_cjk_and_dnt(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"

        queue = scan_project(self.project, queue_path, mode="i18n")
        # Intentionally break placeholder {name}, tag <b>, glossary term Dashboard, and leave CJK
        for e in queue["entries"]:
            if e["key_path"] == ["welcome"]:
                e["translated_text"] = "Olá {nome}, abra seu <i>Painel</i>"
            else:
                e["translated_text"] = "Falha de 连接"
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertFalse(report["passed"])
        rules = {err["rule"] for err in report["errors"]}
        self.assertIn("placeholder_mismatch", rules)
        self.assertIn("html_tag_mismatch", rules)
        self.assertIn("glossary_dnt_translated", rules)
        self.assertIn("residual_cjk", rules)

    def test_applier_blocks_without_valid_certificate_or_after_tampering(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"

        queue = scan_project(self.project, queue_path, mode="i18n")
        for e in queue["entries"]:
            if e["key_path"] == ["welcome"]:
                e["translated_text"] = "Olá {name}, abra seu <b>Dashboard</b> com %s"
            else:
                e["translated_text"] = "Falha na conexão"
        save_json(queue_path, queue)

        # 1. Must refuse if validator was never run
        with self.assertRaises(SafetyError):
            apply_changes(queue_path, report_path, backups_dir, dry_run=False)

        # Validate properly
        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"])

        # 2. Tamper with queue AFTER validation -> must refuse!
        queue["entries"][1]["translated_text"] = "Texto adulterado"
        save_json(queue_path, queue)
        with self.assertRaises(SafetyError):
            apply_changes(queue_path, report_path, backups_dir, dry_run=False)

        # Re-validate after change
        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"])

        # 3. Modify target file AFTER scan -> must refuse!
        self.en_file.write_text('{"welcome": "changed"}\n', encoding="utf-8")
        with self.assertRaises(SafetyError):
            apply_changes(queue_path, report_path, backups_dir, dry_run=False)


class TestPoAndAndroidXml(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "multi_format"
        self.work = self.root / "work"
        (self.project / "res" / "values").mkdir(parents=True)
        (self.project / "po").mkdir(parents=True)

        self.xml_file = self.project / "res" / "values" / "strings.xml"
        self.xml_file.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<resources>\n"
            '    <string name="app_name">My Dashboard</string>\n'
            '    <string name="welcome">Hello %s</string>\n'
            "</resources>\n",
            encoding="utf-8",
        )

        self.po_file = self.project / "po" / "messages.po"
        self.po_file.write_text(
            'msgid ""\n'
            'msgstr "Content-Type: text/plain; charset=UTF-8\\n"\n'
            "\n"
            'msgid "Save changes"\n'
            'msgstr ""\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_android_xml_and_po_roundtrip(self) -> None:
        queue_path = self.work / "translation_queue.json"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"

        orig_xml = sha256_file(self.xml_file)
        orig_po = sha256_file(self.po_file)

        queue = scan_project(self.project, queue_path, mode="i18n")
        self.assertEqual(len(queue["entries"]), 3)

        mapping = {
            "My Dashboard": "Meu Dashboard",
            "Hello %s": "Olá %s",
            "Save changes": "Salvar alterações",
        }
        for e in queue["entries"]:
            e["translated_text"] = mapping[e["source_text"]]
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Errors: {report['errors']}")

        apply_changes(queue_path, report_path, backups_dir, dry_run=False)

        self.assertIn('<string name="app_name">Meu Dashboard</string>', self.xml_file.read_text(encoding="utf-8"))
        self.assertIn('<string name="welcome">Olá %s</string>', self.xml_file.read_text(encoding="utf-8"))
        self.assertIn('msgstr "Salvar alterações"', self.po_file.read_text(encoding="utf-8"))

        rollback_backup(backups_dir)
        self.assertEqual(sha256_file(self.xml_file), orig_xml)
        self.assertEqual(sha256_file(self.po_file), orig_po)


class TestOcrHardeningFixes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_path_traversal_blocked_and_non_utf8_i18n_skipped_safely(self) -> None:
        from src.common import safe_resolve_under

        # 1. Path traversal must be blocked
        with self.assertRaises(ValueError):
            safe_resolve_under(self.root, "../../etc/passwd")
        with self.assertRaises(ValueError):
            safe_resolve_under(self.root, "/etc/passwd")

        # 2. Rollback with traversal backup_id must raise SafetyError
        backups = self.root / "backups"
        (backups / "20260101_000000").mkdir(parents=True)
        (backups / "20260101_000000" / "manifest.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(SafetyError):
            rollback_backup(backups, backup_id="../../etc")

        # 3. Legacy non-UTF-8 (GBK) i18n file must be skipped cleanly without crashing scan_project
        project = self.root / "legacy_i18n"
        (project / "locales").mkdir(parents=True)
        (project / "locales" / "en.properties").write_bytes(b"greeting = Hello\n")
        (project / "locales" / "zh.properties").write_bytes("title = 中文标题\n".encode("gbk"))

        q_path = self.root / "q.json"
        queue = scan_project(project, q_path, mode="i18n")
        self.assertEqual(queue["summary"]["total_entries"], 1)
        self.assertEqual(queue["entries"][0]["source_text"], "Hello")


if __name__ == "__main__":
    unittest.main()


class TestBatcherMemoryAndAutoRollback(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "batch_app"
        self.work = self.root / "work"
        (self.project / "locales").mkdir(parents=True)
        self.work.mkdir(parents=True)

        self.locale_file = self.project / "locales" / "zh-CN.json"
        self.locale_file.write_text(
            json.dumps(
                {
                    "btn1": "保存",
                    "btn2": "保存",
                    "report1": "生成报告",
                    "report2": "生成报告",
                    "report3": "生成报告",
                    "export_pdf": "导出 PDF 文档",
                    "sync_cloud": "同步 Cloud 数据",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        self.memory_path = self.work / "memory.json"
        self.memory_path.write_text(
            json.dumps({"version": "1.0", "entries": {"保存": "Salvar"}}, ensure_ascii=False),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dedup_memory_batches_merge_learn_and_auto_rollback(self) -> None:
        from src.batcher import learn_memory, merge_batches, split_batches

        queue_path = self.work / "translation_queue.json"
        batches_dir = self.work / "batches"
        report_path = self.work / "validation_report.json"
        backups_dir = self.work / "backups"
        orig_hash = sha256_file(self.locale_file)

        scan_project(self.project, queue_path, mode="i18n")

        # Split with batch_size=2: "保存" (2x) from memory, 3 unique texts -> 2 batches (2 + 1)
        split_res = split_batches(queue_path, batches_dir, GLOSSARY_PATH, self.memory_path, batch_size=2)
        self.assertEqual(split_res["memory_hits"], 2)
        self.assertEqual(split_res["unique_to_translate"], 3)
        self.assertEqual(split_res["batch_count"], 2)

        # Translate the 2 batches
        tr = {
            "生成报告": "Gerar relatório",
            "导出 PDF 文档": "Exportar documento PDF",
            "同步 Cloud 数据": "Sincronizar dados da Cloud",
        }
        for bp in sorted(batches_dir.glob("batch_*.json")):
            b = load_json(bp)
            for item in b["items"]:
                item["translated_text"] = tr[item["source_text"]]
            save_json(bp, b)

        merge_res = merge_batches(queue_path, batches_dir)
        self.assertEqual(merge_res["remaining_untranslated"], 0)
        self.assertEqual(merge_res["entries_updated"], 5)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Errors: {report['errors']}")

        # Test AUTO-ROLLBACK when --verify-cmd fails!
        with self.assertRaises(SafetyError):
            apply_changes(
                queue_path,
                report_path,
                backups_dir,
                dry_run=False,
                verify_cmd="python3 -c 'import sys; sys.exit(1)'",
            )
        # File MUST be byte-for-byte identical to original after auto-rollback!
        self.assertEqual(sha256_file(self.locale_file), orig_hash)

        # Now apply with passing verify_cmd
        applied = apply_changes(
            queue_path,
            report_path,
            backups_dir,
            dry_run=False,
            verify_cmd="python3 -c 'import json; json.load(open(\"locales/zh-CN.json\"))'",
        )
        self.assertEqual(applied["mode"], "applied")
        updated = load_json(self.locale_file)
        self.assertEqual(updated["btn1"], "Salvar")
        self.assertEqual(updated["btn2"], "Salvar")
        self.assertEqual(updated["report1"], "Gerar relatório")
        self.assertEqual(updated["report2"], "Gerar relatório")
        self.assertEqual(updated["report3"], "Gerar relatório")

        # Learn new verified entries into memory
        learned = learn_memory(queue_path, report_path, self.memory_path)
        self.assertEqual(learned["added"], 3)
        mem = load_json(self.memory_path)["entries"]
        self.assertEqual(mem["生成报告"], "Gerar relatório")


class TestNewFormatsAndLengthGuard(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.work = self.root / "work"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_ts_yaml_properties_i18n_formats(self) -> None:
        project = self.root / "multi_i18n"
        (project / "locales").mkdir(parents=True)

        ts_file = project / "locales" / "zh-CN.ts"
        ts_file.write_text(
            "export default {\n"
            "  title: 'AI 控制台 Dashboard',\n"
            "  // comment must remain\n"
            "  confirm: \"确认操作\",\n"
            "};\n",
            encoding="utf-8",
        )

        yml_file = project / "locales" / "en.yml"
        yml_file.write_text(
            "# App translations\n"
            "app:\n"
            "  heading: Welcome to Dashboard\n"
            '  status: "System ready"\n'
            "  enabled: true\n",
            encoding="utf-8",
        )

        prop_file = project / "locales" / "messages_en.properties"
        prop_file.write_text(
            "# Java i18n\n"
            "login.title = Sign in to your account\n",
            encoding="utf-8",
        )

        orig_ts = sha256_file(ts_file)
        orig_yml = sha256_file(yml_file)
        orig_prop = sha256_file(prop_file)

        queue_path = self.work / "q_i18n.json"
        report_path = self.work / "r_i18n.json"
        backups_dir = self.work / "b_i18n"

        queue = scan_project(project, queue_path, mode="i18n")
        tr = {
            "AI 控制台 Dashboard": "Console de IA 'Dashboard'",
            "确认操作": "Confirmar ação",
            "Welcome to Dashboard": "Aviso: Bem-vindo ao Dashboard",
            "System ready": "Sistema pronto",
            "Sign in to your account": "Entre na sua conta",
        }
        self.assertEqual(len(queue["entries"]), 5)
        for e in queue["entries"]:
            e["translated_text"] = tr[e["source_text"]]
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Errors: {report['errors']}")

        apply_changes(queue_path, report_path, backups_dir, dry_run=False)

        self.assertIn(r"title: 'Console de IA \'Dashboard\'',", ts_file.read_text(encoding="utf-8"))
        self.assertIn('heading: "Aviso: Bem-vindo ao Dashboard"', yml_file.read_text(encoding="utf-8"))
        self.assertIn("enabled: true", yml_file.read_text(encoding="utf-8"))
        self.assertIn("login.title = Entre na sua conta", prop_file.read_text(encoding="utf-8"))

        rollback_backup(backups_dir)
        self.assertEqual(sha256_file(ts_file), orig_ts)
        self.assertEqual(sha256_file(yml_file), orig_yml)
        self.assertEqual(sha256_file(prop_file), orig_prop)

    def test_python_gradio_streamlit_ast_and_length_warning(self) -> None:
        project = self.root / "py_ai_app"
        project.mkdir(parents=True)
        py_file = project / "app.py"
        py_file.write_text(
            "import gradio as gr\n"
            "import streamlit as st\n"
            "\n"
            'API_SECRET = "never_touch_this"\n'
            "def run_model(user):\n"
            '    return f"Hello {user}"\n'
            "\n"
            'st.title("AI Image Generator")\n'
            'btn = gr.Button("Save")\n'
            'inp = gr.Textbox(label="Prompt", placeholder="Enter your prompt here")\n',
            encoding="utf-8",
        )
        orig_py = sha256_file(py_file)

        queue_path = self.work / "q_py.json"
        report_path = self.work / "r_py.json"
        backups_dir = self.work / "b_py"

        queue = scan_project(project, queue_path, mode="auto")
        self.assertEqual(queue["scan_mode"], "ui")
        sources = [e["source_text"] for e in queue["entries"]]
        self.assertIn("AI Image Generator", sources)
        self.assertIn("Save", sources)
        self.assertIn("Prompt", sources)
        self.assertIn("Enter your prompt here", sources)
        self.assertNotIn("never_touch_this", sources)

        # Intentionally make "Save" overly long to verify ui_length_overflow warning
        tr = {
            "AI Image Generator": "Gerador de Imagens com IA",
            "Save": "Clique aqui para salvar absolutamente todas as alterações agora",
            "Prompt": "Prompt",
            "Enter your prompt here": 'Digite seu "Prompt" aqui',
        }
        for e in queue["entries"]:
            e["translated_text"] = tr[e["source_text"]]
        save_json(queue_path, queue)

        report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(report["passed"], msg=f"Errors: {report['errors']}")
        warn_rules = {w["rule"] for w in report["warnings"]}
        self.assertIn("ui_length_overflow", warn_rules)

        # Apply with real Python compile check
        apply_changes(
            queue_path,
            report_path,
            backups_dir,
            dry_run=False,
            verify_cmd="python3 -m py_compile app.py",
        )
        new_py = py_file.read_text(encoding="utf-8")
        self.assertIn('API_SECRET = "never_touch_this"', new_py)
        self.assertIn('st.title("Gerador de Imagens com IA")', new_py)
        self.assertIn(r'placeholder="Digite seu \"Prompt\" aqui"', new_py)

        rollback_backup(backups_dir)
        self.assertEqual(sha256_file(py_file), orig_py)


class TestCodeIntegrityReviewer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "audit_app"
        self.work = self.root / "work"
        (self.project / "locales").mkdir(parents=True)
        (self.project / "src").mkdir(parents=True)

        self.json_file = self.project / "locales" / "en.json"
        self.json_file.write_text(
            json.dumps({"title": "Welcome", "version": "1.0.0"}, indent=2) + "\n",
            encoding="utf-8",
        )

        self.tsx_file = self.project / "src" / "App.tsx"
        self.tsx_file.write_text(
            "export function App(n: number) {\n"
            "  const ok = n > 0;\n"
            "  return <button>Save</button>;\n"
            "}\n",
            encoding="utf-8",
        )

        # Tricky edge case: "Save" appears BOTH in Python business logic AND in gr.Button("Save")!
        self.py_file = self.project / "src" / "gui.py"
        self.py_file.write_text(
            "import gradio as gr\n"
            "def handle(action):\n"
            '    if action == "Save":\n'
            "        return 1\n"
            "    return 0\n"
            'btn = gr.Button("Save")\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_code_guard_passes_clean_and_catches_one_byte_code_tampering(self) -> None:
        from src.code_guard import audit_code_integrity

        queue_path = self.work / "q.json"
        report_path = self.work / "r.json"
        audit_path = self.work / "audit.json"
        backups_dir = self.work / "backups"

        orig_json_hash = sha256_file(self.json_file)
        orig_tsx_hash = sha256_file(self.tsx_file)
        orig_py_hash = sha256_file(self.py_file)

        queue = scan_project(self.project, queue_path, mode="all")
        tr = {"Welcome": "Bem-vindo", "Save": "Salvar"}
        for e in queue["entries"]:
            e["translated_text"] = tr[e["source_text"]]
        save_json(queue_path, queue)

        val = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
        self.assertTrue(val["passed"], msg=f"Errors: {val['errors']}")

        applied = apply_changes(queue_path, report_path, backups_dir, dry_run=False)
        self.assertEqual(applied["mode"], "applied")

        # Confirm Python logic "if action == \"Save\":" stayed untouched while gr.Button("Salvar") changed!
        py_after = self.py_file.read_text(encoding="utf-8")
        self.assertIn('if action == "Save":', py_after)
        self.assertIn('btn = gr.Button("Salvar")', py_after)

        # 1. Clean audit must PASS with mathematical proofs on all 3 files
        clean_audit = audit_code_integrity(queue_path, backups_dir, audit_path, backup_id=applied["backup_id"])
        self.assertTrue(clean_audit["passed"], msg=f"Violations: {clean_audit['violations']}")
        self.assertFalse(clean_audit["code_logic_altered"])
        self.assertEqual(clean_audit["non_translation_bytes_changed"], 0)
        proofs_by_file = {f["file"]: f["proofs"] for f in clean_audit["files"]}
        self.assertIn("json_schema_isomorphic_100pct", proofs_by_file["locales/en.json"])
        self.assertIn("non_translation_bytes_identical_100pct", proofs_by_file["src/App.tsx"])
        self.assertIn("python_ast_isomorphic_100pct", proofs_by_file["src/gui.py"])

        # 2. Secretly tamper 1 byte of logic in Python, 1 byte in TSX, and 1 metadata value in JSON
        self.py_file.write_text(py_after.replace("return 1", "return 2"), encoding="utf-8")
        self.tsx_file.write_text(
            self.tsx_file.read_text(encoding="utf-8").replace("n > 0", "n > 1"),
            encoding="utf-8",
        )
        self.json_file.write_text(
            self.json_file.read_text(encoding="utf-8").replace("1.0.0", "2.0.0"),
            encoding="utf-8",
        )

        # Code guard MUST detect ALL 3 violations!
        tampered_audit = audit_code_integrity(queue_path, backups_dir, audit_path, backup_id=applied["backup_id"])
        self.assertFalse(tampered_audit["passed"])
        self.assertTrue(tampered_audit["code_logic_altered"])
        violated_files = {v["file"] for v in tampered_audit["violations"]}
        self.assertEqual(violated_files, {"locales/en.json", "src/App.tsx", "src/gui.py"})

        # Rollback restores all 3 files byte-for-byte
        rollback_backup(backups_dir, backup_id=applied["backup_id"])
        self.assertEqual(sha256_file(self.json_file), orig_json_hash)
        self.assertEqual(sha256_file(self.tsx_file), orig_tsx_hash)
        self.assertEqual(sha256_file(self.py_file), orig_py_hash)
