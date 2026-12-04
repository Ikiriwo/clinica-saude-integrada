"""Ferramentas (tools) que simulam o sistema de agenda da Clínica Saúde Integrada.

Os dados ficam em um arquivo JSON local (``data/agenda.json``), criado
automaticamente a partir de ``SEED`` na primeira execução. As funções são
registradas como ferramentas no ADK: o modelo lê a docstring e a assinatura
de cada uma para decidir quando e como chamá-las.
"""

from __future__ import annotations

import json
import threading
import unicodedata
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Optional

from google.adk.tools import ToolContext

DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "agenda.json"
_LOCK = threading.Lock()

PARTICULAR = "Particular"

# Estado inicial da clínica. Alguns horários já vêm ocupados para que seja
# possível demonstrar o tratamento de "horário indisponível".
SEED: dict = {
    "medicos": [
        {
            "nome": "Dra. Ana Souza",
            "especialidade": "Cardiologia",
            "convenios": ["Unimed", "Bradesco Saúde", PARTICULAR],
            "horarios": [
                "2026-12-07 09:00", "2026-12-07 10:00", "2026-12-07 11:00",
                "2026-12-08 14:00", "2026-12-08 15:00", "2026-12-09 09:00",
            ],
        },
        {
            "nome": "Dr. Carlos Lima",
            "especialidade": "Cardiologia",
            "convenios": ["SulAmérica", PARTICULAR],
            "horarios": ["2026-12-07 16:00", "2026-12-10 08:00", "2026-12-10 09:00"],
        },
        {
            "nome": "Dra. Beatriz Ramos",
            "especialidade": "Dermatologia",
            "convenios": ["Unimed", "Amil", PARTICULAR],
            "horarios": ["2026-12-07 13:00", "2026-12-07 14:00", "2026-12-09 10:00", "2026-12-11 15:00"],
        },
        {
            "nome": "Dr. Eduardo Martins",
            "especialidade": "Clínica Geral",
            "convenios": ["Unimed", "Amil", "Bradesco Saúde", "SulAmérica", PARTICULAR],
            "horarios": [
                "2026-12-07 08:00", "2026-12-07 09:00", "2026-12-08 08:00",
                "2026-12-08 09:00", "2026-12-09 08:00",
            ],
        },
        {
            "nome": "Dra. Fernanda Alves",
            "especialidade": "Ortopedia",
            "convenios": ["Bradesco Saúde", "Amil", PARTICULAR],
            "horarios": ["2026-12-08 10:00", "2026-12-08 11:00", "2026-12-10 14:00"],
        },
        {
            "nome": "Dr. Gustavo Pereira",
            "especialidade": "Neurologia",
            "convenios": ["Unimed", PARTICULAR],
            "horarios": ["2026-12-09 14:00", "2026-12-09 15:00", "2026-12-11 09:00"],
        },
        {
            "nome": "Dra. Helena Costa",
            "especialidade": "Pediatria",
            "convenios": ["Unimed", "Amil", "SulAmérica", PARTICULAR],
            "horarios": ["2026-12-07 10:00", "2026-12-08 10:00", "2026-12-10 10:00"],
        },
        {
            "nome": "Dr. Igor Nunes",
            "especialidade": "Gastroenterologia",
            "convenios": ["SulAmérica", "Bradesco Saúde", PARTICULAR],
            "horarios": ["2026-12-08 13:00", "2026-12-09 13:00"],
        },
    ],
    # Consultas já marcadas por outros pacientes (horários ocupados).
    "consultas": {
        "CSI-SEED01": {
            "protocolo": "CSI-SEED01",
            "paciente": "Paciente Exemplo",
            "medico": "Dra. Ana Souza",
            "especialidade": "Cardiologia",
            "data_hora": "2026-12-07 09:00",
            "convenio": "Unimed",
            "status": "agendada",
        },
        "CSI-SEED02": {
            "protocolo": "CSI-SEED02",
            "paciente": "Paciente Exemplo",
            "medico": "Dr. Eduardo Martins",
            "especialidade": "Clínica Geral",
            "data_hora": "2026-12-07 08:00",
            "convenio": "Particular",
            "status": "agendada",
        },
    },
}


# --------------------------------------------------------------------------
# Persistência e utilitários
# --------------------------------------------------------------------------

def _norm(texto: str) -> str:
    """Normaliza texto para comparação (sem acento, minúsculo, sem espaços extras)."""
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().replace(".", " ").split())


def _load() -> dict:
    if not DATA_FILE.exists():
        _save(deepcopy(SEED))
    with DATA_FILE.open(encoding="utf-8") as f:
        return json.load(f)


def _save(db: dict) -> None:
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = DATA_FILE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)
    tmp.replace(DATA_FILE)


