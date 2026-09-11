# Plano Arquitetural de Resolução (`plan.md`)

Este documento descreve uma implementação para o desafio ([README.md](README.md)) e para os cenários da suíte ([tests/jvtests.md](tests/jvtests.md)). A validação de domínio fica no backend e o SQLite protege as invariantes persistentes entre threads, instâncias e processos. Visando uma implementação simples com decisõess modernas, robustas e escaláveis. 

## 1. Problemas Identificados

1. **Idempotência apenas em memória:** `self._processed_event_ids` é perdido após restart e não é compartilhado entre instâncias ou processos.
2. **Race condition na deduplicação:** a checagem no `set` ocorre antes de uma operação atômica; chamadas concorrentes podem creditar o mesmo evento duas vezes.
3. **Ausência de constraint de unicidade:** sem `PRIMARY KEY` ou `UNIQUE` em `applied_events.event_id`, o banco não consegue impedir duplicatas.
4. **Validação de domínio incompleta:** IDs vazios, whitespace, `None`, tipos monetários incompatíveis, `bool`, zero e valores negativos podem ser aceitos ou causar erros internos do SQLite.
5. **Transação e concorrência não explícitas:** o caminho de leitura/modificação precisa garantir que o registro do evento e a atualização do saldo sejam uma única operação atômica.
6. **Bloqueios sob carga:** o SQLite permite apenas um escritor por vez. Sem timeout configurado e uma transação de escrita bem definida, a carga concorrente pode expor `database is locked`.

WAL melhora a convivência entre leitores e escritores, mas não permite vários escritores simultâneos. A estratégia deve aguardar corretamente o escritor anterior e manter as transações curtas.

## 2. Decisões Arquiteturais

### 2.1. Contrato e validação no backend

Preservar a API atual:

```python
CreditLedger(database_path)
ledger.apply_credit(event_id, account_id, amount_cents)
ledger.balance(account_id)
CreditResult
InvalidCreditError
```

Adicionar `_validate_credit_input(event_id, account_id, amount_cents)` no início de `apply_credit`, antes de abrir conexão ou transação:

1. `event_id` e `account_id` devem ter `type(value) is str` e `value.strip()` não vazio.
2. `amount_cents` deve satisfazer `type(amount_cents) is int`, rejeitando explicitamente `bool`, `float`, `str` e `None`.
3. `amount_cents` deve ser estritamente maior que zero.
4. A falha deve levantar `InvalidCreditError`, sem tocar no banco e sem reservar o `event_id`.
5. Não converter silenciosamente tipos nem alterar identificadores válidos.

Esta camada é escalável porque fornece erros de domínio previsíveis antes da persistência. Ela não substitui as constraints SQL: o banco continua sendo a proteção contra chamadas concorrentes e futuros consumidores da tabela.

### 2.2. Schema e idempotência persistente

Usar `event_id` como chave primária e manter valores essenciais como `NOT NULL`:

