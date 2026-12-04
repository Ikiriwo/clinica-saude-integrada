"""CLI interativo da Clínica Saúde Integrada (loop while).

Uso:
    python main.py            # conversa normal
    python main.py --debug    # mostra chamadas de ferramentas e transferências
    python main.py --reset    # restaura a agenda ao estado inicial antes de começar

Cada conversa é gravada em logs/conversa_AAAAMMDD_HHMMSS.log
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / "clinica_agent" / ".env")
load_dotenv(BASE / ".env")

from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions import InMemorySessionService  # noqa: E402
from google.genai import types  # noqa: E402

from clinica_agent.agent import root_agent  # noqa: E402
from clinica_agent.tools import reset_agenda  # noqa: E402

# Esconde avisos internos do ADK (ex.: sugestão de cache de contexto) no terminal.
logging.getLogger("google_adk").setLevel(logging.ERROR)

APP_NAME = "clinica_saude_integrada"
USER_ID = "paciente_cli"
SAIR = {"sair", "exit", "quit", "tchau"}


class Transcript:
    """Escreve no terminal e no arquivo de log ao mesmo tempo."""

    def __init__(self, debug: bool):
        self.debug = debug
        pasta = BASE / "logs"
        pasta.mkdir(exist_ok=True)
        self.caminho = pasta / f"conversa_{datetime.now():%Y%m%d_%H%M%S}.log"
        self.arquivo = self.caminho.open("w", encoding="utf-8")

    def linha(self, texto: str, *, so_debug: bool = False) -> None:
        self.arquivo.write(texto + "\n")
        self.arquivo.flush()
        if not so_debug or self.debug:
            print(texto)

    def fechar(self) -> None:
        self.arquivo.close()


def _resumo(valor, limite: int = 300) -> str:
    texto = json.dumps(valor, ensure_ascii=False, default=str)
    return texto if len(texto) <= limite else texto[:limite] + "…"


def _mostrar_evento(evento, log: Transcript) -> None:
    if evento.actions and evento.actions.transfer_to_agent:
        log.linha(f"   ↪ [transferência → {evento.actions.transfer_to_agent}]", so_debug=True)
    if not evento.content or not evento.content.parts:
        return
    for parte in evento.content.parts:
        if parte.function_call:
            fc = parte.function_call
            log.linha(f"   ⚙ [{evento.author}] {fc.name}({_resumo(fc.args)})", so_debug=True)
        elif parte.function_response:
            fr = parte.function_response
            log.linha(f"   ⇠ {fr.name} → {_resumo(fr.response)}", so_debug=True)
        elif parte.text and not getattr(parte, "thought", False):
            log.linha(f"\n[{evento.author}] {parte.text.strip()}")


def _mensagem_de_erro(erro: Exception) -> str:
    texto = str(erro)
    if "429" in texto or "RESOURCE_EXHAUSTED" in texto:
        return ("O limite de uso da API do modelo foi atingido (cota gratuita). "
                "Aguarde alguns minutos, ou até o dia seguinte, e tente de novo.")
    if "API key" in texto or "API_KEY" in texto or "401" in texto or "403" in texto:
        return "A chave da API parece inválida. Confira a GOOGLE_API_KEY em clinica_agent/.env."
    if "404" in texto:
        return "O modelo configurado não está disponível. Ajuste CLINICA_MODEL em clinica_agent/.env."
    return "Não consegui falar com o modelo agora. Tente enviar a mensagem de novo."


async def conversar(debug: bool) -> None:
    sessoes = InMemorySessionService()
    sessao = await sessoes.create_session(app_name=APP_NAME, user_id=USER_ID)
    runner = Runner(agent=root_agent, app_name=APP_NAME, session_service=sessoes)
    log = Transcript(debug)

    log.linha("=" * 64)
    log.linha(" Clínica Saúde Integrada — Recepção Virtual   (digite 'sair')")
    log.linha("=" * 64)

    try:
        while True:
            try:
                entrada = input("\nVocê: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not entrada:
                continue
            log.arquivo.write(f"\nVocê: {entrada}\n")
            if entrada.lower() in SAIR:
                break

            mensagem = types.Content(role="user", parts=[types.Part(text=entrada)])
            try:
                async for evento in runner.run_async(
                    user_id=USER_ID, session_id=sessao.id, new_message=mensagem
                ):
                    _mostrar_evento(evento, log)
            except Exception as erro:  # falha da API do modelo (cota, rede, chave...)
                log.linha(f"\n[sistema] {_mensagem_de_erro(erro)}")
                log.linha(f"   ✖ {type(erro).__name__}: {_resumo(str(erro), 400)}", so_debug=True)

        final = await sessoes.get_session(app_name=APP_NAME, user_id=USER_ID, session_id=sessao.id)
        log.linha(f"\nMemória da sessão ao encerrar: {_resumo(final.state, 600)}", so_debug=True)
    finally:
        log.linha("\nAtendimento encerrado. Até logo!")
        print(f"(log salvo em {log.caminho})")
        log.fechar()


def main() -> None:
    parser = argparse.ArgumentParser(description="Recepção virtual da Clínica Saúde Integrada")
    parser.add_argument("--debug", action="store_true", help="mostra tool calls e transferências")
    parser.add_argument("--reset", action="store_true", help="restaura a agenda inicial")
    args = parser.parse_args()
    if not args.debug:
        # Fora do modo debug, erros da API aparecem só como mensagem amigável,
        # sem o traceback interno do ADK.
        logging.getLogger("google_adk").setLevel(logging.CRITICAL)
    if args.reset:
        reset_agenda()
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(conversar(args.debug))


if __name__ == "__main__":
    main()
