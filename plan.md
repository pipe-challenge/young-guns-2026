# Plano Arquitetural de Resolução (`plan.md`)

Este documento descreve a arquitetura e o plano de implementação para resolver todos os problemas identificados no desafio ([README.md](README.md)) e validados pela suíte de testes ([tests/jvtests.md](tests/jvtests.md)).

---

## 1. Visão Geral dos Problemas Identificados

1. **Idempotência Frágil em Memória (`self._processed_event_ids: set[str]`):**
   - O código original armazena eventos já processados em um conjunto em memória (`set()`).
   - Ao reiniciar o serviço ou ao rodar múltiplos workers/processos apontando para o mesmo `ledger.db`, o estado se perde e eventos duplicados são creditados indevidamente.
2. **Race Conditions em Concorrência:**
   - A checagem `if event_id in self._processed_event_ids` ocorre antes de qualquer trava atômica. Múltiplas threads ou workers simultâneos passam ao mesmo tempo e inserem créditos duplicados.
3. **Falta de Validação de Entrada:**
   - Eventos com `event_id` ou `account_id` vazios, contendo apenas espaços (`"   "`), valores nulos (`None`), tipos incompatíveis (floats/booleanos) e quantias negativas ou zeradas (`amount_cents <= 0`) estavam sendo aceitos ou estourando erros de baixo nível do SQLite em vez de `InvalidCreditError`.
4. **Resiliência do SQLite em Carga Concorrente:**
   - O modo padrão de journaling (`DELETE`) bloqueia leitores durante escritas, gerando riscos de `OperationalError: database is locked`.

---

## 2. Decisões Arquiteturais

### 2.1. Camada de Validação Defensiva (`_validate_credit_input`)
- **Abordagem:** Função auxiliar privada chamada antes de abrir qualquer conexão ou transação com o SQLite.
- **Regras:**
  1. `event_id` e `account_id` devem ser strings válidas (`isinstance(..., str)`), não nulas e não vazias após `.strip()`.
  2. `amount_cents` deve ser estritamente um inteiro (`type(amount_cents) is int`, rejeitando `bool`, `float` ou `str`).
  3. `amount_cents` deve ser estritamente maior que zero (`amount_cents > 0`).
- **Comportamento em Falha:** Levanta `InvalidCreditError` imediatamente sem tocar no banco nem registrar o `event_id`.

### 2.2. Modelo de Dados e Idempotência Persistente
- **Constraint no Banco:** Definir `event_id TEXT PRIMARY KEY` na tabela `applied_events`.
- **Estratégia de Inserção:**
  - Uso de `INSERT OR IGNORE INTO applied_events (event_id, account_id, amount_cents) VALUES (?, ?, ?)` dentro de uma transação exclusiva.
  - Verificação de `cursor.rowcount`:
    - Se `rowcount == 1`: O evento é **inédito**. Procede com a atualização do saldo da conta.
    - Se `rowcount == 0`: O evento é **duplicado**. Não toca no saldo da conta e retorna `applied=False` com o saldo atual da conta.

### 2.3. Configuração do SQLite para Alta Concorrência
- **Modo WAL (Write-Ahead Logging):**
  - Executar `PRAGMA journal_mode = WAL;` na inicialização do banco.
  - Permite leitores simultâneos com escritores, eliminando gargalos em sistemas multi-worker.
- **Busy Timeout:**
  - Configurar `PRAGMA busy_timeout = 5000;` e `sqlite3.connect(..., timeout=5.0)` para retries automáticos no nível do engine C do SQLite antes de levantar erro de lock.
- **Transações Atômicas Imediatas:**
  - Abrir transações de escrita com `BEGIN IMMEDIATE` para adquirir a trava de escrita no início da transação, prevenindo *deadlocks* entre conexões concorrentes.

### 2.4. Atualização Atômica de Saldo
- Utilização de comando SQL atômico via cláusula `UPSERT` (`ON CONFLICT`) com `RETURNING`:
  ```sql
  INSERT INTO accounts (account_id, balance_cents)
  VALUES (?, ?)
  ON CONFLICT(account_id) DO UPDATE SET balance_cents = balance_cents + excluded.balance_cents
  RETURNING balance_cents;
  ```
- Garante atomicidade, elimina *lost-updates* e evita queries adicionais de `SELECT`.

---

## 3. Estrutura do Novo Schema do Banco

```sql
PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS applied_events (
    event_id     TEXT    PRIMARY KEY,
    account_id   TEXT    NOT NULL,
    amount_cents INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id    TEXT    PRIMARY KEY,
    balance_cents INTEGER NOT NULL DEFAULT 0
);
```

---

## 4. Plano de Execução Passo a Passo

1. **Atualizar `ledger.py`:**
   - Adicionar método `_validate_credit_input(event_id, account_id, amount_cents)`.
   - Ajustar `SCHEMA` com `event_id TEXT PRIMARY KEY` e pragmas de concorrência (`WAL`, `busy_timeout`).
   - Ajustar `_transaction` para suportar transações `BEGIN IMMEDIATE` e isolamento correto.
   - Reescrever `apply_credit` para usar `INSERT OR IGNORE` + verificação de `rowcount` e atualização atômica de `accounts`.
   - Garantir que `balance(account_id)` funcione sob leitura direta e limpa.
   - Remover `self._processed_event_ids: set[str]`.
2. **Validação com Testes Automatizados:**
   - Executar `pytest tests/test_ledger.py` (testes originais do desafio devem todos passar).
   - Executar `pytest tests/jvtests.py` (todos os 15 testes de cenários bancários e concorrência devem passar 100%).
   - Executar `pytest` em toda a suíte.
3. **Teste Manual via CLI:**
   - Testar o fluxo ponta a ponta com `python cli.py`.