# ADR-001: Isolamento Total entre Tradução (Fila JSON) e Código-Fonte

## Status
Accepted

## Date
2026-12-05

## Context
Ao usar LLMs para traduzir projetos baixados do GitHub (especialmente repositórios em chinês ou inglês sem documentação clara), permitir que o modelo edite diretamente arquivos `.tsx`, `.vue`, `.py` ou `.json` introduz riscos altos:
- Alteração acidental de lógica, imports, nomes de variáveis ou expressões condicionais.
- Quebra de sintaxe (aspas não escapadas, chaves desbalanceadas, indentação Python).
- Tradução indevida de identificadores técnicos, rotas, URLs ou classes CSS.

## Decision
Separar completamente a **extração** (`src/scanner.py`) da **tradução** (`work/translation_queue.json` e `work/batches/batch_*.json`) e da **aplicação** (`src/applier.py`). O agente tradutor (`.agent/agents/02-tradutor-ptbr.md`) nunca lê nem edita arquivos do projeto-alvo; ele preenche apenas o campo `translated_text` na fila JSON intermediária.

## Alternatives Considered

### Edição direta de arquivos pelo LLM
- Pros: Fluxo simples sem scripts auxiliares.
- Cons: Alto risco de o LLM alterar lógica, pular linhas ou introduzir erros de sintaxe em arquivos grandes.
- Rejected: Viola o requisito central de risco zero para o código do projeto.

### Substituição por Regex global no repositório
- Pros: Implementação rápida.
- Cons: Captura strings dentro de lógica de negócios, comentários, queries SQL e expressões JS.
- Rejected: Inseguro para projetos reais com mistura de código e UI.

## Consequences
- O código-fonte só é tocado na etapa final por um script determinístico (`src/applier.py`) que substitui apenas chaves ou intervalos (`[start:end]`) exatos validados.
- Exige uma etapa explícita de extração e mesclagem (`src/scanner.py` e `src/batcher.py`), o que adiciona ~1 segundo ao fluxo em troca de previsibilidade total.
