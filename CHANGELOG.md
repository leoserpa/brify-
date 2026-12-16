# Changelog

Todas as mudanças relevantes deste projeto são documentadas neste arquivo.

## [0.6.0] - 2026-12-16
### Added
- **Extrator Qt Designer `.ui` XML** (`extract_qt_ui_entries` em `src/extractors.py`): extrai `<string>...</string>` em interfaces C++/PyQt/PySide ignorando `notr="true"`, `styleSheet`, `shortcut` e `objectName`, com round-trip de entidades XML (`&amp;File`), validação de placeholders `%1`/`%2` e verificação `ET.fromstring` no `applier.py` e no `code_guard.py`.
- **Extrator `.NET` / C# `.resx` XML** (`extract_resx_entries` em `src/extractors.py`): suporte Nível 1 (`i18n`) para WinForms/WPF/MAUI/Blazor ignorando `<resheader>`, objetos binários (`mimetype`/`type`) e bindings `>>...`, suportando `--i18n-mode in-place` e `create-pt-br` (`Strings.zh-CN.resx` → `Strings.pt-BR.resx`).
- **Extrator Léxico Rust Desktop & CLI** (`scan_rust_tokens`, `extract_rust_entries` e `verify_rust_syntax` em `src/extractors.py`): suporte a comentários de bloco aninhados, lifetimes (`'a`, `'static`) vs literais `char` (`'{'`, `'''`), raw identifiers (`r#type`) e raw strings (`r#"..."#`), extraindo widgets `egui`/`iced`/`tauri` e mensagens `clap`/`thiserror`/`println!` com bloqueio `rust_raw_delimiter_collision` em `src/validator.py`.
- **Separação entre Memória Global e Local** em `src/batcher.py`: `learn` grava por padrão em `work/local_memory.json` (ignorada pelo Git) e exige `--promote-global` para alterar `config/translation_memory.json`.
- Novos placeholders em `PLACEHOLDER_RE` (`src/common.py`): `{}` e `{:?}`/`{:.2}` (Rust), `{0:N2}` (C#/.NET) e `%1`/`%2` (Qt `QString::arg`).
- Suíte `tests/test_v060_improvements.py` e decisão arquitetural `docs/decisions/ADR-007-higiene-tm-e-ecossistemas-nativos-rust-qt-resx.md`.

### Changed
- `config/translation_memory.json` higienizada para conter exclusivamente 123 rótulos universais de interface (`zh-CN`, `en`, `ko` e `ja`), removendo frases específicas de projetos testados anteriormente.
- `.github/workflows/ci.yml` atualizado para `actions/checkout@v7` e `actions/setup-python@v7` (compatíveis nativamente com Node.js 24 no GitHub Actions).

### Fixed
- **Correções da auditoria Open Code Review (`v0.6.0`)**:
  - Contenção `safe_resolve_under` aplicada na inspeção de CSS Grid de `src/validator.py` e na resolução pós-escrita de `src/applier.py` (incluindo revalidação em disco para `.ui`, `.resx` e `.rs`).
  - Escape automático de `${` não escapado em segmentos estáticos de template literals JS/TS (`_escape_js_template_chunk` em `src/applier.py`), prevenindo injeção acidental de expressões JS.
  - Proteção contra quebra de linha em strings malformadas dentro de `${...}` em `scan_js_ts_tokens` (`src/extractors.py`), escape HTML de `<base href>` e remoção de import não utilizado em `src/visual_guard.py`.

## [0.5.0] - 2026-12-16
### Added
- **Context Stitching para HTML Inline** em `src/scanner.py` e trava `html_code_span_mismatch` em `src/validator.py`, permitindo traduzir frases completas com `<code>`, `<b>`, `<span>` e `<a>` sem alterar caminhos ou comandos técnicos dentro de `<code>...</code>`.
- **Agente 06 — Auditor Visual DOM & CSS** (`src/visual_guard.py` e `.agent/agents/06-auditor-visual.md`): detecção somente-leitura de colisão real de texto entre irmãos (`sibling_text_overlap` via `Range.getBoundingClientRect()` no Chrome/Chromium Headless), corte por overflow (`text_overflow_clipped`), CJK visível e fallback estático CSS (`narrow_fixed_grid_column`, `untranslated_css_content_cjk`).
- **Extração profunda JSX/Vue/CSS e Python Desktop/CLI**: suporte a ternários/fallbacks em expressões JSX `{...}`, tokenização recursiva de `${...}` em template literals JS/TS, exclusão automática de chaves `t("...")`/`$t("...")`, extração opt-in de CSS `content: "..."` (`--include-css`) e suporte `ast` Python para `tkinter`, `customtkinter`, `PyQt5/6`, `PySide2/6`, `wx`, `flet`, `nicegui`, `argparse`, `click`, `typer` e `rich` (`--include-py-cli`).
- **Inspetor de Registro i18n** (`src/i18n_inspector.py`): diagnóstico somente-leitura de `i18next`, `react-i18next`, `next-intl`, `vue-i18n`, etc., indicando se `pt-BR` está registrado e recomendando `--i18n-mode in-place` vs `create-pt-br`.
- **Modo de Tradução Incremental** em `src/batcher.py`: catálogos por projeto (`work/catalogs/<slug>.json`) e `--previous-queue` para reaproveitar 100% de parágrafos longos, placeholders, HTML inline e decisões `skip` entre versões upstream.
- **CLI Unificada** (`src/cli.py`) com os subcomandos `scan`, `inspect-i18n`, `split`, `merge`, `validate`, `apply`, `rollback`, `guard`, `visual` e `learn`.
- Suíte de testes `tests/test_v050_features.py` e registro arquitetural `docs/decisions/ADR-006-context-stitching-visual-guard-incremental.md`.

### Fixed
- Ajuste em `PLACEHOLDER_RE` (`src/common.py`) com lookbehind `(?<!\d)` e remoção de espaço nas flags `printf`, eliminando falso positivo em porcentagens seguidas de palavras iniciadas por especificador (ex.: `"78% desde 2022"`).
- Captura de cláusulas de texto após expressões JSX `{expr}` iniciadas por pontuação (ex.: `<p>Welcome {user}, review your project</p>`) em `src/scanner.py`.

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
