"""Testes end-to-end para os novos recursos v2 do BRify:
- Scanner/Applier/CodeGuard fullstack (JS/TS código + locales, Go literais, Markdown, Shell)
- Flexibilidade de plural no glossário do_not_translate
- Guardrails de strings funcionais (regex auto-skip, strings.Contains, strings.Repeat de 1 runa)
- Validação de ordem de verbos Go fmt (%s, %d, %v, %w)
- Sincronização automática de traduções produção -> testes no batcher
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.applier import apply_changes, rollback_backup
from src.batcher import merge_batches, split_batches
from src.code_guard import audit_code_integrity
from src.common import load_json, save_json
from src.scanner import scan_project
from src.validator import validate_queue

ROOT_DIR = Path(__file__).resolve().parent.parent
GLOSSARY_PATH = ROOT_DIR / "config" / "glossary_pt_br.json"


class TestFullstackV2Pipeline(unittest.TestCase):
    def test_fullstack_ts_go_markdown_shell_and_code_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj = tmp_path / "demo_fullstack"
            (proj / "web").mkdir(parents=True)
            (proj / "server").mkdir(parents=True)

            # 1. TSX with JSX markup + JS code strings + template literal + zh-CN locale
            tsx_file = proj / "web" / "page.tsx"
            tsx_orig = (
                'import { toast } from "sonner";\n'
                'const TABS = [{ key: "home", label: "首页" }];\n'
                "export function Page({ count }: { count: number }) {\n"
                '  const dt = new Date().toLocaleString("zh-CN");\n'
                '  const msg = `共找到 ${count} 条漏洞`;\n'
                '  toast.error("保存失败");\n'
                '  return <button title="立即刷新">确认提交</button>;\n'
                "}\n"
            )
            tsx_file.write_text(tsx_orig, encoding="utf-8")

            # 2. Go file with normal error, raw string, struct tag, regex, and comparison
            go_file = proj / "server" / "handler.go"
            go_orig = (
                'package server\n\n'
                'import (\n\t"fmt"\n\t"regexp"\n\t"strings"\n)\n\n'
                'type Item struct {\n\tName string `json:"name"`\n}\n\n'
                'var rx = regexp.MustCompile(`未登录|未授权`)\n\n'
                'func Handle(msg string, id int) string {\n'
                '\tif strings.Contains(msg, "余额不足") {\n'
                '\t\treturn "配额不足"\n'
                '\t}\n'
                '\treturn fmt.Sprintf("任务 #%d 失败：%s", id, msg)\n'
                '}\n'
            )
            go_file.write_text(go_orig, encoding="utf-8")

            # 3. Markdown with frontmatter and fenced code block
            md_file = proj / "README.md"
            md_orig = (
                "---\n"
                "name: demo-skill\n"
                "---\n"
                "# 快速开始\n\n"
                "```bash\n"
                "echo 'keep untouched'\n"
                "```\n\n"
                "请先安装 `Docker` 后运行。\n"
            )
            md_file.write_text(md_orig, encoding="utf-8")

            # 4. Shell script
            sh_file = proj / "start.sh"
            sh_orig = '#!/usr/bin/env bash\nset -e\necho "正在启动服务..."\n'
            sh_file.write_text(sh_orig, encoding="utf-8")

            queue_path = tmp_path / "queue.json"
            report_path = tmp_path / "report.json"
            backups_dir = tmp_path / "backups"

            queue = scan_project(proj, queue_path, mode="fullstack")
            entries = queue["entries"]

            # Regex literal must be auto-skipped with needs_review=True
            regex_entries = [e for e in entries if e["source_text"] == "未登录|未授权"]
            self.assertEqual(len(regex_entries), 1)
            self.assertTrue(regex_entries[0]["skip"])
            self.assertTrue(regex_entries[0]["needs_review"])
            self.assertEqual(regex_entries[0]["review_reason"], "regex_matcher")

            # strings.Contains literal must be flagged needs_review=True
            cmp_entries = [e for e in entries if e["source_text"] == "余额不足"]
            self.assertEqual(len(cmp_entries), 1)
            self.assertTrue(cmp_entries[0]["needs_review"])
            self.assertEqual(cmp_entries[0]["review_reason"], "runtime_comparison_or_key")

            # Locale zh-CN must be auto-suggested as pt-BR
            loc_entries = [e for e in entries if e["mode"] == "locale"]
            self.assertEqual(len(loc_entries), 1)
            self.assertEqual(loc_entries[0]["translated_text"], "pt-BR")

            # Struct tag `json:"name"` and fenced code block must NOT be extracted
            self.assertFalse(any("json:" in e["source_text"] for e in entries))
            self.assertFalse(any("keep untouched" in e["source_text"] for e in entries))

            # Fill translations (skip functional comparison string)
            translations = {
                "首页": "Início",
                "共找到 ": "Encontradas ",
                " 条漏洞": " vulnerabilidades",
                "保存失败": "Falha ao salvar",
                "立即刷新": "Atualizar agora",
                "确认提交": "Confirmar envio",
                "配额不足": "Cota insuficiente",
                "任务 #%d 失败：%s": "Falha na tarefa #%d: %s",
                "快速开始": "Início rápido",
                "请先安装 `Docker` 后运行。": "Instale o `Docker` antes de executar.",
                "正在启动服务...": "Iniciando serviço...",
            }
            for e in entries:
                if e["source_text"] == "余额不足":
                    e["skip"] = True
                elif e["source_text"] in translations:
                    e["translated_text"] = translations[e["source_text"]]
            save_json(queue_path, queue)

            report = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
            self.assertTrue(report["passed"], msg=str(report["errors"]))

            res = apply_changes(queue_path, report_path, backups_dir, dry_run=False)
            self.assertEqual(res["files_affected"], 4)

            audit = audit_code_integrity(queue_path, backups_dir)
            self.assertTrue(audit["passed"], msg=str(audit["violations"]))
            self.assertFalse(audit["code_logic_altered"])
            self.assertEqual(audit["non_translation_bytes_changed"], 0)

            # Verify translated contents
            tsx_new = tsx_file.read_text(encoding="utf-8")
            self.assertIn('label: "Início"', tsx_new)
            self.assertIn('toLocaleString("pt-BR")', tsx_new)
            self.assertIn("`Encontradas ${count} vulnerabilidades`", tsx_new)
            self.assertIn('toast.error("Falha ao salvar")', tsx_new)

            go_new = go_file.read_text(encoding="utf-8")
            self.assertIn('`json:"name"`', go_new)
            self.assertIn("regexp.MustCompile(`未登录|未授权`)", go_new)
            self.assertIn('strings.Contains(msg, "余额不足")', go_new)
            self.assertIn('fmt.Sprintf("Falha na tarefa #%d: %s", id, msg)', go_new)

            md_new = md_file.read_text(encoding="utf-8")
            self.assertIn("# Início rápido", md_new)
            self.assertIn("echo 'keep untouched'", md_new)
            self.assertIn("Instale o `Docker` antes de executar.", md_new)

            # Rollback must restore byte-for-byte
            rollback_backup(backups_dir, res["backup_id"])
            self.assertEqual(tsx_file.read_text(encoding="utf-8"), tsx_orig)
            self.assertEqual(go_file.read_text(encoding="utf-8"), go_orig)
            self.assertEqual(md_file.read_text(encoding="utf-8"), md_orig)
            self.assertEqual(sh_file.read_text(encoding="utf-8"), sh_orig)

    def test_glossary_plurals_go_fmt_order_and_rune_repeat_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj = tmp_path / "guards"
            proj.mkdir()

            go_file = proj / "check.go"
            go_file.write_text(
                'package check\n\n'
                'import (\n\t"fmt"\n\t"strings"\n)\n\n'
                'func F(n int, s string) string {\n'
                '\t_ = strings.Repeat("界", 10)\n'
                '\treturn fmt.Sprintf("消耗 Token：%d，URL：%s", n, s)\n'
                '}\n',
                encoding="utf-8",
            )

            queue_path = tmp_path / "queue.json"
            report_path = tmp_path / "report.json"
            queue = scan_project(proj, queue_path, mode="ui", include_code=True)

            # 1. Plural Tokens / URLs must PASS strict glossary, while swapped %s/%d and multi-rune Repeat must FAIL
            for e in queue["entries"]:
                if e["source_text"] == "界":
                    e["translated_text"] = "Limite"  # breaks 1-rune Repeat invariant!
                else:
                    e["translated_text"] = "Consumo de Tokens: %s, URLs: %d"  # swapped %s/%d!
            save_json(queue_path, queue)

            bad = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
            rules = {err["rule"] for err in bad["errors"]}
            self.assertIn("rune_length_invariant_broken", rules)
            self.assertIn("go_fmt_verb_mismatch", rules)
            self.assertNotIn("glossary_dnt_translated", rules)  # Tokens & URLs accepted!

            # 2. Fix both -> passes cleanly
            for e in queue["entries"]:
                if e["source_text"] == "界":
                    e["translated_text"] = "é"
                else:
                    e["translated_text"] = "Consumo de Tokens: %d, URLs: %s"
            save_json(queue_path, queue)

            good = validate_queue(queue_path, GLOSSARY_PATH, report_path, strict_glossary=True)
            self.assertTrue(good["passed"], msg=str(good["errors"]))

    def test_batcher_syncs_production_translations_into_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proj = tmp_path / "sync_proj"
            proj.mkdir()
            (proj / "app.go").write_text(
                'package app\nfunc Err() string { return "任务不存在" }\n',
                encoding="utf-8",
            )
            (proj / "app_test.go").write_text(
                'package app\nimport "testing"\nfunc TestErr(t *testing.T) { _ = "任务不存在" }\n',
                encoding="utf-8",
            )

            queue_path = tmp_path / "queue.json"
            batches_dir = tmp_path / "batches"
            mem_path = tmp_path / "memory.json"

            scan_project(proj, queue_path, mode="ui", include_code=True, include_tests=True)
            split_res = split_batches(queue_path, batches_dir, GLOSSARY_PATH, mem_path, batch_size=20)
            self.assertEqual(split_res["unique_to_translate"], 1)

            batch_file = batches_dir / "batch_001.json"
            batch = load_json(batch_file)
            batch["items"][0]["translated_text"] = "Tarefa não encontrada"
            save_json(batch_file, batch)

            merge_res = merge_batches(queue_path, batches_dir)
            self.assertEqual(merge_res["remaining_untranslated"], 0)
            q = load_json(queue_path)
            self.assertTrue(all(e["translated_text"] == "Tarefa não encontrada" for e in q["entries"]))


if __name__ == "__main__":
    unittest.main()
