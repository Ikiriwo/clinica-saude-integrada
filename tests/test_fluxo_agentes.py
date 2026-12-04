"""Teste de integração do fluxo multiagente com um LLM falso (roteirizado).

Usa o Runner real do ADK, as ferramentas reais e a transferência real entre
agentes; só o modelo é substituído por respostas pré-definidas. Assim dá para
verificar, sem chave de API, que:
  - o orquestrador grava nome/convênio na memória da sessão;
  - a conversa é transferida para gestao_agenda;
  - o prompt do agente de agenda já chega com nome e convênio preenchidos;
  - horário ocupado gera erro tratado com sugestão do próximo horário.
"""

from typing import AsyncGenerator

import pytest
from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from clinica_agent import agent as agentes
from clinica_agent import tools


def _chamada(_fn, **args):
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=_fn, args=args))]))


def _texto(t):
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=t)]))


class LlmRoteirizado(BaseLlm):
    """Devolve as respostas da fila em ordem e guarda os prompts recebidos."""

    roteiro: list = []
    prompts: list = []

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        self.prompts.append((llm_request.config.system_instruction or "", llm_request))
        yield self.roteiro.pop(0)


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "DATA_FILE", tmp_path / "agenda.json")
    monkeypatch.setattr(tools, "_agora", lambda: "2026-12-04 08:00")
    tools.reset_agenda()
    llm = LlmRoteirizado(model="fake")
    monkeypatch.setattr(agentes.triagem_recepcao, "model", llm)
    monkeypatch.setattr(agentes.gestao_agenda, "model", llm)
    return llm


async def _enviar(runner, sessao_id, texto):
    msg = types.Content(role="user", parts=[types.Part(text=texto)])
    eventos = [e async for e in runner.run_async(user_id="u", session_id=sessao_id, new_message=msg)]
    return eventos


@pytest.mark.asyncio
async def test_contexto_passa_da_triagem_para_agenda(ambiente):
    llm = ambiente
    llm.roteiro = [
        # turno 1 — triagem registra dados e transfere
        _chamada("registrar_dados_paciente", nome="Maria Silva", convenio="Unimed",
                 especialidade_sugerida="Dermatologia", queixa="manchas na pele"),
        _chamada("transfer_to_agent", agent_name="gestao_agenda"),
        # agenda consulta e tenta um horário ocupado
        _chamada("consultar_especialistas", especialidade="Dermatologia", convenio="Unimed"),
        _texto("Opções com a Dra. Beatriz Ramos..."),
        # turno 2 — paciente pede horário; o primeiro agendamento dá certo
        _chamada("agendar_consulta", paciente="Maria Silva", medico="Dra. Beatriz Ramos",
                 data_hora="2026-12-07 13:00", convenio="Unimed"),
        _texto("Agendado."),
        # turno 3 — tenta o mesmo horário de novo: deve vir erro tratado
        _chamada("agendar_consulta", paciente="Maria Silva", medico="Dra. Beatriz Ramos",
                 data_hora="2026-12-07 13:00", convenio="Unimed"),
        _texto("Ocupado; sugiro 14:00."),
    ]

    servico = InMemorySessionService()
    sessao = await servico.create_session(app_name="t", user_id="u")
    runner = Runner(agent=agentes.root_agent, app_name="t", session_service=servico)

    await _enviar(runner, sessao.id, "Sou Maria Silva, Unimed, tenho manchas na pele e quero marcar")

    # memória da sessão preenchida pela triagem
    estado = (await servico.get_session(app_name="t", user_id="u", session_id=sessao.id)).state
    assert estado["paciente_nome"] == "Maria Silva"
    assert estado["paciente_convenio"] == "Unimed"

    # o prompt do agente de agenda já chegou com os dados (não precisa perguntar)
    prompt_agenda = llm.prompts[2][0]
    assert "Gestão de Agenda" in prompt_agenda
    assert "Nome: Maria Silva" in prompt_agenda
    assert "Convênio: Unimed" in prompt_agenda
    assert "Especialidade sugerida na triagem: Dermatologia" in prompt_agenda

    # turno 2 vai direto para gestao_agenda (agente ativo após a transferência)
    eventos = await _enviar(runner, sessao.id, "Quero dia 07/12 às 13h")
    assert all(e.author in ("gestao_agenda", "user") for e in eventos)

    eventos = await _enviar(runner, sessao.id, "Marca de novo 07/12 às 13h")
    respostas = [p.function_response.response for e in eventos if e.content
                 for p in e.content.parts if p.function_response]
    assert respostas[0]["codigo"] == "HORARIO_INDISPONIVEL"
    assert respostas[0]["proximo_horario_disponivel"] == "2026-12-07 14:00"


@pytest.mark.asyncio
async def test_emergencia_nao_chama_o_modelo(ambiente):
    llm = ambiente
    llm.roteiro = []  # qualquer chamada ao modelo falharia com IndexError
    servico = InMemorySessionService()
    sessao = await servico.create_session(app_name="t", user_id="u")
    runner = Runner(agent=agentes.root_agent, app_name="t", session_service=servico)

    eventos = await _enviar(runner, sessao.id, "Estou com falta de ar e quero marcar consulta")
    texto = " ".join(p.text for e in eventos if e.content for p in e.content.parts if p.text)
    assert "SAMU (192)" in texto
    assert llm.prompts == []
