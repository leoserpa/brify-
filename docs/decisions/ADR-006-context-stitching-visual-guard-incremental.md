# ADR-006: Context Stitching Inline, Auditoria Visual DOM Headless e Catálogos Incrementais

## Status
Accepted

## Date
2026-12-16

## Context
Na tradução real de repositórios com interfaces ricas e documentação HTML/CSS interativa (como `hire-your-mck`, contendo texto misto em coreano e inglês), identificamos cinco limitações práticas:
1. **Fragmentação gramatical em tags inline:** idiomas SOV (coreano/japonês) colocam posposições e verbos após elementos inline (`<p>전체 목록은 <code>docs/principles.md</code>에 있습니다.</p>`). Extrair nós de texto isoladamente impedia inverter a ordem para SVO em PT-BR ou deixava sufixos curtos sem contexto.
2. **Colisão visual por expansão de texto em CSS Grid:** palavras em PT-BR são em média 25%–40% mais longas que CJK/inglês (`Labels` → `Etiquetas`). Em layouts `grid-template-columns: 34px 1fr` com `overflow: visible`, `element.getBoundingClientRect().width` permanece `34px`, ocultando que os glifos reais (~76px) invadiram a coluna irmã.
3. **Expressões dinâmicas JSX/Template Literals e Python Desktop/CLI:** atributos e filhos ternários (`title={isEdit ? "编辑" : "新建"}`, `` `${q ? " · 정량" : ""}` ``), pseudo-elementos CSS `content: "..."` e frameworks Python Desktop/CLI (`PyQt`, `Tkinter`, `CustomTkinter`, `argparse`, `click`, `typer`, `rich`) não eram cobertos no modo padrão.
4. **Registro i18n opaco:** criar `pt-BR.json` (`--i18n-mode create-pt-br`) não surte efeito visual quando `i18next` / `next-intl` / `vue-i18n` não inclui `pt-BR` em `supportedLngs` ou `fallbackLng` no código.
5. **Retrabalho em atualizações upstream:** a Memória Global (`translation_memory.json`) ignora parágrafos longos (>180 caracteres) e entradas com placeholders/HTML, exigindo retraduzir textos inalterados ao atualizar um projeto de `v1.0` para `v1.1`.

## Decision
- **Context Stitching Inline com Trava de `<code>`:** `src/scanner.py` passa a extrair frases inteiras dentro de contêineres de texto (`<p>`, `<li>`, `<td>`, `<th>`, `<dd>`, `<dt>`, `<figcaption>`, `<blockquote>`) quando contêm apenas tags inline (`<code>`, `<b>`, `<strong>`, `<em>`, `<span>`, `<a>`, `<kbd>`, `<mark>`, etc.), permitindo reordenação gramatical natural em PT-BR. Em contrapartida, `src/validator.py` impõe a regra `html_code_span_mismatch`, bloqueando qualquer alteração no conteúdo interno de `<code>...</code>`.
- **Agente 06 — Auditor Visual DOM & CSS (`src/visual_guard.py`):** executa auditoria somente-leitura combinando análise estática CSS (`narrow_fixed_grid_column`, `untranslated_css_content_cjk`) e sonda DOM em cópia temporária via Chrome/Chromium Headless (`--headless=new --dump-dom`) usando `Range.getBoundingClientRect()` para medir a tinta real dos glifos e detectar `sibling_text_overlap`, `text_overflow_clipped` e `visible_residual_cjk`. Quando nenhum navegador está instalado (ex.: runners mínimos de CI), degrada graciosamente para o motor estático CSS, preservando a ADR-004 (zero dependências `pip`/`npm`).
- **Extração Profunda JSX/Vue/CSS e Python Desktop/CLI:** tokenização recursiva de `${...}` em template literals, extração de ramos string em expressões JSX `{...}` (excluindo chaves `t(...)` / `$t(...)`), flag `--include-css` para `content: "..."` humano, varredura de `<script>` Vue/Svelte com `--include-code` e expansão do extrator `ast` Python para frameworks Desktop UI e CLI (`--include-py-cli`).
- **Inspetor Somente-Leitura de Registro i18n (`src/i18n_inspector.py`):** detecta pacotes i18n e locais de `fallbackLng`/`defaultLocale`/`supportedLngs`, recomendando `in-place` vs `create-pt-br` antes da aplicação.
- **Catálogos Incrementais por Projeto (`work/catalogs/<slug>.json`) e CLI Unificada (`src/cli.py`):** `src/batcher.py learn` grava todas as entradas validadas (incluindo textos longos, placeholders, HTML inline e decisões `skip: true`) em catálogo local do projeto, e `src/batcher.py split` reaproveita automaticamente entradas estruturalmente compatíveis em novas versões upstream. `src/cli.py` unifica todos os 10 subcomandos do pipeline.

## Alternatives Considered

### Adicionar Playwright ou Puppeteer como dependência obrigatória para auditoria visual
- Pros: API de automação de navegador de alto nível.
- Cons: Exige `pip install playwright` ou `npm install puppeteer` e download pesado de binários, quebrando a ADR-004.
- Rejected: Invocar diretamente o binário local `google-chrome`/`chromium` via `subprocess.run(..., shell=False)` com sonda JS injetada em diretório temporário entrega medição real de `Range.getBoundingClientRect()` com zero pacotes externos e fallback estático determinístico.

### Ajustar automaticamente o CSS (`grid-template-columns`) do projeto-alvo quando houver colisão
- Pros: Corrigiria grids estreitos sem encurtar o rótulo traduzido.
- Cons: Viola a regra pétrea do BRify de jamais alterar código/regras estruturais sem autorização explícita.
- Rejected: O `visual_guard.py` atua 100% em modo somente-leitura, reportando o overlap em pixels para que o tradutor encurte o termo em PT-BR (ou o usuário decida se deseja ajustar o layout).

## Consequences
- Frases mistas com `<code>` e `<b>` são traduzidas com fluidez nativa em PT-BR mantendo 100% de proteção sobre identificadores técnicos dentro de `<code>`.
- Sobreposições visuais reais de texto e CJK residual em pseudo-elementos CSS são detectados automaticamente antes da entrega.
- Atualizações de versão de projetos já traduzidos reaproveitam integralmente parágrafos, placeholders e skips anteriores via catálogo incremental.
