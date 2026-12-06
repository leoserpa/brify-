# ADR-005: Extratores Fullstack em Stdlib e Guardrails para Strings Funcionais

## Status
Accepted

## Date
2026-12-06

## Context
Ao aplicar o BRify em repositórios completos de grande porte (como aplicações Go + Next.js), observou-se que apenas a extração de arquivos i18n (Nível 1) e marcação JSX/HTML (Nível 2) não cobre mensagens humanas definidas dentro de código (arrays de navegação, notificações `toast`, mocks, erros de API/CLI em Go, prompts de agentes, documentação Markdown e scripts `.sh`). Além disso, traduções literais em código podem quebrar regexes, matchers de erro de provedores externos ou invariantes de tamanho em runas (`strings.Repeat`), e o validador rígido do glossário bloqueava plurais naturais como `Tokens`, `URLs` e `IDs`.

## Decision
- Criar `src/extractors.py` em **Python 3 stdlib puro** (mantendo a ADR-004), adicionando extratores léxicos por span exato para:
  - Código JS/TS (`string`, `template`, `template_head`, `template_middle`, `template_tail`) com suporte opcional a locales (`zh-CN`/`en-US` → `pt-BR`).
  - Literais Go (`"..."` e `` `...` ``), ignorando `import`, struct tags e SQL puro, com validação de ordem/contagem de verbos `fmt` e balanço sintático via `verify_go_syntax`.
  - Documentação Markdown (protegendo frontmatter YAML e blocos ` ``` `) e scripts Shell (`.sh`, com validação opcional `bash -n`).
- Expor `--mode fullstack` e flags granulares (`--include-code`, `--include-docs`, `--include-scripts`, `--include-tests`, `--include-locales`) em `src/scanner.py`, mantendo `--mode auto` 100% compatível.
- Sinalizar automaticamente strings funcionais (`needs_review` + `review_reason`: `regex_matcher` com `skip: true`, `runtime_comparison_or_key`, `map_or_object_key`, `single_rune_repeat_invariant`) e validar invariante de tamanho em `src/validator.py`, além de aceitar plural opcional (`s`/`es`) nos termos de `do_not_translate`.
- Sincronizar automaticamente traduções de produção para entradas idênticas de teste (`is_test`) em `src/batcher.py merge` e estender `src/applier.py` + `src/code_guard.py` com prova byte a byte fora dos spans aprovados para os novos formatos.

## Alternatives Considered

### Integrar compiladores externos (`typescript` / `go/parser`) como dependência obrigatória
- Pros: AST completa nativa de cada ecossistema.
- Cons: Exige Node.js e Go instalados para rodar o BRify, violando a ADR-004.
- Rejected: Analisadores léxicos determinísticos em Python stdlib com verificação pós-escrita de sintaxe/balanceamento entregam cobertura fullstack imediata e zero dependências.

## Consequences
- Projetos fullstack (frontend + backend + docs + scripts) podem ser traduzidos pelo mesmo pipeline seguro do BRify com `code_guard` e rollback atômico.
- Strings com risco funcional em runtime ficam explicitamente destacadas para revisão humana antes da aplicação.
