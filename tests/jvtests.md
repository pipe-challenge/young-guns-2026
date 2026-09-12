# Mapeamento de Testes e Baseline de Falhas (`tests/jvtests.py`)

Este documento mapeia todos os cenários de teste implementados em [`tests/jvtests.py`](jvtests.py), o status de execução no código original (antes de qualquer correção) e a relevância de cada teste para o comportamento esperado do desafio ([README.md]) com o objetivo de mapear possíveis cenários reais para começar a implementação.

> **Sobre Dependências:**  
> **Nenhuma dependência externa nova foi adicionada.** Todos os testes utilizam exclusivamente a biblioteca padrão do Python (`threading`, `concurrent.futures`, `sqlite3`) juntamente com o `pytest` já pré-configurado no projeto.

---

## 1. Validação de Entrada (Item 5 do README)

| Teste | Status Inicial | Relevância no Cenário |
| :--- | :---: | :--- |
| `test_rejects_empty_event_id` | ❌ **FALHOU** | **Contrato básico:** Um evento sem identificador não pode ser rastreado nem garantir idempotência. Deve levantar `InvalidCreditError` e não tocar no saldo. |
| `test_rejects_empty_account_id` | ❌ **FALHOU** | **Integridade contábil:** Creditar em conta vazia (`""`) cria contas fantasmas no banco. Deve levantar `InvalidCreditError`. |
| `test_rejects_zero_amount` | ❌ **FALHOU** | **Regra financeira:** Crédito de R$ 0,00 não altera patrimônio e suja a tabela de auditoria com ruído operacional. Deve ser recusado. |
| `test_rejects_negative_amount` | ❌ **FALHOU** | **Segurança financeira:** O método chama-se `apply_credit`. Aceitar valores negativos permitiria operações de débito não autorizadas ou fraude. |
| `test_rejected_event_id_can_be_reused_validly` | ❌ **FALHOU** | **Regra do README:** Se um webhook falha na validação de payload, o `event_id` **não** pode ser gravado como processado. Um retry corrigido com o mesmo ID deve ser aceito. |

---

## 2. Robustez Bancária: Tipagem e Sanitização

| Teste | Status Inicial | Relevância no Cenário |
| :--- | :---: | :--- |
| `test_rejects_whitespace_only_ids` | ❌ **FALHOU** | Em webhooks e integrações, strings como `"   "` ou `"\t\n"` são corrupções de dados. Sem sanitização (`.strip()`), contas anônimas seriam criadas. |
| `test_rejects_non_integer_or_boolean_amounts` | ❌ **FALHOU** | Em finanças, valores em centavos **não podem ser float** (perda de precisão binária IEEE-754) nem booleanos (em Python, `bool` herda de `int`, logo `True` equivaleria a 1 centavo). |
| `test_rejects_none_as_identifiers` | ❌ **FALHOU** | Entradas nulas (`None`) devem estourar a exceção de domínio `InvalidCreditError`, em vez de vazar exceções internas de baixo nível (`sqlite3.IntegrityError`). |

---

## 3. Concorrência e Paralelismo (Itens 3, 4 e 6 do README)

| Teste | Status Inicial | Relevância no Cenário |
| :--- | :---: | :--- |
| `test_concurrent_duplicate_events_same_instance` | ❌ **FALHOU** | **Obrigatório do desafio:** 10 threads enviam o mesmo `event_id` simultaneamente via `Barrier`. No código original, o set em memória não é atômico e resultou em 10 créditos aplicados em vez de 1. |
| `test_concurrent_duplicate_events_multiple_instances` | ❌ **FALHOU** | **Arquitetura multi-worker:** Várias instâncias de `CreditLedger` conectadas ao mesmo banco SQLite. Como o controle original era um `set()` local de cada objeto, cada worker duplicou o crédito. |
| `test_different_events_in_parallel_accumulate_correctly` | ✅ **PASSOU** | **Evitar lock excessivo:** Eventos diferentes (`evt-1`, `evt-2`) em paralelo devem somar perfeitamente, sem *deadlocks* ou perda de atualizações (*lost updates*). |

---

## 4. Idempotência e Retorno de Saldo

| Teste | Status Inicial | Relevância no Cenário |
| :--- | :---: | :--- |
| `test_duplicate_event_with_tampered_payload_does_not_affect_balance` | ✅ **PASSOU** | **Defesa contra adulteração:** Reenviar o mesmo `event_id` com conta ou valor diferente é rejeitado (`applied=False`) sem corromper saldos. |
| `test_duplicate_retry_returns_current_balance_of_account` | ✅ **PASSOU** | Quando um retry duplicado é ignorado (`applied=False`), o campo `balance_cents` deve refletir o saldo **atual real** da conta no momento da consulta. |

---

## 5. Auditoria Contábil e Estresse (*Chaos Mix*)

| Teste | Status Inicial | Relevância no Cenário |
| :--- | :---: | :--- |
| `test_ledger_audit_trail_reconciliation` | ❌ **FALHOU** | **Invariante contábil:** A soma histórica em `applied_events` precisa bater com `balance_cents` em `accounts`. No código original, valores negativos entraram no banco e quebraram a conciliação. |
| `test_high_concurrency_stress_traffic_mix` | ❌ **FALHOU** | **Cenário de pico real:** Disparo simultâneo de 40 requisições misturando eventos legítimos, retries agressivos e inputs inválidos. No original, todas as 40 foram aceitas (`assert 40 == 10`). |

---

## Resumo dos Resultados no Código Original

- **Total de testes:** 15
- ❌ **Falhas:** 12
- ✅ **Sucessos:** 3

> **Conclusão:** A suíte de testes comprova de forma contundente todas as fragilidades apontadas no `README.md` (idempotência frágil em memória, concorrência desprotegida e ausência de validações), constituindo a base ideal para demonstrar o "antes e depois" na gravação do vídeo.