def reset_agenda() -> None:
    """Restaura a agenda ao estado inicial (usado por testes e pelo CLI)."""
    with _LOCK:
        _save(deepcopy(SEED))


def _ocupados(db: dict, medico: str) -> set[str]:
    return {
        c["data_hora"]
        for c in db["consultas"].values()
        if c["status"] == "agendada" and c["medico"] == medico
    }


def _agora() -> str:
    """Data/hora atual no mesmo formato da agenda (isolada para os testes fixarem o relógio)."""
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def _livres(db: dict, medico: dict) -> list[str]:
    """Horários do médico que não estão ocupados e ainda não passaram."""
    ocupados = _ocupados(db, medico["nome"])
    agora = _agora()
    return sorted(h for h in medico["horarios"] if h not in ocupados and h > agora)


def _achar_medico(db: dict, nome: str) -> Optional[dict]:
    alvo = _norm(nome)
    for m in db["medicos"]:
        n = _norm(m["nome"])
        # aceita "Dra. Ana Souza", "Ana Souza" ou "ana souza"
        if n == alvo or n.split(" ", 1)[-1] == alvo or alvo in n:
            return m
    return None


def _achar_convenio(medico: dict, convenio: str) -> Optional[str]:
    alvo = _norm(convenio) or _norm(PARTICULAR)
    for c in medico["convenios"]:
        if _norm(c) == alvo:
            return c
    return None


