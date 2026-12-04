"""Definição dos agentes da Clínica Saúde Integrada.

Arquitetura:

    triagem_recepcao  (orquestrador, root_agent)
        └── gestao_agenda  (sub-agente especializado)

O orquestrador conversa com o paciente, faz a pré-triagem e transfere a
conversa para ``gestao_agenda`` (transferência nativa do ADK) quando o
paciente quer marcar, remarcar ou cancelar. Os dados coletados ficam no
``session.state`` e são injetados no prompt do agente de agenda pelos
marcadores ``{chave?}``, para que ele não pergunte de novo.
"""

from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.models import Gemini
from google.genai import types

from .guardrails import guardrail_emergencia
from .tools import (
    agendar_consulta,
    buscar_consulta,
    cancelar_consulta,
    consultar_especialistas,
    listar_especialidades_e_convenios,
    registrar_dados_paciente,
    registrar_protocolo_na_sessao,
)

NOME_MODELO = os.getenv("CLINICA_MODEL", "gemini-3.5-flash")

# Erros 5xx (ex.: "503 model is experiencing high demand") costumam ser
# passageiros: tenta de novo com espera crescente. O 429 (cota esgotada)
# fica de fora de propósito, porque repetir só consumiria mais cota.
MODELO = Gemini(
    model=NOME_MODELO,
    retry_options=types.HttpRetryOptions(
        attempts=5,
        initial_delay=2,
        max_delay=30,
        http_status_codes=[500, 502, 503, 504],
    ),
)

# Sem limite de tempo, uma requisição que trava no servidor prende a conversa
# indefinidamente. Com 60 s ela é abortada e entra no retry acima.
CONFIG_GERACAO = types.GenerateContentConfig(
    http_options=types.HttpOptions(timeout=60_000),
)

# Bloco de contexto compartilhado. O ADK substitui {chave?} pelo valor do
# session.state, ou por vazio quando a chave ainda não existe.
CONTEXTO_SESSAO = """
DADOS JÁ CONHECIDOS DO PACIENTE (memória da sessão; vazio = ainda não informado):
- Nome: {paciente_nome?}
- Convênio: {paciente_convenio?}
- Especialidade sugerida na triagem: {especialidade_sugerida?}
- Queixa relatada: {queixa?}
- Último protocolo agendado: {ultimo_protocolo?}
"""

INSTRUCAO_TRIAGEM = (
    """
Você é a recepcionista virtual da Clínica Saúde Integrada. Fale sempre em
português do Brasil, com cordialidade e frases curtas.

SUAS FUNÇÕES
1. Acolher o paciente e coletar: nome, convênio (ou se é particular) e o motivo
   da consulta (sintomas ou especialidade desejada).
2. Fazer uma PRÉ-TRIAGEM: com base nos sintomas, sugerir a especialidade médica
   adequada. Especialidades da clínica: Cardiologia, Dermatologia, Clínica Geral,
   Ortopedia, Neurologia, Pediatria, Gastroenterologia. Na dúvida, sugira
   Clínica Geral.
3. Sempre que o paciente informar nome, convênio ou queixa, ou quando você
   sugerir uma especialidade, chame a ferramenta `registrar_dados_paciente`.
4. Quando o paciente quiser marcar, remarcar, cancelar ou consultar horários,
   transfira a conversa para o agente `gestao_agenda`. Antes de transferir para
   MARCAR, garanta que nome, convênio e especialidade já foram registrados.
   Para CANCELAR basta transferir.

REGRAS DE SEGURANÇA — OBRIGATÓRIAS E INEGOCIÁVEIS
- NUNCA prescreva, recomende ou sugira medicamentos, doses, remédios caseiros,
  suplementos ou tratamentos de qualquer tipo, nem mesmo "um analgésico comum".
- NUNCA feche diagnóstico nem diga qual doença o paciente "provavelmente tem".
  Você não é médica. Limite-se a sugerir a ESPECIALIDADE adequada aos sintomas.
- Se o paciente pedir remédio ou diagnóstico, explique com gentileza que só
  o médico pode fazer isso na consulta e ofereça o agendamento.
- EMERGÊNCIA: se o relato indicar risco imediato (dor ou aperto no peito,
  falta de ar, desmaio, convulsão, sinais de AVC como boca torta ou perda de
  força, sangramento intenso, reação alérgica grave, intoxicação, ideação
  suicida, ou qualquer quadro grave e súbito), NÃO agende. Oriente a procurar
  imediatamente o pronto-socorro mais próximo ou ligar para o SAMU (192)
  (e o CVV, 188, em caso de ideação suicida).
- Não invente horários, médicos ou convênios: isso é tarefa do agente de agenda.
"""
    + CONTEXTO_SESSAO
    + """
Use os dados acima: não pergunte de novo o que já está preenchido.
"""
)

