# ADR-004: Zero Dependências Externas (Python 3 Stdlib) e Deduplicação em Lotes

## Status
Accepted

## Date
2026-12-05

## Context
A ferramenta precisa rodar imediatamente em qualquer ambiente Linux com Python 3 sem exigir instalação de compiladores, `node_modules` ou bibliotecas pesadas, além de escalar para repositórios grandes (centenas ou milhares de strings) sem que o LLM perca precisão ou traduza o mesmo termo de formas diferentes.

## Decision
- Implementar todo o motor (`src/scanner.py`, `src/batcher.py`, `src/validator.py`, `src/applier.py`, `src/code_guard.py`) usando **apenas a biblioteca padrão do Python 3** (`json`, `ast`, `re`, `hashlib`, `difflib`, `xml.etree.ElementTree`, `pathlib`, `subprocess`, `unittest`).
- Criar `src/batcher.py` para aplicar `config/translation_memory.json`, deduplicar strings idênticas e dividir a tradução em lotes de 60 itens únicos (`work/batches/batch_*.json`).

## Alternatives Considered

### Usar `tree-sitter` ou Babel via Node.js como dependência obrigatória
- Pros: Parsers completos para todas as linguagens.
- Cons: Exige toolchain Node/C++ instalada e manutenção de gramáticas externas no projeto-alvo ou local.
- Rejected: A máquina de estados cirúrgica + `ast` nativo do Python atendem HTML/JSX/TSX/Vue/Svelte/Python com zero dependências e instalação instantânea.

## Consequences
- Execução imediata com `python3` sem `pip install` ou `npm install`.
- Textos repetidos em várias telas são traduzidos uma única vez, garantindo consistência terminológica em 100% da interface.