```sql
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

A fonte de verdade da idempotência é o banco. Remover completamente o `set` de eventos processados.

### 2.3. Conexões e concorrência SQLite

1. Abrir uma conexão nova por operação; não compartilhar conexões entre threads.
2. Configurar `sqlite3.connect(..., timeout=5.0)` e `PRAGMA busy_timeout = 5000`.
3. Configurar `PRAGMA journal_mode = WAL` na inicialização do banco.
4. Usar `BEGIN IMMEDIATE` somente no caminho de escrita, adquirindo a trava de escrita antes do read/modify/write.
5. Fazer `commit`, `rollback` e fechamento determinísticos.
6. Não usar um `threading.Lock` como garantia de correção: ele só protegeria threads da mesma instância e não resolveria instâncias ou processos diferentes.

WAL pode criar os arquivos auxiliares `ledger.db-wal` e `ledger.db-shm`; o diretório do banco precisa ser gravável.

### 2.4. Caminho atômico de aplicação

Depois da validação, dentro de uma transação iniciada com `BEGIN IMMEDIATE`:

```sql
INSERT OR IGNORE INTO applied_events (event_id, account_id, amount_cents)
VALUES (?, ?, ?)
```

1. Se `rowcount == 1`, o evento é novo. Criar a conta se necessário e incrementar o saldo com aritmética SQL:

   ```sql
   INSERT INTO accounts (account_id, balance_cents)
   VALUES (?, 0)
   ON CONFLICT(account_id) DO NOTHING;

   UPDATE accounts
   SET balance_cents = balance_cents + ?
   WHERE account_id = ?;
   ```

   Ler o saldo atual na mesma transação e retornar `CreditResult(applied=True, ...)`.

2. Se `rowcount == 0`, o evento já existe. Não alterar `applied_events` nem `accounts`, mesmo se a nova conta ou quantia forem diferentes. Ler o saldo atual da conta informada no retry e retornar `CreditResult(applied=False, ...)`, conforme o contrato dos testes.
3. Commitar o registro do evento e o saldo juntos. Em qualquer exceção, fazer rollback e fechar a conexão.

Preferir `UPDATE` seguido de `SELECT` para manter compatibilidade com versões de SQLite presentes em diferentes builds do Python 3.11. Usar `RETURNING` apenas se uma versão mínima do SQLite for explicitamente fixada.

### 2.5. Leitura de saldo

`balance(account_id)` deve usar uma conexão separada e uma consulta somente leitura. Para conta inexistente, retornar `0` sem criar registros ou alterar o banco.

## 3. Plano de Implementação

1. Atualizar `ledger.py`:
   - remover `_processed_event_ids`;
   - adicionar `_validate_credit_input`;
   - ajustar schema e pragmas;
   - garantir conexões por operação;
   - implementar `BEGIN IMMEDIATE`;
   - reescrever `apply_credit` com `INSERT OR IGNORE` e `rowcount`;
   - atualizar saldo com SQL atômico;
   - preservar `balance` e a API pública.
2. Não usar `INSERT OR IGNORE` antes da validação, pois essa cláusula pode ocultar violações de constraints que deveriam ser investigadas.
3. Manter dinheiro como centavos inteiros; não usar ponto flutuante nem coerção implícita.
4. Manter o escopo fora de ORM, pool de conexões, filas e distributed locking.

## 4. Matriz de Verificação

Os testes devem comprovar:

- aplicação básica, acumulação e independência entre contas;
- deduplicação após restart;
- IDs vazios, whitespace e `None`;
- valores `float`, `str`, `bool`, zero e negativos;
- eventos inválidos sem reservar o `event_id`;
- mesmo evento concorrente na mesma instância;
- mesmo evento concorrente em múltiplas instâncias;
- eventos diferentes acumulando sob concorrência;
- mistura de eventos válidos, retries e entradas inválidas;
- payload alterado em retry sem alterar o saldo;
- retorno do saldo atual em duplicatas;
- reconciliação entre `SUM(applied_events.amount_cents)` e `accounts.balance_cents`.

Executar:

```bash
python -m pytest tests/test_ledger.py -q
python -m pytest tests/jvtests.py -q
python -m pytest -q
```

Adicionar um teste focused com `multiprocessing` ou `ProcessPoolExecutor` contra o mesmo arquivo de banco em jvtests.py. Isso valida a fronteira entre processos, que testes somente com threads não cobrem completamente. Não enfraquecer os testes existentes.

Também verificar o banco com SQL somente leitura, confirmando uma linha por evento aplicado e a reconciliação de totais por conta.

## 5. Verificação Manual da CLI

Com um banco novo:

```bash
python cli.py evt-abc123 acc-42 1000
python cli.py evt-abc123 acc-42 1000
```

A primeira chamada deve aplicar o crédito. A segunda deve indicar duplicata e manter o saldo. O mesmo comportamento deve permanecer após recriar a instância de `CreditLedger`.

Opcionalmente, endurecer `cli.py` para tratar texto monetário inválido como erro controlado de uso, em vez de deixar `ValueError` escapar. Essa melhoria deve permanecer separada do núcleo do ledger se não fizer parte do contrato do desafio.

## 6. Arquivos Envolvidos

- [ledger.py](ledger.py): validação, schema, conexões, transações, idempotência, saldo e leitura.
- [tests/test_ledger.py](tests/test_ledger.py): contrato e comportamento básico.
- [tests/jvtests.py](tests/jvtests.py): validação, concorrência, payload adulterado e auditoria.
- [tests/jvtests.md](tests/jvtests.md): justificativa dos cenários e documentação dos testes.
- [README.md](README.md): contrato público e premissas de execução.
- [cli.py](cli.py): entrada de linha de comando e tratamento opcional de erros.
- [requirements.txt](requirements.txt), [pytest.ini](pytest.ini) e [.github/workflows/ci.yml](.github/workflows/ci.yml): dependências e execução de CI.

## 7. Considerações Futuras

1. Se o banco puder sobreviver ao ciclo do desafio, substituir a suposição de banco novo por migração explícita de schema.
2. Se for necessário suportar builds antigos do SQLite, manter `UPDATE` mais `SELECT` e documentar a compatibilidade.
3. Se a carga crescer além do perfil de um SQLite local, migrar a mesma lógica de invariantes para um banco servidor com constraints únicas e transações equivalentes, sem levar locks Python para a camada de consistência.

## 8. Detalhes a serem considerados

### 8.1. Tipo e limite de `amount_cents`

- Na API Python, `amount_cents` deve ser `int` e nunca `float`. Valores monetários não devem passar por ponto flutuante, pois `0.1`, por exemplo, não tem representação binária exata.
- Usar `type(amount_cents) is int`, e não apenas `isinstance(amount_cents, int)`, porque `bool` é subclasse de `int` em Python. Assim, `True` não pode representar um crédito de um centavo.
- Python suporta inteiros de precisão arbitrária, mas o tipo `INTEGER` do SQLite é um inteiro assinado de 64 bits. Portanto, a aplicação deve definir um limite explícito compatível com o banco:

    ```python
    SQLITE_INTEGER_MAX = 2**63 - 1
    ```

- O limite deve ser aplicado ao valor individual e, idealmente, também ao saldo resultante. Sem essa verificação, um valor Python muito grande pode falhar ao ser enviado ao SQLite ou a soma pode ultrapassar o domínio suportado pelo banco.
- Para este desafio, uma regra simples é aceitar `1 <= amount_cents <= SQLITE_INTEGER_MAX` e rejeitar valores que fariam o saldo exceder esse máximo com `InvalidCreditError` ou uma exceção de domínio equivalente. Em uma aplicação financeira real, o limite de negócio provavelmente seria muito menor, por exemplo, um máximo por evento e por conta.
- Não usar `SMALLINT`, `INT32` ou `BIGINT` esperando que SQLite aplique esses tamanhos: SQLite usa afinidade de tipo e armazena `INTEGER` dentro do limite assinado de 64 bits. O schema deve declarar `INTEGER NOT NULL`, e os limites de negócio devem ser validados no backend.
- Não aceitar strings numéricas como `"1000"` nem fazer `int(value)` dentro do ledger. A CLI pode converter argumentos textuais antes de chamar a API, mas a API deve manter um contrato estrito para evitar coerções inesperadas.

### 8.2. Overflow e saldo atômico

- A expressão `balance_cents = balance_cents + ?` é atômica em relação às outras escritas, mas a atomicidade não substitui a validação de faixa numérica.
- Antes de creditar, é necessário decidir como verificar o saldo máximo sem criar uma race condition. A verificação deve acontecer dentro de `BEGIN IMMEDIATE`, depois que a transação adquiriu a trava de escrita, ou ser incorporada à própria atualização:

    ```sql
    UPDATE accounts
    SET balance_cents = balance_cents + ?
    WHERE account_id = ?
        AND balance_cents <= ? - ?;
    ```

- Se a atualização condicionada não afetar uma linha, a transação deve falhar como erro de domínio e sofrer rollback. O evento não pode permanecer registrado se o saldo não foi atualizado.
- O limite de saldo é uma decisão de produto. O plano deve documentar o limite adotado, em vez de depender de um overflow acidental do driver ou do SQLite.

### 8.3. Identificadores e whitespace

- Validar `event_id` e `account_id` antes do banco, incluindo `None`, strings vazias e strings compostas somente por whitespace.
- Usar `strip()` apenas para verificar se o valor é vazio. Não salvar automaticamente o valor aparado sem uma decisão explícita de normalização: `"evt-1"` e `" evt-1 "` podem ser identificadores diferentes para o contrato atual.
- Não fazer `lower()`, normalização Unicode ou remoção de caracteres silenciosamente. Se IDs forem case-insensitive ou tiverem formato específico, isso deve ser uma regra explícita e testada.
- `str.isspace()` e `strip()` tratam mais do que o espaço ASCII; isso é útil contra tabs, quebras de linha e whitespace Unicode. Ainda assim, não confundir validação de não vazio com validação de formato. Um ID não vazio pode continuar precisando de regras de tamanho e caracteres permitidos.
- Em produção, considerar limites de tamanho para evitar entradas abusivamente grandes. Essa regra deve ser definida antes de adicionar um `CHECK` SQL correspondente.

### 8.4. Ordem das operações e falhas parciais

- Validar tudo antes de abrir a transação. Um evento inválido não deve criar banco, conta, linha em `applied_events` nem arquivo de WAL como efeito da tentativa.
- Inserir o evento e atualizar o saldo na mesma transação. Nunca fazer `commit` entre essas duas operações.
- Não registrar primeiro e atualizar o saldo depois em outra transação: uma falha entre as duas etapas quebraria a reconciliação da auditoria.
- Não atualizar o saldo antes de garantir a inserção inédita do evento: um retry poderia gerar crédito duplicado.
- Usar `INSERT OR IGNORE` somente depois da validação. A cláusula ignora conflitos e pode esconder problemas de schema ou de dados se for usada como mecanismo genérico de tratamento de erros.
- Garantir que o resultado só seja devolvido depois de a transação ter sido commitada. Retornar `applied=True` antes do commit pode informar sucesso mesmo que o commit falhe.

### 8.5. Semântica de duplicata e payload adulterado

- O `event_id` é a chave de idempotência. Depois que o evento existe, `account_id` e `amount_cents` recebidos em um retry não devem substituir os valores persistidos.
- Um retry com outra conta ou outra quantia deve ser ignorado e não pode criar uma conta nova nem alterar a conta original.
- O campo `balance_cents` do resultado de uma duplicata deve ser lido no momento do retry, não reutilizado do primeiro processamento. Créditos posteriores podem ter mudado o saldo.
- Se o produto precisar detectar fraude ou erro de integração, pode registrar métricas/logs para payload divergente, mas isso não deve transformar o retry em uma segunda aplicação.

### 8.6. Concorrência, threads e processos

- `check-then-insert` em Python não é uma operação atômica. A decisão precisa ser feita pela constraint `PRIMARY KEY` e pelo resultado do `INSERT OR IGNORE` dentro da transação.
- Criar uma conexão por chamada evita compartilhar um objeto `sqlite3.Connection` entre threads e deixa o SQLite controlar a coordenação entre processos.
- `check_same_thread=False` não torna uma conexão segura; não deve ser usado como substituto para conexões independentes e transações corretas.
- `BEGIN IMMEDIATE` serializa escritores desde o início da operação. Isso reduz ambiguidades, mas exige `busy_timeout` suficiente e transações curtas.
- WAL permite leitores enquanto uma escrita está em andamento, mas todos os escritores continuam aguardando sua vez. `timeout` e `busy_timeout` são limites de espera, não garantias de sucesso infinito.
- Evitar chamadas lentas, I/O externo, logs bloqueantes ou trabalho de CPU dentro da transação. A trava de escrita deve cobrir somente as consultas necessárias.
- Em testes com `ThreadPoolExecutor`, sincronizar o início das chamadas com `Barrier`, mas não usar o resultado de uma thread como evidência de ordenação. O que importa é exatamente um `applied=True`, ausência de lock errors e saldo final correto.
- Em Windows, testes multiprocessos precisam proteger a criação de processos com `if __name__ == "__main__":`. Isso é uma preocupação do teste, não deve contaminar a implementação do ledger.

### 8.7. Inicialização e schema existente

- `PRAGMA journal_mode = WAL` é uma configuração persistente do arquivo e pode retornar um valor diferente se o banco estiver bloqueado. A inicialização deve verificar o resultado ou falhar claramente, em vez de assumir que o pragma foi aplicado.
- Aplicar `journal_mode` e `busy_timeout` em cada conexão quando apropriado: algumas pragmas são por conexão, enquanto o modo de journal é associado ao banco.
- Não executar `PRAGMA journal_mode = WAL` em memória compartilhada ou em caminhos que não sejam arquivos normais sem confirmar o suporte do ambiente.
- `CREATE TABLE IF NOT EXISTS` não corrige schema legado. Antes de abrir um banco existente, verificar a versão do schema ou exigir migração explícita.
- WAL cria arquivos auxiliares. Rotinas de backup, limpeza e cópia do banco devem considerar o arquivo principal e o estado do WAL; copiar somente `ledger.db` durante uma escrita pode produzir backup inconsistente.

### 8.8. Integridade da auditoria

- `applied_events` deve representar somente eventos efetivamente aplicados. Não inserir eventos inválidos, tentativas duplicadas ou operações que falharam por overflow.
- A reconciliação por conta deve considerar que o saldo de uma conta pode ser zero e que uma conta inexistente não precisa aparecer em `accounts`.
- Para reforçar a integridade, a implementação pode verificar após cada aplicação que a atualização afetou exatamente uma conta. Se isso não ocorrer, lançar erro e fazer rollback.
- Consultas de auditoria devem usar `COALESCE(SUM(...), 0)` quando uma conta não possuir eventos, evitando comparar `NULL` com zero.

### 8.9. CLI, observabilidade e erros

- A API do ledger deve emitir `InvalidCreditError` para entrada inválida; a CLI deve traduzir esse erro para uma mensagem e código de saída estáveis.
- `int(raw_amount)` na CLI pode lançar `ValueError` antes de chegar ao ledger. Tratar esse caso separadamente como erro de uso, sem ampliar o contrato interno para aceitar strings.
- Não transformar qualquer `sqlite3.OperationalError` em `InvalidCreditError`: erro de disco cheio, schema quebrado ou corrupção não são erros de validação.
- Logs devem evitar registrar dados sensíveis desnecessários. Para diagnosticar duplicatas, registrar o `event_id` com cuidado e, se necessário, um identificador de correlação.

### 8.10. Mapear excessões em um arquivos exceptions.py para que eu possa apenas chamá-las quando ocorrerem

### 8.11. Não modificar os arquivos listados como a não ser alterados no README.md
