# Changelog

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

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
