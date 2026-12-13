# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic-monty==1.7.0", "pydantic-ai-slim[openai]==2.81.0", "dspy==3.5.0", "logfire>=6.2"]
# ///
"""La même boulangerie, version agent PydanticAI : Monty est un outil de l'agent.

    uv run olala_pydanticai.py                       # quelques questions de la banque, jugées
    uv run olala_pydanticai.py "Ta question ?"

Olala appelle l'outil `python(code)` autant de fois qu'il veut ; chaque appel s'exécute
dans la même session Monty (un REPL). La réponse finale est un objet Pydantic validé.
"""
import asyncio, os, sys, time
from dataclasses import dataclass

os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")   # pas d'appel réseau de mise à jour
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import pydantic_monty as monty
from pydantic import BaseModel, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

import telemetry
from olala_dspy import LIMITS, STYLES, TOOLS_PYDANTIC, banque, executer, juger


class Reponse(BaseModel):
    valeur: float | str = Field(description="la réponse : un nombre ou un texte court (jour, produit)")
    explication: str = Field(description="une phrase")


@dataclass
class Deps:
    session: "monty.MontySession"


model = OpenAIChatModel("olala", provider=OpenAIProvider(
    base_url=os.environ.get("LOCAL_LLM_BASE_URL", "http://127.0.0.1:9932/v1"), api_key="none"))

agent = Agent(
    model, deps_type=Deps, output_type=Reponse, retries=3,
    instructions=(
        "Tu réponds à des questions sur les ventes d'une boulangerie. Tu ne connais pas les données : "
        "calcule-les avec l'outil `python`.\n" + STYLES["pydantic"][1]
        + "\nLa dernière ligne du code est une expression : sa valeur t'est renvoyée."),
)


@agent.tool
def python(ctx: RunContext[Deps], code: str) -> str:
    """Exécute du Python dans une sandbox Monty (REPL : les variables restent). Renvoie la valeur ou l'erreur."""
    val, err = executer(ctx.deps.session, code, TOOLS_PYDANTIC)
    return f"Erreur : {err}" if err else repr(val)


async def repondre(pool, question):
    with pool.checkout(limits=LIMITS) as session:
        return (await agent.run(question, deps=Deps(session))).output


async def main():
    telemetry.setup("olala-pydanticai")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    train, val, test = banque()
    exemples = [e for e in train + val + test if e.qid in (19, 24, 37, 41, 13)] if not args else []
    with monty.Monty(pre_warm=2) as pool:
        for q in args:
            print(await repondre(pool, q))
        ok = 0
        for ex in exemples:
            t0 = time.perf_counter()
            try:
                r = await repondre(pool, ex.question)
                s, fb = juger(ex.attendu, r.valeur, "")
            except Exception as e:
                r, (s, fb) = None, (0.0, f"{type(e).__name__}: {e}")
            ok += s
            print(f"{'✅' if s else '❌'} {time.perf_counter()-t0:4.0f}s  {ex.question[:60]}\n    → {r!r:.150} {'' if s else fb}")
        if exemples:
            print(f"\n{int(ok)}/{len(exemples)} justes")


if __name__ == "__main__":
    asyncio.run(main())
