# Changelog

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

## [0.4.0] - 2026-12-06
### Added
- Novo módulo `src/extractors.py` em Python stdlib puro com extratores léxicos para código JS/TS (incluindo template literals e locales `zh-CN`/`en-US` → `pt-BR`), literais Go (`"..."` e `` `...` ``), Markdown (preservando frontmatter YAML e blocos de código) e scripts Shell (`.sh`).
- Modo `--mode fullstack` e flags granulares (`--include-code`, `--include-docs`, `--include-scripts`, `--include-tests`, `--include-locales`) em `src/scanner.py`.
- Guardrails para strings funcionais (`needs_review` / `review_reason`): `skip: true` automático para `regexp.MustCompile`/`RegExp`, alerta para comparações (`Contains`/`HasPrefix`/`case`) e chaves de mapa, e bloqueio em `src/validator.py` quando `strings.Repeat` de 1 runa altera o tamanho.
- Validação de ordem e contagem de verbos Go `fmt` (`%s`, `%d`, `%v`, `%w`, etc.) e verificação de crase interna em raw strings Go em `src/validator.py`, além de `verify_go_syntax` e `bash -n` pós-escrita em `src/applier.py` e `src/code_guard.py`.
- Sincronização automática de traduções de produção para testes idênticos (`is_test`) em `src/batcher.py merge`.
- Suíte de testes end-to-end para os recursos v2 em `tests/test_fullstack_v2.py` e decisão arquitetural `docs/decisions/ADR-005-extratores-fullstack-e-guardrails-funcionais.md`.

### Changed
- `src/validator.py` agora aceita flexão natural de plural (`s`/`es`) para termos em `do_not_translate` (ex.: `Token` → `Tokens`, `URL` → `URLs`, `ID` → `IDs`), evitando falsos positivos com `--strict-glossary`.
- `config/translation_memory.json` enriquecida com traduções validadas aprendidas em lote.
- Documentação atualizada em `README.md` e `.agent/workflows/traduzir-projeto.md`.

### Fixed
- Compatibilidade unificada em `src/applier.py` e `src/code_guard.py` via `format_span_replacement`, garantindo tratamento consistente de `python_ast`/`python_ui_str` e novos formatos (`js_code`, `go_literal`, `markdown`, `shell`).

## [0.3.2] - 2026-12-05
### Fixed
- Contenção de caminho (`safe_resolve_under`) contra *path traversal* em `src/common.py`, `src/applier.py` e `src/code_guard.py`.
- Loop de escrita atômica em `src/applier.py` movido para dentro do bloco `try` com auto-rollback garantido mesmo em falhas de I/O.
- Substituído `shell=True` por `shlex.split` (`shell=False`) na execução de `--verify-cmd` em `src/applier.py`.
- Tratamento seguro de `UnicodeDecodeError` nos 6 leitores i18n (Nível 1) de `src/scanner.py` para arquivos legados não UTF-8.
- Pré-compilação única das regexes do glossário `do_not_translate` em `src/validator.py`.
- Auditoria de isomorfismo de schema JSON estendida para arquivos gerados em `--i18n-mode create-pt-br` em `src/code_guard.py`.
- Adicionado `timeout-minutes: 10` no job `verify` do CI (`.github/workflows/ci.yml`) e checagem explícita de `queue_path` em `src/batcher.py`.

## [0.3.1] - 2026-12-05
### Added
- Pipeline de CI no GitHub Actions (`.github/workflows/ci.yml`) com matriz Python 3.10–3.12, permissões mínimas (`contents: read`), validação de configs JSON, `compileall`, suíte `unittest`, smoke-test das 5 CLIs e verificação de agentes/ADRs.

## [0.3.0] - 2026-12-05
### Added
- Revisor Matemático de Integridade (`src/code_guard.py`) e Agente 05 (`.agent/agents/05-revisor-integridade.md`) com provas de isomorfismo de schema JSON, AST Python por span exato e esqueleto byte a byte.
- Integração automática do `code_guard` no `src/applier.py --apply` com auto-rollback em caso de violação.
- Documentação arquitetural (ADRs 001–004 em `docs/decisions/`) seguindo a skill `documentation-and-adrs`.

## [0.2.0] - 2026-12-05
### Added
- Deduplicador, loteador e memória de tradução persistente (`src/batcher.py` e `config/translation_memory.json`).
- Suporte a `locales/*.ts|js`, `.yaml`/`.yml`, `.properties` e apps Python Gradio/Streamlit via `ast`.
- Verificação pós-aplicação (`--verify-cmd`) com auto-rollback em `src/applier.py`.
- Alerta `ui_length_overflow` em `src/validator.py` para evitar estouro de layout em botões.

## [0.1.0] - 2026-12-05
### Added
- Arquitetura inicial com 4 agentes especializados (`.agent/agents/`), workflow `.agent/workflows/traduzir-projeto.md` e glossário PT-BR (`config/glossary_pt_br.json`).
- Extrator somente leitura (`src/scanner.py`), validador com certificado SHA-256 (`src/validator.py`) e aplicador com `--dry-run`, `--apply` e `--rollback` (`src/applier.py`).
- Suíte de testes automatizados em `tests/test_pipeline.py`.
