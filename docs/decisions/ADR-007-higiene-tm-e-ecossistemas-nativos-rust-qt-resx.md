# ADR-007: Separação entre Memória Global e Local e Extratores Nativos (Rust, Qt `.ui` e `.NET` `.resx`)

## Status
Accepted

## Date
2026-12-16

## Context
Após o lançamento da `v0.5.0`, dois pontos estruturais foram identificados:
1. **Poluição da Memória Global Versionada (`config/translation_memory.json`):** o subcomando `batcher.py learn` gravava frases curtas aprendidas de qualquer projeto traduzido diretamente em `config/translation_memory.json`. Isso fazia nomes próprios e textos de domínio específico de projetos de terceiros entrarem no repositório público do BRify.
2. **Lacuna em Aplicações Desktop e Nativas (Rust, Qt Designer C++/Python e C#/.NET):** projetos desktop e CLI modernos no GitHub utilizam frequentemente **Rust** (`egui`, `iced`, `tauri`, `clap`, `thiserror`), layouts XML do **Qt Designer (`.ui`)** e arquivos de recursos **`.NET` (`.resx`)**. Sem extratores dedicados em stdlib, esses projetos exigiam tradução manual ou ficavam restritos à camada web.

## Decision
- **Isolamento entre Memória Global Curada e Memória Local Aprendida:**
  - `config/translation_memory.json` passa a conter exclusivamente rótulos universais de interface (`Save` → `Salvar`, `Cancel` → `Cancelar`, equivalentes em `zh-CN`, `en`, `ko` e `ja`, todos com até 40 caracteres e sem termos específicos de projetos).
  - `src/batcher.py learn` grava por padrão em `work/local_memory.json` (ignorado pelo Git) e no catálogo incremental `work/catalogs/<slug>.json`. A promoção para `config/translation_memory.json` só ocorre mediante flag explícita `--promote-global`.
  - `src/batcher.py split` consulta em cascata: Catálogo Incremental do projeto → Memória Global (`config/translation_memory.json`) → Glossário (`preferred_translations`) → Memória Local (`work/local_memory.json`).
- **Extratores Nativos em Python 3 Stdlib (`src/extractors.py`):**
  - **Qt Designer `.ui` (`qt_ui`):** extrai `<string>...</string>` em arquivos `<ui>`, ignorando `notr="true"`, propriedades técnicas (`styleSheet`, `shortcut`, `objectName`, `icon`, `pixmap`, `url`, `inputMask`) e atalhos (`Ctrl+S`), decodificando entidades XML (`&amp;File` → `&File`) e validando placeholders `%1`/`%2` e `ET.fromstring` pós-aplicação.
  - **`.NET` / C# `.resx` (`resx`):** extrai `<data><value>...</value></data>` no Nível 1 (`i18n`), ignorando `<resheader>`, objetos serializados (`mimetype` ou `type` não `System.String`) e bindings internos do WinForms (`>>...`, `.Name`, `.Type`, `.ZOrder`), com suporte a `--i18n-mode in-place` e `create-pt-br` (`Strings.zh-CN.resx` → `Strings.pt-BR.resx`).
  - **Rust UI & CLI (`rust_literal`):** analisador léxico em stdlib com suporte a comentários de bloco aninhados (`/* /* ... */ */`), distinção entre lifetimes (`'a`, `'static`) e literais `char` (`'{'`, `'\''`), identificadores brutos (`r#type`), strings normais e raw strings (`r#"..."#`). Extrai chamadas de UI (`egui`/`iced`/`tauri`) em modo UI/auto e atributos/macros CLI (`clap` `help`/`about`, `thiserror` `#[error(...)]`, `println!`/`eprintln!`/`bail!`) em `--include-code`/`--mode fullstack`, bloqueando colisões de delimitador (`rust_raw_delimiter_collision`) e verificando `verify_rust_syntax` no `applier.py` e no `code_guard.py`.
- **Atualização do CI para GitHub Actions Node 24 (`actions/checkout@v7` e `actions/setup-python@v7`).**

## Alternatives Considered

### Usar `syn` (Rust) ou `lxml` via dependências externas
- Pros: Parsers nativos de cada ecossistema.
- Cons: Exige toolchain Cargo/Rust ou pacotes C compilados via `pip`, violando a ADR-004.
- Rejected: `xml.etree.ElementTree` + `xml.sax.saxutils` (para `.ui` e `.resx`) e o scanner léxico determinístico com balanceamento estrito `verify_rust_syntax` (para `.rs`) mantêm zero dependências externas e prova byte a byte no `code_guard.py`.

## Consequences
- `git status` do repositório BRify permanece limpo após rodar `learn` em projetos de usuários, enquanto o usuário preserva reaproveitamento local entre projetos em `work/local_memory.json`.
- Aplicações Desktop/CLI em Rust, Qt (`.ui`) e C#/.NET (`.resx`) passam a contar com extração, validação de placeholders (`{}`, `{:?}`, `{0:N0}`, `%1`), aplicação atômica e auditoria `code_guard`.
