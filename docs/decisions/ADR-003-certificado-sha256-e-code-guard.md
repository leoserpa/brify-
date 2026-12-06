# ADR-003: Certificado SHA-256, Auto-Rollback e Revisor Matemático de Integridade

## Status
Accepted

## Date
2026-12-05

## Context
Mesmo com extração isolada, falhas humanas ou de tradução podem ocorrer: placeholders alterados (`{name}` -> `{nome}`), tags HTML quebradas, arquivos modificados no disco entre o scan e a aplicação, ou erro de build após aplicar.

## Decision
Implementar três travas criptográficas e estruturais em sequência:
1. **Certificado de Validação (`src/validator.py`):** Gera `work/validation_report.json` contendo o `sha256` exato da fila validada. `src/applier.py` recusa executar se o relatório não estiver aprovado (`passed: true`) ou se o hash da fila divergir.
2. **Verificação de Hash de Origem + Backup Atômico (`src/applier.py`):** Antes de escrever, verifica que o `sha256` de cada arquivo no projeto-alvo é idêntico ao do scan, salva backup completo em `work/backups/<timestamp>/` e executa `--verify-cmd` com auto-rollback imediato em caso de falha.
3. **Revisor Matemático de Integridade (`src/code_guard.py`):** Compara backup vs arquivo aplicado e comprova isomorfismo de schema JSON, isomorfismo de AST Python por span exato e igualdade byte a byte fora dos spans traduzidos.

## Alternatives Considered

### Confiar apenas no `git diff` manual
- Pros: Não exige scripts extras.
- Cons: Nem todo projeto baixado (ZIP do GitHub) tem `.git` inicializado, e `git diff` não impede aplicação antes de validar placeholders.
- Rejected: Insuficiente para garantia automatizada.

## Consequences
- Qualquer adulteração de 1 byte fora dos intervalos traduzidos é detectada e revertida automaticamente.
- Qualquer edição manual no projeto entre o `scanner.py` e o `applier.py` exige rodar o scan novamente.
