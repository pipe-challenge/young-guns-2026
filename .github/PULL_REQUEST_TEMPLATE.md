## O que foi feito

"Ao analisar o comportamento da aplicação, identifiquei falhas críticas de arquitetura (condição de corrida e amnésia de dados) causadas pela dependência de um set volátil em memória. Para garantir a integridade do sistema, implementei as seguintes melhorias:

1. **Idempotência no Banco:** Defini `event_id` como `PRIMARY KEY` na tabela `applied_events`, transferindo o controle de duplicidade para o SQLite.
2. **Tratamento de Exceções:** Implementei um bloco `try/except` para capturar a rejeição do banco (`sqlite3.IntegrityError`) ao tentar inserir eventos repetidos, retornando `CreditResult(applied=False)` de forma controlada.
3. **Padrão Fail-Fast:** Removi o `set` em memória e adicionei validações imediatas no início do método `apply_credit` para rejeitar IDs vazios ou valores de crédito negativos/zerados antes de abrir a transação de banco de dados.

## Como você provou que funciona

Criei novos testes usando `pytest` e `threading`. Inicialmente, executei o teste de concorrência na branch `main`, provando visualmente a falha ao simular múltiplas requisições simultâneas.

Após a refatoração, o mesmo cenário foi executado (10 *threads* enviando o mesmo evento). O SQLite barrou a duplicidade com sucesso, e o teste provou que o crédito foi contabilizado apenas uma única vez, resolvendo a vulnerabilidade de concorrência.

## Uso de AI

Apoiei-me na IA para:
* Acelerar o entendimento da sintaxe da linguagem Python e da estrutura de testes da *stack*.
* Validar e reforçar a lógica dos validadores de dados na entrada do método.
* Gerar variações estruturais precisas para compor os novos testes de concorrência e *fail-fast*.
* O que descartei: sugestões focadas no uso de travas na memória (*mutex/locks*), optando por resolver na raiz (camada de dados) com chave primária.

## Checklist

- [X] `pytest` passa localmente
- [X] Adicionei pelo menos 2 testes novos, um deles de concorrência
- [X] Não alterei as asserções dos testes existentes

## Vídeo

Demonstração do erro de concorrência na `main` seguido da apresentação técnica da solução e dos testes aprovados.

- Link: https://drive.google.com/file/d/1qD_TcfJZUAK6Er_XgB3cBAcuhrkbNa8l/view?usp=sharing