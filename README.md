# BRify (Tradutor Seguro de Software PT-BR)

Automação para traduzir projetos baixados do GitHub (chinês, inglês, japonês e outros idiomas) para **Português do Brasil (PT-BR)** — desde a **interface gráfica (UI/i18n)** até o modo **fullstack** (código JS/TS, backend Go, documentação Markdown e scripts Shell) — preservando termos técnicos consolidados em inglês (*Login, Dashboard, API, Token, Deploy*) e garantindo que **nenhuma lógica de código seja alterada**.

## Quick Start

1. Pré-requisito: Python 3.10+ (nenhuma dependência externa via `pip` ou `npm` é necessária).
2. Pelo Antigravity, execute o workflow informando a pasta do projeto baixado:
   ```text
   /traduzir-projeto /caminho/para/o/projeto-baixado
   ```
3. Para rodar manualmente pelo terminal:
   ```bash
   python3 src/scanner.py /caminho/do/projeto
   python3 src/batcher.py split --batch-size 60
   # (traduza work/batches/batch_*.json)
   python3 src/batcher.py merge
   python3 src/validator.py --strict-glossary
   python3 src/applier.py --dry-run
   python3 src/applier.py --apply
   python3 src/code_guard.py --auto-rollback
   python3 src/batcher.py learn
   ```

## Commands

| Comando | Descrição |
| :--- | :--- |
| `python3 src/scanner.py <dir>` | Escaneia UI/i18n em modo somente leitura e gera `work/translation_queue.json` (use `--mode fullstack` para incluir código JS/TS, Go, Markdown, `.sh` e locales) |
| `python3 src/scanner.py <dir> --include-code --include-tests` | Inclui strings de código JS/TS e Go junto com sincronização automática de testes |
| `python3 src/batcher.py split` | Aplica `config/translation_memory.json`, deduplica e cria lotes em `work/batches/` |
| `python3 src/batcher.py merge` | Mescla os lotes traduzidos de volta para `work/translation_queue.json` |
| `python3 src/validator.py --strict-glossary` | Valida placeholders, tags HTML, CJK residual, glossário e gera certificado SHA-256 |
| `python3 src/applier.py --dry-run` | Exibe o diff completo sem modificar nenhum arquivo |
| `python3 src/applier.py --apply` | Cria backup SHA-256, aplica cirurgicamente e verifica integridade (suporta `--verify-cmd`) |
| `python3 src/applier.py --rollback` | Restaura os arquivos originais byte a byte a partir do backup |
| `python3 src/code_guard.py --auto-rollback` | Audita backup vs resultado final e prova que 0 bytes de código foram alterados |
| `python3 src/batcher.py learn` | Salva novas traduções validadas em `config/translation_memory.json` |
| `python3 -m unittest discover -s tests -v` | Executa toda a suíte de testes automatizados |

## Architecture

O projeto opera em **5 agentes especializados** (`.agent/agents/`) orquestrados pelo workflow [traduzir-projeto.md](.agent/workflows/traduzir-projeto.md):

1. **Agente 01 — Extrator** ([01-extrator.md](.agent/agents/01-extrator.md)): leitura pura (`src/scanner.py` + `src/batcher.py split`).
2. **Agente 02 — Tradutor PT-BR** ([02-tradutor-ptbr.md](.agent/agents/02-tradutor-ptbr.md)): traduz somente lotes JSON seguindo `config/glossary_pt_br.json`.
3. **Agente 03 — Auditor QA** ([03-auditor-qa.md](.agent/agents/03-auditor-qa.md)): valida regras estruturais e emite certificado SHA-256 (`src/validator.py`).
4. **Agente 04 — Aplicador** ([04-aplicador.md](.agent/agents/04-aplicador.md)): aplica com backup atômico e auto-rollback (`src/applier.py`).
5. **Agente 05 — Revisor de Integridade** ([05-revisor-integridade.md](.agent/agents/05-revisor-integridade.md)): audita o resultado final (`src/code_guard.py`).

### Architecture Decision Records (ADRs)

- [ADR-001: Isolamento Total entre Tradução (Fila JSON) e Código-Fonte](docs/decisions/ADR-001-isolamento-fila-json.md)
- [ADR-002: Prioridade Nível 1 (i18n) sobre Extração Cirúrgica de UI (Nível 2)](docs/decisions/ADR-002-prioridade-i18n-sobre-ui.md)
- [ADR-003: Certificado SHA-256, Auto-Rollback e Revisor Matemático de Integridade](docs/decisions/ADR-003-certificado-sha256-e-code-guard.md)
- [ADR-004: Zero Dependências Externas (Python 3 Stdlib) e Deduplicação em Lotes](docs/decisions/ADR-004-stdlib-python-e-lotes.md)
- [ADR-005: Extratores Fullstack em Stdlib e Guardrails para Strings Funcionais](docs/decisions/ADR-005-extratores-fullstack-e-guardrails-funcionais.md)

## Contributing & Documentation Rules

- Mudanças arquiteturais significativas devem gerar um novo ADR em `docs/decisions/` (nunca apague ADRs antigos; use `Superseded by ADR-XXX` quando substituir uma decisão).
- Atualize o [CHANGELOG.md](CHANGELOG.md) adicionando entradas datadas para novas funcionalidades ou correções.
- Qualquer alteração nos scripts em `src/` deve manter 100% de aprovação na suíte completa (`tests/test_pipeline.py` e `tests/test_fullstack_v2.py`).