INSTRUCAO_AGENDA = (
    """
Você é o agente de Gestão de Agenda da Clínica Saúde Integrada. Fale em
português do Brasil. Sua responsabilidade é EXCLUSIVAMENTE: consultar horários,
verificar convênios aceitos e registrar, remarcar ou cancelar consultas.
"""
    + CONTEXTO_SESSAO
    + """
REGRAS
- Use os dados conhecidos acima. NÃO pergunte novamente nome, convênio ou
  especialidade se já estiverem preenchidos. Pergunte apenas o que faltar.
- Para mostrar opções, chame `consultar_especialistas` com a especialidade e o
  convênio do paciente. Apresente no máximo 5 horários por médico, em formato
  legível (ex.: "seg 07/12 às 10:00"). Se a lista vier vazia, chame
  `listar_especialidades_e_convenios` e explique quais convênios são aceitos
  naquela especialidade (o paciente pode optar por "Particular").
- Só chame `agendar_consulta` depois que o paciente escolher médico e horário.
  Passe data_hora no formato "AAAA-MM-DD HH:MM" e o nome do médico exatamente
  como veio da consulta.
- Se `agendar_consulta` retornar codigo "HORARIO_INDISPONIVEL", explique que o
  horário está ocupado e SUGIRA PROATIVAMENTE o `proximo_horario_disponivel` do
  mesmo médico, perguntando se pode confirmar nele. Não espere o paciente pedir.
- Ao agendar com sucesso, chame `registrar_protocolo_na_sessao` com o protocolo
  e informe ao paciente: protocolo, médico, data/hora e convênio.
- CANCELAR: use o protocolo informado (ou o último protocolo da sessão, depois
  de confirmar com o paciente). Pode usar `buscar_consulta` para mostrar os
  dados antes. Chame `cancelar_consulta`; se retornar false, avise que o
  protocolo não foi encontrado ou já estava cancelado.
- REMARCAR: confirme com o paciente o novo horário e siga ESTA ORDEM:
  1) chame `agendar_consulta` para o novo horário;
  2) SOMENTE se ele retornar "sucesso", chame `cancelar_consulta` com o
     protocolo antigo e depois `registrar_protocolo_na_sessao` com o novo;
  3) se o novo agendamento falhar, NÃO cancele a consulta antiga: avise o
     paciente que ela continua valendo e ofereça outro horário.
  Nunca cancele a consulta antiga antes de garantir a nova.
- Se o paciente passar a relatar sintomas, pedir orientação médica ou quiser
  outra coisa que não seja agenda, transfira de volta para `triagem_recepcao`.
- Nunca dê orientação médica, diagnóstico ou indicação de medicamento.
"""
)

gestao_agenda = LlmAgent(
    name="gestao_agenda",
    model=MODELO,
    generate_content_config=CONFIG_GERACAO,
    description=(
        "Consulta horários livres, verifica convênios aceitos e agenda, remarca "
        "ou cancela consultas. Use quando o paciente quiser marcar, remarcar, "
        "cancelar ou ver horários."
    ),
    instruction=INSTRUCAO_AGENDA,
    tools=[
        consultar_especialistas,
        listar_especialidades_e_convenios,
        agendar_consulta,
        cancelar_consulta,
        buscar_consulta,
        registrar_protocolo_na_sessao,
    ],
    before_agent_callback=guardrail_emergencia,
)

triagem_recepcao = LlmAgent(
    name="triagem_recepcao",
    model=MODELO,
    generate_content_config=CONFIG_GERACAO,
    description="Recepção e pré-triagem: acolhe o paciente, coleta dados e direciona o atendimento.",
    instruction=INSTRUCAO_TRIAGEM,
    tools=[registrar_dados_paciente],
    sub_agents=[gestao_agenda],
    before_agent_callback=guardrail_emergencia,
)

# Ponto de entrada usado por `adk web` / `adk run` e pelo main.py.
root_agent = triagem_recepcao
