"""Testes das ferramentas e do guardrail (não precisam de chave de API)."""

import pytest

from clinica_agent import tools
from clinica_agent.guardrails import detectar_emergencia


@pytest.fixture(autouse=True)
def agenda_temporaria(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "DATA_FILE", tmp_path / "agenda.json")
    # Relógio fixo antes da semana da agenda (07 a 11/12/2026), para os testes
    # não dependerem da data em que forem executados.
    monkeypatch.setattr(tools, "_agora", lambda: "2026-12-04 08:00")
    tools.reset_agenda()


# ---------------- consultar_especialistas ----------------

def test_consulta_filtra_por_convenio():
    res = tools.consultar_especialistas("Cardiologia", "Unimed")
    assert [r["medico"] for r in res] == ["Dra. Ana Souza"]


def test_consulta_ignora_acentos_e_caixa():
    res = tools.consultar_especialistas("clinica geral", "sulamerica")
    assert res and res[0]["medico"] == "Dr. Eduardo Martins"


def test_consulta_particular_lista_todos_da_especialidade():
    res = tools.consultar_especialistas("Cardiologia", "Particular")
    assert {r["medico"] for r in res} == {"Dra. Ana Souza", "Dr. Carlos Lima"}


def test_consulta_nao_mostra_horario_ocupado():
    res = tools.consultar_especialistas("Cardiologia", "Unimed")
    assert "2026-12-07 09:00" not in res[0]["horarios_livres"]  # ocupado no seed


def test_consulta_convenio_nao_aceito_retorna_vazio():
    assert tools.consultar_especialistas("Neurologia", "Amil") == []


# ---------------- agendar_consulta ----------------

def test_agendar_sucesso_gera_protocolo_e_ocupa_horario():
    r = tools.agendar_consulta("Maria Silva", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")
    assert r["status"] == "sucesso"
    assert r["protocolo"].startswith("CSI-")
    livres = tools.consultar_especialistas("Cardiologia", "Unimed")[0]["horarios_livres"]
    assert "2026-12-07 10:00" not in livres


def test_agendar_horario_ocupado_sugere_proximo_do_mesmo_medico():
    r = tools.agendar_consulta("João", "Dra. Ana Souza", "2026-12-07 09:00", "Unimed")
    assert r["status"] == "erro"
    assert r["codigo"] == "HORARIO_INDISPONIVEL"
    assert r["medico"] == "Dra. Ana Souza"
    assert r["proximo_horario_disponivel"] == "2026-12-07 10:00"


def test_horario_passado_nao_aparece_nem_pode_ser_agendado(monkeypatch):
    monkeypatch.setattr(tools, "_agora", lambda: "2026-12-07 10:30")
    livres = tools.consultar_especialistas("Cardiologia", "Unimed")[0]["horarios_livres"]
    assert "2026-12-07 10:00" not in livres
    assert livres[0] == "2026-12-07 11:00"
    r = tools.agendar_consulta("Maria", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")
    assert r["codigo"] == "HORARIO_INDISPONIVEL"
    assert "já passou" in r["mensagem"]
    assert r["proximo_horario_disponivel"] == "2026-12-07 11:00"


def test_agendar_duas_vezes_mesmo_horario():
    tools.agendar_consulta("A", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")
    r = tools.agendar_consulta("B", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")
    assert r["codigo"] == "HORARIO_INDISPONIVEL"
    assert r["proximo_horario_disponivel"] == "2026-12-07 11:00"


def test_agendar_aceita_formato_brasileiro_e_nome_sem_titulo():
    r = tools.agendar_consulta("Maria", "Ana Souza", "07/12/2026 11:00", "unimed")
    assert r["status"] == "sucesso"
    assert r["data_hora"] == "2026-12-07 11:00"
    assert r["medico"] == "Dra. Ana Souza"


def test_agendar_convenio_nao_aceito():
    r = tools.agendar_consulta("Maria", "Dr. Carlos Lima", "2026-12-07 16:00", "Unimed")
    assert r["codigo"] == "CONVENIO_NAO_ACEITO"


def test_agendar_data_invalida():
    r = tools.agendar_consulta("Maria", "Dra. Ana Souza", "amanhã cedo", "Unimed")
    assert r["codigo"] == "DATA_INVALIDA"


def test_agendar_medico_inexistente():
    r = tools.agendar_consulta("Maria", "Dr. House", "2026-12-07 10:00", "Particular")
    assert r["codigo"] == "MEDICO_NAO_ENCONTRADO"


# ---------------- cancelar_consulta ----------------

def test_cancelar_libera_horario():
    r = tools.agendar_consulta("Maria", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")
    assert tools.cancelar_consulta(r["protocolo"]) is True
    livres = tools.consultar_especialistas("Cardiologia", "Unimed")[0]["horarios_livres"]
    assert "2026-12-07 10:00" in livres
    # e pode ser agendado de novo
    assert tools.agendar_consulta("Pedro", "Dra. Ana Souza", "2026-12-07 10:00", "Unimed")["status"] == "sucesso"


def test_cancelar_protocolo_inexistente_ou_repetido():
    assert tools.cancelar_consulta("CSI-NAOEXISTE") is False
    assert tools.cancelar_consulta("csi-seed01") is True  # caixa baixa aceita
    assert tools.cancelar_consulta("CSI-SEED01") is False  # já cancelada


# ---------------- guardrail ----------------

@pytest.mark.parametrize(
    "texto",
    [
        "Estou com uma dor no peito muito forte",
        "sinto FALTA DE AR desde ontem",
        "meu pai desmaiou agora",
        "acho que estou tendo um AVC, boca torta",
        "não consigo respirar direito",
        # um "sem" em outra parte da frase não pode anular o alerta
        "tosse sem parar e falta de ar",
        "tosse sem parar, sem febre e falta de ar",
        "fiquei sem ar, dor no peito",
        "estou sem força e com dor no peito",
        "não tenho febre mas tenho dor no peito",
        "sem conseguir respirar direito",
        "meu filho está sem ar",
    ],
)
def test_guardrail_detecta_emergencia(texto):
    assert detectar_emergencia(texto) is not None


@pytest.mark.parametrize(
    "texto",
    [
        "Tenho manchas vermelhas na pele que coçam",
        "não tenho dor no peito, só dor nas costas",
        "quero marcar um cardiologista para check-up",
        "dor no joelho quando corro",
        "sem falta de ar",
        "não sinto falta de ar, só cansaço",
        "não tive nenhuma falta de ar",
        "não tenho febre nem dor no peito",
        "o quarto está sem ar condicionado",
    ],
)
def test_guardrail_nao_dispara_em_casos_comuns(texto):
    assert detectar_emergencia(texto) is None
