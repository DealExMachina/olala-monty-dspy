"""Traces Logfire optionnelles : Monty, DSPy, PydanticAI et appels HTTP vers Olala.

Rien n'est envoyé sans LOGFIRE_TOKEN. LOGFIRE_CONSOLE=1 affiche les spans dans le terminal.
"""
import os


def setup(service: str) -> None:
    try:
        import logfire
    except ImportError:
        return
    console = None if os.environ.get("LOGFIRE_CONSOLE") else False
    logfire.configure(service_name=service, send_to_logfire="if-token-present", console=console)
    logfire.instrument_monty()                       # chaque session et chaque exécution sandbox
    for name in ("instrument_dspy", "instrument_pydantic_ai", "instrument_urllib3", "instrument_httpx"):
        try:
            getattr(logfire, name)()
        except Exception:                            # bibliothèque absente : on l'ignore
            pass
