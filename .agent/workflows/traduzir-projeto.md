---
description: Traduz com segurança máxima a interface gráfica (UI/i18n) ou projetos fullstack do GitHub para PT-BR com 6 agentes, memória incremental, auto-rollback, prova matemática de 0 código alterado e auditoria visual DOM
---

# Workflow: Tradução Segura de Software para PT-BR (6 Agentes)

Orquestra os **6 agentes especializados** em sequência estrita para garantir **risco zero de quebrar o código**, **100% de consistência**, **prova matemática de que nenhuma lógica foi alterada** e **layout visual íntegro sem textos sobrepostos**.

## Passo 1 — Extração + Inspeção i18n + Memória Incremental + Lotes (Agente 01: `.agent/agents/01-extrator.md`)
1. Peça o caminho do projeto baixado do GitHub (se ainda não informado).
2. Inspecione o registro i18n (somente leitura) e escaneie o projeto (`--mode auto` para UI/i18n, ou `--mode fullstack` para incluir código JS/TS, Go, Python CLI, CSS `content:`, Markdown, `.sh` e locales):
```bash
python3 src/i18n_inspector.py "<CAMINHO_DO_PROJETO>"
python3 src/scanner.py "<CAMINHO_DO_PROJETO>"
python3 src/batcher.py split --batch-size 60
```
3. Informe o resumo: modo detectado, recomendação do `i18n_inspector` (`in-place` vs `create-pt-br`), textos reaproveitados pela Memória + Catálogo Incremental, itens com `needs_review` e quantidade de lotes.

## Passo 2 — Tradução PT-BR em Lotes (Agente 02: `.agent/agents/02-tradutor-ptbr.md`)
1. Leia `config/glossary_pt_br.json`.
2. Traduza cada `work/batches/batch_XXX.json` um por vez, preenchendo somente `translated_text` (ou `skip: true`), preservando placeholders, tags HTML inline (inclusive o conteúdo exato dentro de `<code>...</code>`) e todos os termos de `do_not_translate`.
3. Mescle os lotes de volta para a fila principal (100% de consistência):
```bash
python3 src/batcher.py merge
```

## Passo 3 — Auditoria QA (Agente 03: `.agent/agents/03-auditor-qa.md`)
1. Execute o validador rigoroso:
```bash
python3 src/validator.py --strict-glossary
```
2. Corrija quaisquer erros (como `html_code_span_mismatch` ou `placeholder_mismatch`) e encurte avisos de `ui_length_overflow` / `narrow_fixed_grid_column` até atingir `Status: APROVADO` (0 erros).

## Passo 4 — Preview e Aplicação com Auto-Rollback (Agente 04: `.agent/agents/04-aplicador.md`)
1. Execute obrigatoriamente o preview sem modificar arquivos:
```bash
python3 src/applier.py --dry-run
```
2. Apresente o resumo e diff ao usuário e confirme a aplicação (usando o `--i18n-mode` recomendado pelo `i18n_inspector`).
3. Aplique com backup automático e verificação pós-escrita (com `--verify-cmd` quando o projeto tiver build/typecheck):
```bash
python3 src/applier.py --apply
```

## Passo 5 — Revisão Matemática de Integridade de Código (Agente 05: `.agent/agents/05-revisor-integridade.md`)
1. Execute o revisor independente que prova matematicamente que **0 bytes de código/lógica** foram alterados:
```bash
python3 src/code_guard.py --auto-rollback
```

## Passo 6 — Auditoria Visual DOM & CSS + Aprendizado Incremental (Agente 06: `.agent/agents/06-auditor-visual.md`)
1. Quando houver páginas `.html`/`.htm` traduzidas, execute o auditor visual headless para confirmar zero textos sobrepostos (`sibling_text_overlap`) e zero CJK residual visível:
```bash
python3 src/visual_guard.py
```
2. Após `code_guard` e `visual_guard` estarem `APROVADO`, grave as traduções na Memória Global e no Catálogo Incremental do projeto:
```bash
python3 src/batcher.py learn
```
3. Entregue o resumo final ao usuário com os laudos (`work/integrity_audit.json` e `work/visual_audit.json`) e o comando de `--rollback`.