def _parse_data_hora(valor: str) -> Optional[str]:
    """Aceita 'AAAA-MM-DD HH:MM', 'AAAA-MM-DDTHH:MM' ou 'DD/MM/AAAA HH:MM'."""
    valor = (valor or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(valor, fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return None


# --------------------------------------------------------------------------
# Ferramentas expostas aos agentes
# --------------------------------------------------------------------------

def consultar_especialistas(especialidade: str, convenio: str) -> list:
    """Lista os médicos de uma especialidade que atendem o convênio informado, com os horários livres.

    Args:
        especialidade: Especialidade médica desejada (ex.: "Cardiologia", "Dermatologia").
        convenio: Nome do convênio do paciente (ex.: "Unimed") ou "Particular".

    Returns:
        Lista de dicionários com "medico", "especialidade", "convenio" e
        "horarios_livres" (formato "AAAA-MM-DD HH:MM"). Lista vazia se nenhum
        médico daquela especialidade atende o convênio.
    """
    with _LOCK:
        db = _load()
    resultado = []
    for m in db["medicos"]:
        if _norm(m["especialidade"]) != _norm(especialidade):
            continue
        conv = _achar_convenio(m, convenio)
        if conv is None:
            continue
        resultado.append(
            {
                "medico": m["nome"],
                "especialidade": m["especialidade"],
                "convenio": conv,
                "horarios_livres": _livres(db, m),
            }
        )
    return resultado


def listar_especialidades_e_convenios() -> dict:
    """Retorna as especialidades atendidas pela clínica e os convênios aceitos em cada uma.

    Use quando o paciente perguntar quais especialidades ou convênios a clínica
    atende, ou quando consultar_especialistas retornar lista vazia.

    Returns:
        Dicionário {especialidade: [convênios aceitos]}.
    """
    with _LOCK:
        db = _load()
    mapa: dict[str, set[str]] = {}
    for m in db["medicos"]:
        mapa.setdefault(m["especialidade"], set()).update(m["convenios"])
    return {esp: sorted(convs) for esp, convs in sorted(mapa.items())}


def agendar_consulta(paciente: str, medico: str, data_hora: str, convenio: str) -> dict:
    """Agenda uma consulta, validando se o horário ainda está livre.

    Args:
        paciente: Nome completo do paciente.
        medico: Nome do médico exatamente como retornado por consultar_especialistas.
        data_hora: Data e hora no formato "AAAA-MM-DD HH:MM".
        convenio: Convênio do paciente ou "Particular".

    Returns:
        Em caso de sucesso: {"status": "sucesso", "protocolo": ..., ...}.
        Em caso de erro: {"status": "erro", "codigo": ..., "mensagem": ...} e,
        quando o horário estiver ocupado, "proximo_horario_disponivel" com o
        próximo horário livre do mesmo médico (ou null se não houver).
    """
    if not (paciente or "").strip():
        return {"status": "erro", "codigo": "PACIENTE_INVALIDO", "mensagem": "Nome do paciente não informado."}

    dh = _parse_data_hora(data_hora)
    if dh is None:
        return {
            "status": "erro",
            "codigo": "DATA_INVALIDA",
            "mensagem": f"Data/hora '{data_hora}' inválida. Use o formato AAAA-MM-DD HH:MM.",
        }

    with _LOCK:
        db = _load()
        med = _achar_medico(db, medico)
        if med is None:
            return {"status": "erro", "codigo": "MEDICO_NAO_ENCONTRADO", "mensagem": f"Médico '{medico}' não encontrado."}

        conv = _achar_convenio(med, convenio)
        if conv is None:
            return {
                "status": "erro",
                "codigo": "CONVENIO_NAO_ACEITO",
                "mensagem": f"{med['nome']} não atende pelo convênio '{convenio}'.",
                "convenios_aceitos": med["convenios"],
            }

        livres = _livres(db, med)
        if dh not in livres:
            proximo = next((h for h in livres if h > dh), livres[0] if livres else None)
            if dh <= _agora():
                motivo = "já passou"
            elif dh in med["horarios"]:
                motivo = "já está ocupado"
            else:
                motivo = "não faz parte da agenda do médico"
            return {
                "status": "erro",
                "codigo": "HORARIO_INDISPONIVEL",
                "mensagem": f"O horário {dh} com {med['nome']} {motivo}.",
                "medico": med["nome"],
                "proximo_horario_disponivel": proximo,
                "outros_horarios_livres": livres[:5],
            }

        protocolo = "CSI-" + uuid.uuid4().hex[:6].upper()
        consulta = {
            "protocolo": protocolo,
            "paciente": paciente.strip(),
            "medico": med["nome"],
            "especialidade": med["especialidade"],
            "data_hora": dh,
            "convenio": conv,
            "status": "agendada",
        }
        db["consultas"][protocolo] = consulta
        _save(db)

    return {**consulta, "status": "sucesso", "situacao_consulta": consulta["status"]}


def cancelar_consulta(protocolo: str) -> bool:
    """Cancela a consulta do protocolo informado e libera o horário na agenda.

    Args:
        protocolo: Código de protocolo da consulta (ex.: "CSI-1A2B3C").

    Returns:
        True se a consulta foi encontrada e cancelada; False se o protocolo não
        existe ou a consulta já estava cancelada.
    """
    chave = (protocolo or "").strip().upper()
    with _LOCK:
        db = _load()
        consulta = db["consultas"].get(chave)
        if consulta is None or consulta["status"] != "agendada":
            return False
        consulta["status"] = "cancelada"
        _save(db)
    return True


def buscar_consulta(protocolo: str) -> dict:
    """Retorna os dados de uma consulta pelo protocolo (útil antes de cancelar ou remarcar).

    Args:
        protocolo: Código de protocolo da consulta.

    Returns:
        Dados da consulta, ou {"status": "erro", ...} se o protocolo não existir.
    """
    with _LOCK:
        db = _load()
    consulta = db["consultas"].get((protocolo or "").strip().upper())
    if consulta is None:
        return {"status": "erro", "codigo": "PROTOCOLO_NAO_ENCONTRADO", "mensagem": f"Protocolo '{protocolo}' não encontrado."}
    return consulta


# --------------------------------------------------------------------------
# Memória de sessão
# --------------------------------------------------------------------------

def registrar_dados_paciente(
    tool_context: ToolContext,
    nome: Optional[str] = None,
    convenio: Optional[str] = None,
    especialidade_sugerida: Optional[str] = None,
    queixa: Optional[str] = None,
) -> dict:
    """Guarda na memória da sessão os dados já informados pelo paciente.

    Chame sempre que o paciente informar nome, convênio ou queixa, e quando
    você sugerir uma especialidade. Assim o agente de agendamento não precisa
    perguntar de novo. Informe apenas os campos novos; os demais são mantidos.

    Args:
        nome: Nome do paciente.
        convenio: Convênio do paciente, ou "Particular".
        especialidade_sugerida: Especialidade indicada na triagem (ex.: "Dermatologia").
        queixa: Resumo curto dos sintomas ou motivo da consulta.

    Returns:
        Os dados do paciente atualmente guardados na sessão.
    """
    campos = {
        "paciente_nome": nome,
        "paciente_convenio": convenio,
        "especialidade_sugerida": especialidade_sugerida,
        "queixa": queixa,
    }
    for chave, valor in campos.items():
        if valor and valor.strip():
            tool_context.state[chave] = valor.strip()
    return {k: tool_context.state.get(k) for k in campos}


def registrar_protocolo_na_sessao(tool_context: ToolContext, protocolo: str) -> dict:
    """Guarda na sessão o protocolo da última consulta agendada, para facilitar cancelamento/remarcação.

    Args:
        protocolo: Protocolo retornado por agendar_consulta.

    Returns:
        {"ultimo_protocolo": protocolo}
    """
    tool_context.state["ultimo_protocolo"] = protocolo.strip().upper()
    return {"ultimo_protocolo": tool_context.state["ultimo_protocolo"]}
