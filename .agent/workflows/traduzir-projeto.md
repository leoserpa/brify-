---
description: Traduz com segurança máxima a interface gráfica (UI/i18n) de projetos do GitHub para PT-BR com 5 agentes, memória, auto-rollback e prova matemática de 0 código alterado
---

# Workflow: Tradução Segura de Software para PT-BR (5 Agentes)

Orquestra os **5 agentes especializados** em sequência estrita para garantir **risco zero de quebrar o código**, **100% de consistência** e **prova matemática de que nenhuma lógica foi alterada**.

## Passo 1 — Extração + Memória + Lotes (Agente 01: `.agent/agents/01-extrator.md`)
1. Peça o caminho do projeto baixado do GitHub (se ainda não informado).
2. Escaneie em modo somente leitura e gere lotes deduplicados (`--mode auto` para UI/i18n, ou `--mode fullstack` para incluir código JS/TS, Go, Markdown, `.sh` e locales; adicione `--include-tests` se quiser incluir arquivos de teste):
```bash
python3 src/scanner.py "<CAMINHO_DO_PROJETO>"
python3 src/batcher.py split --batch-size 60
```
3. Informe o resumo: modo detectado, arquivos, textos já preenchidos pela memória, itens marcados com `needs_review` e quantidade de lotes.

## Passo 2 — Tradução PT-BR em Lotes (Agente 02: `.agent/agents/02-tradutor-ptbr.md`)
1. Leia `config/glossary_pt_br.json`.
2. Traduza cada `work/batches/batch_XXX.json` um por vez, preenchendo somente `translated_text` (ou `skip: true`), preservando placeholders, tags HTML e todos os termos de `do_not_translate`.
3. Mescle os lotes de volta para a fila principal (100% de consistência):
```bash
python3 src/batcher.py merge
```

## Passo 3 — Auditoria QA (Agente 03: `.agent/agents/03-auditor-qa.md`)
1. Execute o validador rigoroso:
```bash
python3 src/validator.py --strict-glossary
```
2. Corrija quaisquer erros (e encurte avisos de `ui_length_overflow` em botões) até atingir `Status: APROVADO` (0 erros).

## Passo 4 — Preview e Aplicação com Auto-Rollback (Agente 04: `.agent/agents/04-aplicador.md`)
1. Execute obrigatoriamente o preview sem modificar arquivos:
```bash
python3 src/applier.py --dry-run
```
2. Apresente o resumo e diff ao usuário e confirme a aplicação (e `--i18n-mode in-place` vs `create-pt-br`).
3. Aplique com backup automático e verificação pós-escrita (com `--verify-cmd` quando o projeto tiver build/typecheck):
```bash
python3 src/applier.py --apply
```

## Passo 5 — Revisão Matemática de Integridade de Código (Agente 05: `.agent/agents/05-revisor-integridade.md`)
1. Execute o revisor independente que prova matematicamente que **0 bytes de código/lógica** foram alterados:
```bash
python3 src/code_guard.py --auto-rollback
```
2. Somente após `Status: APROVADO (0 BYTES DE CÓDIGO ALTERADOS)`, grave as novas traduções na memória persistente:
```bash
python3 src/batcher.py learn
```
3. Entregue o resumo final ao usuário com o laudo (`work/integrity_audit.json`) e o comando de `--rollback`.
