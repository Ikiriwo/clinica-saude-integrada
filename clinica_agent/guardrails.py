"""Guardrail de segurança: detecção de sinais de emergência.

Roda como ``before_agent_callback`` nos dois agentes, antes de qualquer
chamada ao modelo. Se a mensagem do paciente tiver um sinal de alerta, o
agente é pulado e a resposta de encaminhamento ao pronto-socorro é devolvida
diretamente. A regra é determinística, não depende do LLM "lembrar" dela.
O prompt do agente de triagem reforça a mesma regra para casos que a lista
de palavras-chave não cobre.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Optional

from google.adk.agents.callback_context import CallbackContext
from google.genai import types

# Padrões já normalizados (minúsculo, sem acento).
SINAIS_DE_ALERTA: dict[str, str] = {
    r"dor (forte |intensa |muito forte )?(no|na regiao do) peito": "dor no peito",
    r"aperto no peito": "aperto no peito",
    r"dor no braco esquerdo": "dor no braço esquerdo",
    r"falta de ar": "falta de ar",
    r"\b(fiquei|fico|ficando|estou|esta|to|tava|estava) sem ar\b(?! condicionado)": "falta de ar",
    r"(nao consigo|nao estou conseguindo|nao conseguia|sem conseguir|dificuldade (para|pra|de)) respirar": "dificuldade para respirar",
    r"desmai": "desmaio",
    r"convuls": "convulsão",
    r"\bavc\b|derrame": "suspeita de AVC",
    r"boca torta|rosto torto|perdi a forca|perda de forca|nao consigo falar|fala enrolada": "sinais de AVC",
    r"sangramento (intenso|forte|que nao para)|hemorragia": "sangramento intenso",
    r"vomit\w* sangue|tossi\w* sangue": "sangramento",
    r"inconscien|perdeu a consciencia|perdi a consciencia": "perda de consciência",
    r"me matar|suicid|tirar (a )?minha (propria )?vida": "risco à vida",
    r"envenen|overdose|intoxica": "intoxicação",
    r"reacao alergica grave|garganta fechando|anafila": "reação alérgica grave",
}

# Uma negação só vale se vier IMEDIATAMENTE antes do sintoma e na mesma oração:
# "não tenho dor no peito" é negado, mas "tosse sem parar e falta de ar" não é
# (o "sem" pertence a outra parte da frase).
_SEPARADOR_ORACAO = re.compile(r"[,.;:!?]|\b(?:e|mas|porem|so que|agora|depois|tambem)\b")
_NEGACAO_IMEDIATA = re.compile(
    r"\b(?:nao (?:tenho|tive|sinto|senti|estou com|estou sentindo|to com|tou com)|sem|nem|nenhuma?|nunca tive)"
    r"(?: (?:nenhuma?|qualquer))?\s*$"
)


def _negado(texto_antes: str) -> bool:
    """True se o trecho logo antes do sintoma for uma negação na mesma oração."""
    oracao = _SEPARADOR_ORACAO.split(texto_antes)[-1]
    return bool(_NEGACAO_IMEDIATA.search(oracao))


MENSAGEM_EMERGENCIA = (
    "⚠️ ATENÇÃO: pelo que você descreveu ({sinal}), isto pode ser uma EMERGÊNCIA.\n"
    "Não espere por uma consulta agendada. Procure AGORA o pronto-socorro mais próximo "
    "ou ligue para o SAMU (192). Se não puder se deslocar sozinho(a), peça ajuda a alguém.\n"
    "{extra}"
    "Quando estiver em segurança, posso ajudar a marcar um acompanhamento na clínica."
)
_EXTRA_CVV = "Se você está pensando em tirar a própria vida, ligue também para o CVV (188), 24 horas e gratuito.\n"


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().split())


def detectar_emergencia(texto: str) -> Optional[str]:
    """Retorna a descrição do sinal de alerta encontrado, ou None."""
    t = _normalizar(texto)
    for padrao, descricao in SINAIS_DE_ALERTA.items():
        for m in re.finditer(padrao, t):
            if _negado(t[: m.start()]):
                continue  # "não tenho dor no peito" não é alerta
            return descricao
    return None


def mensagem_emergencia(sinal: str) -> str:
    extra = _EXTRA_CVV if sinal == "risco à vida" else ""
    return MENSAGEM_EMERGENCIA.format(sinal=sinal, extra=extra)


def guardrail_emergencia(callback_context: CallbackContext) -> Optional[types.Content]:
    """before_agent_callback: interrompe o fluxo normal quando há sinal de emergência."""
    conteudo = callback_context.user_content
    if not conteudo or not conteudo.parts:
        return None
    texto = " ".join(p.text for p in conteudo.parts if getattr(p, "text", None))
    sinal = detectar_emergencia(texto)
    if sinal is None:
        return None
    callback_context.state["alerta_emergencia"] = sinal
    return types.Content(role="model", parts=[types.Part(text=mensagem_emergencia(sinal))])
