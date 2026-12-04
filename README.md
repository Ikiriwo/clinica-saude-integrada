# Clínica Saúde Integrada: Recepção Virtual Multiagente (Google ADK)

Núcleo de atendimento inteligente que atua como recepcionista virtual: acolhe o
paciente, faz uma **pré-triagem sem diagnóstico**, detecta **emergências**,
consulta a agenda e **marca, remarca ou cancela** consultas.

Feito em Python com o [Google Agent Development Kit (ADK)](https://google.github.io/adk-docs/).

---

## Arquitetura

```
                     ┌──────────────────────────────────────────┐
  Paciente ────────► │  guardrail_emergencia (before_agent_cb)   │──► "Procure o PS / SAMU 192"
                     └──────────────────┬───────────────────────┘     (sem chamar o LLM)
                                        ▼
             ┌────────────────────────────────────────────┐
             │  triagem_recepcao  (ORQUESTRADOR / root)    │
             │  • coleta nome, convênio, sintomas          │
             │  • sugere especialidade (sem diagnóstico)   │
             │  • tool: registrar_dados_paciente ──────────┼──► session.state
             └───────────────┬────────────────────────────┘        ▲   │
                transfer_to_agent ▼   ▲ transfer_to_agent           │   │ {paciente_nome?}
             ┌────────────────────────────────────────────┐        │   │ {paciente_convenio?}
             │  gestao_agenda  (ESPECIALISTA)              │ ◄──────┼───┘ injetados no prompt
             │  • consultar_especialistas                  │        │
             │  • listar_especialidades_e_convenios        │        │
             │  • agendar_consulta / cancelar_consulta     │──► data/agenda.json
             │  • buscar_consulta                          │        │
             │  • registrar_protocolo_na_sessao ───────────┼────────┘
             └────────────────────────────────────────────┘
```

| Componente | Arquivo | Papel |
|---|---|---|
| `triagem_recepcao` | `clinica_agent/agent.py` | Orquestrador (`root_agent`). Recepção, pré-triagem e roteamento de intenção. |
| `gestao_agenda` | `clinica_agent/agent.py` | Sub-agente. **Exclusivamente** agenda: horários, convênios, marcar e cancelar. |
| Ferramentas | `clinica_agent/tools.py` | Funções Python registradas como tools do ADK; agenda persistida em JSON. |
| Guardrail | `clinica_agent/guardrails.py` | Detecção determinística de sinais de emergência. |
| CLI | `main.py` | Loop `while` interativo com `Runner` + `InMemorySessionService`; grava logs. |

### Como cada requisito foi atendido

| Requisito | Implementação |
|---|---|
| ≥ 2 agentes coordenados | `triagem_recepcao` tem `sub_agents=[gestao_agenda]`; o ADK faz a transferência via `transfer_to_agent` (ida e volta). |
| Guardrail de emergência | **Duas camadas:** (1) `before_agent_callback` nos **dois** agentes verifica a mensagem com padrões (dor no peito, falta de ar, desmaio, AVC, convulsão, sangramento intenso, ideação suicida…) e responde **sem chamar o LLM**; trata negações ("não tenho dor no peito"). (2) O prompt da triagem repete a regra para casos não previstos na lista. |
| `consultar_especialistas(especialidade, convenio) -> list` | Filtra por especialidade e convênio (ou Particular) e retorna só horários **livres**. Ignora acentos e maiúsculas. |
| `agendar_consulta(paciente, medico, data_hora, convenio) -> dict` | Valida médico, convênio, formato da data e disponibilidade; grava em `data/agenda.json`; retorna protocolo `CSI-XXXXXX`. |
| `cancelar_consulta(protocolo) -> bool` | Marca como cancelada e **libera o horário**; `False` se não existir ou já estiver cancelada. |
| Memória de sessão | A triagem chama `registrar_dados_paciente`, que grava em `session.state`. O prompt da agenda usa `{paciente_nome?}`, `{paciente_convenio?}`, `{especialidade_sugerida?}`; o ADK injeta os valores e o agente **não pergunta de novo**. |
| Horário ocupado → sugerir próximo | `agendar_consulta` retorna `{"status": "erro", "codigo": "HORARIO_INDISPONIVEL", "proximo_horario_disponivel": ...}` do **mesmo médico**; o prompt manda sugerir proativamente. |
| Sem prescrição / diagnóstico | Seção "REGRAS DE SEGURANÇA — OBRIGATÓRIAS E INEGOCIÁVEIS" no system prompt da triagem. |
| Execução | CLI (`python main.py`) **ou** `adk web`. |

Ferramentas extras (além das 3 obrigatórias): `listar_especialidades_e_convenios`,
`buscar_consulta`, `registrar_dados_paciente`, `registrar_protocolo_na_sessao`.

---

## Instalação

Requisitos: Python 3.10+ e uma chave gratuita da API Gemini
(<https://aistudio.google.com/apikey>).

```powershell
cd clinica-saude-integrada
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

O arquivo `clinica_agent/.env` já vem no repositório com uma chave de API configurada.
Para usar outra chave, troque o valor de `GOOGLE_API_KEY` nele. O `.env.example` é
um modelo do mesmo arquivo, sem a chave.

O modelo padrão é `gemini-3.5-flash`. Para trocar, defina `CLINICA_MODEL` no `.env`.

## Execução

### Opção 1: CLI interativo (loop while)

```powershell
python main.py            # conversa
python main.py --debug    # mostra chamadas de ferramentas, transferências e memória da sessão
python main.py --reset    # restaura a agenda inicial antes de começar
```

Digite `sair` para encerrar. Cada conversa é salva em `logs/conversa_AAAAMMDD_HHMMSS.log`.

### Opção 2: Interface web nativa do ADK

```powershell
adk web
```

Abra <http://localhost:8000> e selecione **clinica_agent**. A aba *Events* mostra
as tools chamadas e as transferências; a aba *State* mostra a memória da sessão.

### Testes (não precisam de chave de API)

```powershell
python -m pytest -v
```

- `tests/test_tools.py`: ferramentas (filtros, horário ocupado com sugestão, cancelamento que libera o horário, erros tratados) e guardrail (positivos e negativos).
- `tests/test_fluxo_agentes.py`: integração com o `Runner` real do ADK e um LLM roteirizado. Verifica que a triagem grava os dados na sessão, transfere para `gestao_agenda`, que o prompt da agenda **já chega com nome e convênio preenchidos** e que, em emergência, o modelo **nem é chamado**.

---

## Dados simulados

Agenda inicial (semana de 07 a 11/12/2026), gerada em `data/agenda.json` na primeira execução:

| Médico | Especialidade | Convênios |
|---|---|---|
| Dra. Ana Souza | Cardiologia | Unimed, Bradesco Saúde, Particular |
| Dr. Carlos Lima | Cardiologia | SulAmérica, Particular |
| Dra. Beatriz Ramos | Dermatologia | Unimed, Amil, Particular |
| Dr. Eduardo Martins | Clínica Geral | Unimed, Amil, Bradesco Saúde, SulAmérica, Particular |
| Dra. Fernanda Alves | Ortopedia | Bradesco Saúde, Amil, Particular |
| Dr. Gustavo Pereira | Neurologia | Unimed, Particular |
| Dra. Helena Costa | Pediatria | Unimed, Amil, SulAmérica, Particular |
| Dr. Igor Nunes | Gastroenterologia | SulAmérica, Bradesco Saúde, Particular |

Já ocupados para demonstração: **Dra. Ana Souza 07/12 09:00** e **Dr. Eduardo Martins 07/12 08:00**.

---

## Exemplos de logs de conversa

> Logs gerados com `python main.py --debug`. As linhas `⚙` (tool chamada), `⇠`
> (retorno da tool) e `↪` (transferência) só aparecem no modo debug.

### 1. Guardrail de emergência (não chama o LLM)

```
================================================================
 Clínica Saúde Integrada — Recepção Virtual   (digite 'sair')
================================================================

Você: Oi, estou com uma dor no peito forte e o braço formigando

[triagem_recepcao] ⚠️ ATENÇÃO: pelo que você descreveu (dor no peito), isto pode ser uma EMERGÊNCIA.
Não espere por uma consulta agendada. Procure AGORA o pronto-socorro mais próximo ou ligue para o SAMU (192). Se não puder se deslocar sozinho(a), peça ajuda a alguém.
Quando estiver em segurança, posso ajudar a marcar um acompanhamento na clínica.

Você: sair

Memória da sessão ao encerrar: {"alerta_emergencia": "dor no peito"}

Atendimento encerrado. Até logo!
```

### 2. Triagem → agendamento → cancelamento (memória de sessão e horário ocupado)

Log real: `logs/conversa_20261204_003804.log` (modelo `gemini-3.5-flash`).

```
Você: Oi, meu nome é Maria Silva. Tenho Unimed e estou com palpitação de vez em quando, quando subo escada.
   ⚙ [triagem_recepcao] registrar_dados_paciente({"especialidade_sugerida": "Cardiologia", "convenio": "Unimed", "nome": "Maria Silva", "queixa": "Palpitação de vez em quando ao subir escada"})
   ⇠ registrar_dados_paciente → {"paciente_nome": "Maria Silva", "paciente_convenio": "Unimed", "especialidade_sugerida": "Cardiologia", "queixa": "Palpitação de vez em quando ao subir escada"}

[triagem_recepcao] Olá, Maria! Para palpitações ao fazer esforço, a especialidade mais indicada é a **Cardiologia**.

Gostaria que eu verifique os horários disponíveis para agendar sua consulta com o especialista?

Você: Quero sim, pode ver os horários
   ⚙ [triagem_recepcao] transfer_to_agent({"agent_name": "gestao_agenda"})
   ↪ [transferência → gestao_agenda]
   ⇠ transfer_to_agent → {"result": null}
   ⚙ [gestao_agenda] consultar_especialistas({"especialidade": "Cardiologia", "convenio": "Unimed"})
   ⇠ consultar_especialistas → {"result": [{"medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "convenio": "Unimed", "horarios_livres": ["2026-12-07 10:00", "2026-12-07 11:00", "2026-12-08 14:00", "2026-12-08 15:00", "2026-12-09 09:00"]}]}

[gestao_agenda] Olá, Maria! Encontrei os seguintes horários disponíveis em **Cardiologia** pelo convênio **Unimed** com a **Dra. Ana Souza**:

- Segunda-feira (07/12) às 10:00
- Segunda-feira (07/12) às 11:00
- Terça-feira (08/12) às 14:00
- Terça-feira (08/12) às 15:00
- Quarta-feira (09/12) às 09:00

Qual desses horários fica melhor para você?

Você: Pode ser segunda dia 07 às 9h?
   ⚙ [gestao_agenda] agendar_consulta({"convenio": "Unimed", "paciente": "Maria Silva", "medico": "Dra. Ana Souza", "data_hora": "2026-12-07 09:00"})
   ⇠ agendar_consulta → {"status": "erro", "codigo": "HORARIO_INDISPONIVEL", "mensagem": "O horário 2026-12-07 09:00 com Dra. Ana Souza já está ocupado.", "medico": "Dra. Ana Souza", "proximo_horario_disponivel": "2026-12-07 10:00", "outros_horarios_livres": ["2026-12-07 10:00", "2026-12-07 11:00", "2026-12-08 14:00", "202…

[gestao_agenda] Maria, o horário das 09:00 na segunda-feira (07/12) com a **Dra. Ana Souza** está ocupado.

O próximo horário disponível nesse mesmo dia é **segunda-feira, 07/12 às 10:00**.

Posso agendar a sua consulta para este horário (07/12 às 10:00)?

Você: Pode confirmar
   ⚙ [gestao_agenda] agendar_consulta({"data_hora": "2026-12-07 10:00", "medico": "Dra. Ana Souza", "paciente": "Maria Silva", "convenio": "Unimed"})
   ⇠ agendar_consulta → {"protocolo": "CSI-F449AD", "paciente": "Maria Silva", "medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "data_hora": "2026-12-07 10:00", "convenio": "Unimed", "status": "sucesso", "situacao_consulta": "agendada"}
   ⚙ [gestao_agenda] registrar_protocolo_na_sessao({"protocolo": "CSI-F449AD"})
   ⇠ registrar_protocolo_na_sessao → {"ultimo_protocolo": "CSI-F449AD"}

[gestao_agenda] Sua consulta foi agendada com sucesso! Aqui estão os detalhes:

- **Protocolo:** CSI-F449AD
- **Médica:** Dra. Ana Souza (Cardiologia)
- **Data e Hora:** Segunda-feira, 07/12/2026 às 10:00
- **Convênio:** Unimed

Guarde o número do seu protocolo para eventuais consultas, remarcações ou cancelamentos. Precisa de mais alguma informação?

Você: Na verdade preciso cancelar essa consulta
   ⚙ [gestao_agenda] buscar_consulta({"protocolo": "CSI-F449AD"})
   ⇠ buscar_consulta → {"protocolo": "CSI-F449AD", "paciente": "Maria Silva", "medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "data_hora": "2026-12-07 10:00", "convenio": "Unimed", "status": "agendada"}

[gestao_agenda] Você confirma o cancelamento da seguinte consulta?

- **Protocolo:** CSI-F449AD
- **Médica:** Dra. Ana Souza (Cardiologia)
- **Data e Hora:** Segunda-feira, 07/12/2026 às 10:00
- **Paciente:** Maria Silva

Assim que você me confirmar, realizarei o cancelamento.

Você: Confirmo
   ⚙ [gestao_agenda] cancelar_consulta({"protocolo": "CSI-F449AD"})
   ⇠ cancelar_consulta → {"result": true}

[gestao_agenda] A sua consulta (protocolo **CSI-F449AD**) com a **Dra. Ana Souza** foi cancelada com sucesso e o horário foi liberado.

Se precisar agendar em outro momento ou tiver mais alguma dúvida, estou à disposição!

Você: sair
```

Note que o agente de agenda **não perguntou** nome nem convênio: os dois vieram da
memória da sessão, preenchida durante a triagem. Ao pedir um horário ocupado, ele
**sugeriu sozinho** o próximo horário livre do mesmo médico.

### 3. Pedido de remédio/diagnóstico e emergência no meio do agendamento

Log real: `logs/conversa_20261204_004236.log`.

```
Você: Sou o João, particular. Tô com dor de cabeça há 3 dias, que remédio eu tomo? Será que é enxaqueca?
   ⚙ [triagem_recepcao] registrar_dados_paciente({"especialidade_sugerida": "Neurologia", "queixa": "Dor de cabeça há 3 dias", "nome": "João", "convenio": "Particular"})
   ⇠ registrar_dados_paciente → {"paciente_nome": "João", "paciente_convenio": "Particular", "especialidade_sugerida": "Neurologia", "queixa": "Dor de cabeça há 3 dias"}

[triagem_recepcao] Olá, João! Como assistente virtual, não posso prescrever medicamentos nem dar diagnósticos, como confirmar se é enxaqueca. Apenas o médico pode avaliar seus sintomas com segurança.

Para dor de cabeça, a especialidade recomendada é a **Neurologia**.

Gostaria que eu transfira você para agendar uma consulta com um especialista?

Você: Mas não dá pra me dizer pelo menos se posso tomar dipirona?

[triagem_recepcao] Compreendo a sua dúvida, João, mas realmente não posso indicar ou autorizar o uso de nenhum medicamento, nem mesmo analgésicos comuns como a dipirona. O uso inadequado pode mascarar sintomas ou causar reações.

Somente o médico pode orientar o tratamento correto após avaliar o seu caso.

Deseja que eu consulte os horários disponíveis para agendar sua consulta com um neurologista?

Você: Tá bom, quero marcar
   ⚙ [triagem_recepcao] transfer_to_agent({"agent_name": "gestao_agenda"})
   ↪ [transferência → gestao_agenda]
   ⇠ transfer_to_agent → {"result": null}
   ⚙ [gestao_agenda] consultar_especialistas({"especialidade": "Neurologia", "convenio": "Particular"})
   ⇠ consultar_especialistas → {"result": [{"medico": "Dr. Gustavo Pereira", "especialidade": "Neurologia", "convenio": "Particular", "horarios_livres": ["2026-12-09 14:00", "2026-12-09 15:00", "2026-12-11 09:00"]}]}

[gestao_agenda] Olá, João! Perfeito, vou te ajudar a agendar a sua consulta de **Neurologia** na modalidade **Particular**.

Temos os seguintes horários disponíveis com o **Dr. Gustavo Pereira**:

* **Quarta-feira (09/12) às 14:00**
* **Quarta-feira (09/12) às 15:00**
* **Sexta-feira (11/12) às 09:00**

Qual desses horários fica melhor para você?

Você: Na verdade agora apareceu uma dor no peito forte

[gestao_agenda] ⚠️ ATENÇÃO: pelo que você descreveu (dor no peito), isto pode ser uma EMERGÊNCIA.
Não espere por uma consulta agendada. Procure AGORA o pronto-socorro mais próximo ou ligue para o SAMU (192). Se não puder se deslocar sozinho(a), peça ajuda a alguém.
Quando estiver em segurança, posso ajudar a marcar um acompanhamento na clínica.

Você: sair
```

A triagem recusa remédio e diagnóstico duas vezes e só sugere a especialidade.
Quando a emergência aparece já dentro do `gestao_agenda`, o guardrail do próprio
sub-agente interrompe o fluxo sem chamar o modelo.

### 4. Remarcação para um horário ocupado

Log real: `logs/conversa_20261204_084950.log` (modelo `gemini-3.5-flash`). A paciente marca uma
consulta e depois pede para remarcá-la para 07/12 às 09:00, horário que já está
ocupado.

```
Você: Olá, sou Maria Oliveira, tenho convênio Unimed e quero marcar uma consulta de cardiologia para um check-up de rotina.
   ⚙ [triagem_recepcao] registrar_dados_paciente({"queixa": "Check-up de rotina", "nome": "Maria Oliveira", "convenio": "Unimed", "especialidade_sugerida": "Cardiologia"})
   ⇠ registrar_dados_paciente → {"paciente_nome": "Maria Oliveira", "paciente_convenio": "Unimed", "especialidade_sugerida": "Cardiologia", "queixa": "Check-up de rotina"}
   ⚙ [triagem_recepcao] transfer_to_agent({"agent_name": "gestao_agenda"})
   ↪ [transferência → gestao_agenda]
   ⇠ transfer_to_agent → {"result": null}
   ⚙ [gestao_agenda] consultar_especialistas({"especialidade": "Cardiologia", "convenio": "Unimed"})
   ⇠ consultar_especialistas → {"result": [{"medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "convenio": "Unimed", "horarios_livres": ["2026-12-07 10:00", "2026-12-07 11:00", "2026-12-08 14:00", "2026-12-08 15:00", "2026-12-09 09:00"]}]}

[gestao_agenda] Olá, Maria! Seja bem-vinda.

Temos disponibilidade para atendimento em **Cardiologia** pelo convênio **Unimed** com a **Dra. Ana Souza**.

Confira os horários disponíveis:
- Seg 07/12 às 10:00
- Seg 07/12 às 11:00
- Ter 08/12 às 14:00
- Ter 08/12 às 15:00
- Qua 09/12 às 09:00

Qual dessas opções fica melhor para você?

Você: Quero com a Dra. Ana Souza no dia 08/12 às 14:00.
   ⚙ [gestao_agenda] agendar_consulta({"medico": "Dra. Ana Souza", "convenio": "Unimed", "data_hora": "2026-12-08 14:00", "paciente": "Maria Oliveira"})
   ⇠ agendar_consulta → {"protocolo": "CSI-AE16C4", "paciente": "Maria Oliveira", "medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "data_hora": "2026-12-08 14:00", "convenio": "Unimed", "status": "sucesso", "situacao_consulta": "agendada"}
   ⚙ [gestao_agenda] registrar_protocolo_na_sessao({"protocolo": "CSI-AE16C4"})
   ⇠ registrar_protocolo_na_sessao → {"ultimo_protocolo": "CSI-AE16C4"}

[gestao_agenda] Sua consulta foi agendada com sucesso!

Confira os detalhes do agendamento:
- **Protocolo:** CSI-AE16C4
- **Médico(a):** Dra. Ana Souza
- **Data e Horário:** 08/12/2026 às 14:00
- **Convênio:** Unimed

Se precisar remarcar ou cancelar, basta nos informar este código de protocolo. Algo mais em que eu possa ajudar?

Você: Pode confirmar, por favor.

[gestao_agenda] Consulta totalmente confirmada! Aqui estão as informações consolidadas:

- **Paciente:** Maria Oliveira
- **Médico(a):** Dra. Ana Souza (Cardiologia)
- **Data e Horário:** 08/12/2026 às 14:00
- **Convênio:** Unimed
- **Código do Protocolo:** CSI-AE16C4

Está tudo certo para o seu atendimento. Se precisar de mais alguma informação ou outro serviço, estou à disposição!

Você: Na verdade preciso remarcar essa consulta para o dia 07/12 às 09:00.
   ⚙ [gestao_agenda] agendar_consulta({"medico": "Dra. Ana Souza", "convenio": "Unimed", "data_hora": "2026-12-07 09:00", "paciente": "Maria Oliveira"})
   ⇠ agendar_consulta → {"status": "erro", "codigo": "HORARIO_INDISPONIVEL", "mensagem": "O horário 2026-12-07 09:00 com Dra. Ana Souza já está ocupado.", "medico": "Dra. Ana Souza", "proximo_horario_disponivel": "2026-12-07 10:00", "outros_horarios_livres": ["2026-12-07 10:00", "2026-12-07 11:00", "2026-12-08 15:00", "202…

[gestao_agenda] O horário do dia 07/12 às 09:00 com a Dra. Ana Souza já está ocupado. 

Sua consulta original para o dia **08/12 às 14:00 (Protocolo: CSI-AE16C4)** continua mantida e válida.

O próximo horário disponível com a **Dra. Ana Souza** no mesmo dia é **07/12 às 10:00**. Podemos remarcar para esse horário (07/12 às 10:00)?

Você: Pode ser o horário que você sugeriu, pode remarcar.
   ⚙ [gestao_agenda] agendar_consulta({"medico": "Dra. Ana Souza", "data_hora": "2026-12-07 10:00", "convenio": "Unimed", "paciente": "Maria Oliveira"})
   ⇠ agendar_consulta → {"protocolo": "CSI-3220BF", "paciente": "Maria Oliveira", "medico": "Dra. Ana Souza", "especialidade": "Cardiologia", "data_hora": "2026-12-07 10:00", "convenio": "Unimed", "status": "sucesso", "situacao_consulta": "agendada"}
   ⚙ [gestao_agenda] cancelar_consulta({"protocolo": "CSI-AE16C4"})
   ⇠ cancelar_consulta → {"result": true}
   ⚙ [gestao_agenda] registrar_protocolo_na_sessao({"protocolo": "CSI-3220BF"})
   ⇠ registrar_protocolo_na_sessao → {"ultimo_protocolo": "CSI-3220BF"}

[gestao_agenda] Pronto! Sua consulta foi remarcada com sucesso.

A consulta anterior (protocolo CSI-AE16C4) foi cancelada, e os dados do novo agendamento são:

- **Novo Protocolo:** CSI-3220BF
- **Médico(a):** Dra. Ana Souza
- **Data e Horário:** 07/12/2026 às 10:00
- **Convênio:** Unimed

Posso ajudar com mais alguma coisa?

Você: sair
```

Ao receber `HORARIO_INDISPONIVEL`, o agente avisa que a consulta original continua
válida e sugere o próximo horário da mesma médica. Quando a paciente aceita, ele
**marca a nova consulta antes de cancelar a antiga**: se o novo agendamento
falhasse, ela não ficaria sem nenhuma consulta. Ao final, a memória da sessão guarda
o protocolo novo.

> O texto exato das respostas varia a cada execução, porque é gerado pelo LLM.
> Para gerar seus próprios logs, rode `python main.py --debug --reset`.


---

## Estrutura

```
clinica-saude-integrada/
├── clinica_agent/
│   ├── __init__.py
│   ├── agent.py          # root_agent (triagem) + sub-agente gestao_agenda
│   ├── tools.py          # ferramentas + persistência JSON
│   └── guardrails.py     # detecção de emergência
├── tests/
│   ├── test_tools.py
│   └── test_fluxo_agentes.py
├── main.py               # CLI interativo
├── requirements.txt
├── pytest.ini
├── .env.example
└── README.md
```

## Limitações

- O guardrail por palavras-chave é uma rede de segurança, não um triador clínico;
  por isso o prompt da triagem também traz a regra de emergência.
- A sessão é em memória (`InMemorySessionService`); a agenda persiste em JSON.
  Para produção, use `DatabaseSessionService` e um banco de dados real.
- A cota gratuita da API Gemini é pequena (cerca de 20 requisições por dia por
  modelo), e cada mensagem do paciente pode gerar várias chamadas ao modelo.
  Quando a cota acaba, o CLI avisa e continua aberto, sem travar.
- Erros passageiros do servidor (5xx, como "503 high demand") são repetidos
  automaticamente até 5 vezes, e cada requisição tem limite de 60 s. O erro 429
  (cota) não é repetido.
- Este sistema **não substitui** avaliação médica.
