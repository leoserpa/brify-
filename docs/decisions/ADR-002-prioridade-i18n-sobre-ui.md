# ADR-002: Prioridade Nível 1 (i18n) sobre Extração Cirúrgica de UI (Nível 2)

## Status
Accepted

## Date
2026-12-05

## Context
Projetos do GitHub dividem-se em dois grupos:
1. Projetos internacionalizados, com arquivos dedicados de idioma (`locales/*.json`, `.yaml`, `.po`, `strings.xml`, `.properties`, `locales/*.ts|js`).
2. Projetos com textos *hardcoded* diretamente na interface (HTML, JSX/TSX, Vue `<template>`, Svelte ou apps Python Gradio/Streamlit).

## Decision
Adotar estratégia em dois níveis no `src/scanner.py` (modo `auto`):
- **Nível 1 (i18n):** Quando arquivos de idioma são detectados, o scanner ignora completamente arquivos de código-fonte e extrai apenas os valores desses arquivos de idioma.
- **Nível 2 (UI hardcoded):** Executado apenas quando não há i18n (ou via `--mode all`), usando máquina de estados para marcação Web e `ast` nativo do Python para chamadas de UI (`gradio` / `streamlit`).

## Alternatives Considered

### Escanear sempre todo o código-fonte + arquivos i18n
- Pros: Encontraria eventuais textos esquecidos fora dos arquivos de idioma.
- Cons: Aumenta muito o volume de falsos positivos em projetos que já estão corretamente internacionalizados.
- Rejected: Como padrão (`auto`), priorizar Nível 1 garante zero toque em código; o usuário pode optar por `--mode all` quando necessário.

## Consequences
- Em projetos com i18n, 100% dos arquivos de lógica permanecem intocados.
- Em projetos Python sem Gradio/Streamlit, strings internas de backend nunca são extraídas.
