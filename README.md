# BRify (Tradutor Cirúrgico de Software para PT-BR)

Automação em Python 3 stdlib puro para traduzir projetos baixados do GitHub (chinês, coreano, japonês, inglês e outros idiomas) para **Português do Brasil (PT-BR)** — cobrindo interfaces **Web (React/Next/JSX/TSX, Vue, Svelte, HTML/CSS)**, **i18n (JSON, YAML, PO, `.properties`, Android `strings.xml`, `.NET`/C# `.resx`)**, **Desktop & CLI Nativos (Python AST, Rust `egui`/`tauri`/`clap`, Qt Designer `.ui` XML)**, **backend Go**, **Markdown** e **scripts Shell** — preservando termos técnicos consolidados (*Login, Dashboard, API, Token, Deploy*), auditando **colisões visuais no DOM** e provando matematicamente que **nenhuma lógica de código foi alterada**.

## Quick Start

1. Pré-requisito: **Python 3.10+** (zero dependências externas via `pip` ou `npm`; Chrome/Chromium opcional para auditoria visual DOM headless).
2. Pelo Antigravity, execute o workflow informando a pasta do projeto baixado:
   ```text
   /traduzir-projeto /caminho/para/o/projeto-baixado
   ```
3. Para rodar manualmente pela **CLI Unificada** (`src/cli.py`):
   ```bash
   python3 src/cli.py inspect-i18n /caminho/do/projeto
   python3 src/cli.py scan /caminho/do/projeto
   python3 src/cli.py split --batch-size 60
   # (traduza work/batches/batch_*.json)
   python3 src/cli.py merge
   python3 src/cli.py validate --strict-glossary
   python3 src/cli.py apply --dry-run
   python3 src/cli.py apply --apply
   python3 src/cli.py guard --auto-rollback
   python3 src/cli.py visual
   python3 src/cli.py learn
   ```

## Commands

| Comando | Descrição |
| :--- | :--- |
| `python3 src/cli.py --help` | Ponto de entrada unificado para todos os 10 subcomandos do BRify (`v0.6.0`) |
| `python3 src/i18n_inspector.py <dir>` | Inspeciona bibliotecas i18n (`i18next`, `next-intl`, `vue-i18n`, etc.), verifica se `pt-BR` está registrado e recomenda `in-place` vs `create-pt-br` |
| `python3 src/scanner.py <dir>` | Escaneia UI/i18n/Desktop (`.json`, `.yaml`, `.po`, `.resx`, `.ui`, `.jsx/.tsx`, `.vue`, `.py`, `.rs`) com *Context Stitching* inline (use `--mode fullstack`, `--include-css` ou `--include-py-cli` conforme necessário) |
| `python3 src/batcher.py split` | Reaproveita Catálogo Incremental (`work/catalogs/`) + Memória Global (`config/translation_memory.json`) + Memória Local (`work/local_memory.json`), deduplica e cria lotes |
| `python3 src/batcher.py merge` | Mescla os lotes traduzidos de volta para `work/translation_queue.json` (sincronizando testes automaticamente) |
| `python3 src/validator.py --strict-glossary` | Valida placeholders (`{name}`, `{0:N0}`, `{}`, `{:?}`, `%s`, `%1`), tags HTML, trava `<code>`, raw strings Go/Rust, CJK residual, glossário e gera certificado SHA-256 |
| `python3 src/applier.py --dry-run` | Exibe o diff completo sem modificar nenhum arquivo |
| `python3 src/applier.py --apply` | Cria backup SHA-256, aplica cirurgicamente e verifica integridade com auto-rollback (suporta `--verify-cmd`) |
| `python3 src/applier.py --rollback` | Restaura os arquivos originais byte a byte a partir do backup |
| `python3 src/code_guard.py --auto-rollback` | Audita backup vs resultado final e prova que 0 bytes de lógica/código foram alterados |
| `python3 src/visual_guard.py` | Audita sobreposição real de texto no DOM (`Range.getBoundingClientRect()` via Chrome Headless), cortes por overflow e CSS estático |
| `python3 src/batcher.py learn` | Salva traduções validadas em `work/local_memory.json` e no Catálogo Incremental do projeto (use `--promote-global` apenas para promover rótulos universais) |
| `python3 -m unittest discover -s tests -v` | Executa toda a suíte de testes automatizados |

## Architecture

O projeto opera em **6 agentes especializados** (`.agent/agents/`) orquestrados pelo workflow [traduzir-projeto.md](.agent/workflows/traduzir-projeto.md):

1. **Agente 01 — Extrator** ([01-extrator.md](.agent/agents/01-extrator.md)): leitura pura (`src/i18n_inspector.py` + `src/scanner.py` + `src/batcher.py split`).
2. **Agente 02 — Tradutor PT-BR** ([02-tradutor-ptbr.md](.agent/agents/02-tradutor-ptbr.md)): traduz somente lotes JSON seguindo `config/glossary_pt_br.json`.
3. **Agente 03 — Auditor QA** ([03-auditor-qa.md](.agent/agents/03-auditor-qa.md)): valida regras estruturais, trava spans `<code>` e emite certificado SHA-256 (`src/validator.py`).
4. **Agente 04 — Aplicador** ([04-aplicador.md](.agent/agents/04-aplicador.md)): aplica com backup atômico e auto-rollback (`src/applier.py`).
5. **Agente 05 — Revisor de Integridade** ([05-revisor-integridade.md](.agent/agents/05-revisor-integridade.md)): prova matematicamente isomorfismo de schema/AST/XML/sintaxe léxica/bytes (`src/code_guard.py`).
6. **Agente 06 — Auditor Visual DOM & CSS** ([06-auditor-visual.md](.agent/agents/06-auditor-visual.md)): detecta textos sobrepostos, cortes e CJK visível no DOM renderizado (`src/visual_guard.py`).

### Architecture Decision Records (ADRs)

- [ADR-001: Isolamento Total entre Tradução (Fila JSON) e Código-Fonte](docs/decisions/ADR-001-isolamento-fila-json.md)
- [ADR-002: Prioridade Nível 1 (i18n) sobre Extração Cirúrgica de UI (Nível 2)](docs/decisions/ADR-002-prioridade-i18n-sobre-ui.md)
- [ADR-003: Certificado SHA-256, Auto-Rollback e Revisor Matemático de Integridade](docs/decisions/ADR-003-certificado-sha256-e-code-guard.md)
- [ADR-004: Zero Dependências Externas (Python 3 Stdlib) e Deduplicação em Lotes](docs/decisions/ADR-004-stdlib-python-e-lotes.md)
- [ADR-005: Extratores Fullstack em Stdlib e Guardrails para Strings Funcionais](docs/decisions/ADR-005-extratores-fullstack-e-guardrails-funcionais.md)
- [ADR-006: Context Stitching Inline, Auditoria Visual DOM Headless e Catálogos Incrementais](docs/decisions/ADR-006-context-stitching-visual-guard-incremental.md)
- [ADR-007: Separação entre Memória Global e Local e Extratores Nativos (Rust, Qt `.ui` e `.NET` `.resx`)](docs/decisions/ADR-007-higiene-tm-e-ecossistemas-nativos-rust-qt-resx.md)

## Contributing & Documentation Rules

- Mudanças arquiteturais significativas devem gerar um novo ADR em `docs/decisions/` (nunca apague ADRs antigos; use `Superseded by ADR-XXX` quando substituir uma decisão).
- Atualize o [CHANGELOG.md](CHANGELOG.md) adicionando entradas datadas no topo para novas funcionalidades ou correções.
- Qualquer alteração nos scripts em `src/` deve manter 100% de aprovação na suíte completa (`tests/test_pipeline.py`, `tests/test_fullstack_v2.py`, `tests/test_v050_features.py` e `tests/test_v060_improvements.py`).
