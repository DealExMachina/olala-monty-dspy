# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic-monty==1.7.0", "pydantic-ai-slim[openai]==2.81.0", "dspy==3.5.0", "logfire>=6.2"]
# ///
"""La même boulangerie, version agent PydanticAI : Monty est un outil de l'agent.

    uv run olala_pydanticai.py smoke                      # 5 questions jugées (vérif rapide)
    uv run olala_pydanticai.py bench --tag q6-pydanticai  # 22 questions test × 3 répétitions
    uv run olala_pydanticai.py bench --tag mini --qids 2,19,24 --reps 1  # sous-ensemble
    uv run olala_pydanticai.py bench --prog aucun --tag q6-pydanticai-sans-dspy
    uv run olala_pydanticai.py "Ta question ?"

Olala appelle l'outil `python(code)` autant de fois qu'il veut ; chaque appel s'exécute
dans la même session Monty (un REPL). La réponse finale est un objet Pydantic validé.

Le sous-commande `bench` réutilise la banque de test, `juger()`, `executer()` et les limites
Monty de `olala_dspy.py`. Si `programme_pydantic.json` existe (ou `--prog <chemin>`), l'instruction
DSPy et les démos few-shot sont injectées dans le prompt de l'agent — même texte que le bras
`q6-pydantic` de `olala_dspy.py`, adapté à la boucle outil + sortie structurée `Reponse`.
`--prog aucun` garde l'instruction de départ sans démos.
"""
import asyncio, json, os, sys, time
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")   # pas d'appel réseau de mise à jour
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

import pydantic_monty as monty
from pydantic import BaseModel, Field
from pydantic_ai import Agent, ModelSettings, RunContext
from pydantic_ai.exceptions import OutputTokenLimitExceeded
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.providers.openai import OpenAIProvider

import telemetry
from olala_dspy import HERE, LIMITS, STYLES, TOOLS_PYDANTIC, banque, executer, juger

INSTRUCTION_BASE = (
    "Tu réponds à des questions sur les ventes d'une boulangerie. Tu ne connais pas les données : "
    "calcule-les avec l'outil `python`. Chaque appel exécute du code dans un REPL (les variables "
    "restent d'un appel à l'autre). Quand tu as la réponse, renvoie `valeur` (nombre ou texte court) "
    "et une phrase d'`explication`.\n" + STYLES["pydantic"][1]
    + "\nLa dernière ligne du code est une expression : sa valeur t'est renvoyée par l'outil."
)

PROVIDER = OpenAIProvider(
    base_url=os.environ.get("LOCAL_LLM_BASE_URL", "http://127.0.0.1:9932/v1"), api_key="none")

# Comme olala_dspy.lm(max_tokens=4000) : sans max_tokens explicite, pydantic-ai envoie la limite
# par défaut du serveur et Olala (réflexion + tool calls) déclenche souvent OutputTokenLimitExceeded.
MAX_OUTPUT_TOKENS = int(os.environ.get("OLALA_MAX_OUTPUT_TOKENS", "4000"))
MAX_OUTPUT_TOKENS_RETRY = int(os.environ.get("OLALA_MAX_OUTPUT_TOKENS_RETRY", "6000"))
_DEMO_CODE_MAX_LINES = 18


class Reponse(BaseModel):
    valeur: float | str = Field(description="la réponse : un nombre ou un texte court (jour, produit)")
    explication: str = Field(description="une phrase")


@dataclass
class Deps:
    session: monty.MontySession
    appels: int = 0
    dernier_code: str = ""
    codes: list[str] = field(default_factory=list)


def opt(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def reps():
    return int(opt("--reps", opt("--repeats", 3)))


def instructions_depart():
    return INSTRUCTION_BASE


def instructions_depuis_programme(chemin: Path) -> str:
    """Instruction DSPy + démos formatées pour PydanticAI (pas de re-optimisation côté agent)."""
    return instructions_depuis_programme_from_data(json.loads(chemin.read_text(encoding="utf-8")))


def resoudre_instructions(chemin_prog: str) -> tuple[str, str, int]:
    if chemin_prog == "aucun":
        return instructions_depart(), chemin_prog, 0
    path = HERE / chemin_prog
    data = json.loads(path.read_text(encoding="utf-8"))
    n = len(data["ecrire"].get("demos") or [])
    texte = instructions_depuis_programme_from_data(data)
    return texte, chemin_prog, n


def _tronquer_code_demo(code: str, max_lines: int = _DEMO_CODE_MAX_LINES) -> str:
    lignes = code.rstrip().splitlines()
    if len(lignes) <= max_lines:
        return code.rstrip()
    return "\n".join(lignes[:max_lines]) + "\n# ... (script tronqué pour le prompt)"


def instructions_depuis_programme_from_data(data: dict) -> str:
    bloc = data["ecrire"]
    sig = bloc["signature"]["instructions"]
    entete = (
        "Tu réponds à des questions sur les ventes d'une boulangerie. Tu ne connais pas les données : "
        "calcule-les avec l'outil `python` (REPL : les variables persistent). "
        "Quand tu as la réponse, renvoie `valeur` et `explication`.\n\n"
    )
    corps = sig
    demos = bloc.get("demos") or []
    if demos:
        corps += "\n\nExemples (question → script Python exécuté avec l'outil) :\n"
        for i, d in enumerate(demos, 1):
            corps += (
                f"\n--- Exemple {i}\nQuestion: {d['question']}\nScript:\n"
                f"{_tronquer_code_demo(d['code'])}\n"
            )
    return entete + corps


def creer_agent(instructions: str, temperature: float = 0.3, max_tokens: int = MAX_OUTPUT_TOKENS) -> Agent:
    model = OpenAIChatModel(
        "olala",
        provider=PROVIDER,
        settings=OpenAIChatModelSettings(temperature=temperature, max_tokens=max_tokens),
    )
    ag = Agent(model, deps_type=Deps, output_type=Reponse, retries=3, instructions=instructions)

    @ag.tool
    def python(ctx: RunContext[Deps], code: str) -> str:
        """Exécute du Python dans une sandbox Monty (REPL : les variables restent). Renvoie la valeur ou l'erreur."""
        ctx.deps.appels += 1
        ctx.deps.dernier_code = code
        ctx.deps.codes.append(code)
        val, err = executer(ctx.deps.session, code, TOOLS_PYDANTIC, valider=True)
        return f"Erreur : {err}" if err else repr(val)

    return ag


async def repondre(agent: Agent, pool, question: str):
    with pool.checkout(limits=LIMITS) as session:
        deps = Deps(session=session)
        limits = (MAX_OUTPUT_TOKENS, MAX_OUTPUT_TOKENS_RETRY)
        last_err = ""
        for i, tok in enumerate(limits):
            try:
                out = (
                    await agent.run(question, deps=deps, model_settings=ModelSettings(max_tokens=tok))
                ).output
                return out, "", deps
            except OutputTokenLimitExceeded as e:
                last_err = f"OutputTokenLimitExceeded (max_tokens={tok}): {e}"
                if i + 1 < len(limits):
                    continue
                return None, last_err, deps
            except Exception as e:
                return None, f"{type(e).__name__}: {e}", deps
        return None, last_err or "échec inconnu", deps


async def evaluer(agent, pool, exemples, threads=4, titre=""):
    """Même forme de résultats que olala_dspy.evaluer (score via juger sur valeur)."""
    sem = asyncio.Semaphore(threads)

    async def un(ex):
        async with sem:
            t0 = time.perf_counter()
            r, erreur, deps = await repondre(agent, pool, ex.question)
            valeur = r.valeur if r else None
            s, fb = juger(ex.attendu, valeur, erreur)
            essais = min(max(deps.appels, 1), 3)
            code = deps.dernier_code if deps.dernier_code else ""
            print(f"  {'✅' if s else '❌'} q{ex.qid:<2} {essais} essai(s) {time.perf_counter()-t0:5.0f}s  {ex.question[:70]}",
                  flush=True)
            return {"qid": ex.qid, "score": s, "valeur": repr(valeur)[:200], "feedback": fb,
                    "essais": essais, "code": code, "secs": round(time.perf_counter() - t0, 1)}

    res = await asyncio.gather(*[un(ex) for ex in exemples])
    acc = sum(r["score"] for r in res) / len(res)
    print(f"{titre} : {acc:.0%} ({int(sum(r['score'] for r in res))}/{len(res)})\n", flush=True)
    return list(res)


async def cmd_bench():
    tag = opt("--tag", "run")
    chemin_prog = opt("--prog", "programme_pydantic.json")
    temperature = float(opt("--temperature", 0.3))
    threads = int(opt("--threads", 4))
    n_reps = reps()
    out = Path(opt("--out", str(HERE / "ab" / f"bench-{tag}.json")))
    instructions, prog_label, n_demos = resoudre_instructions(chemin_prog)
    agent = creer_agent(instructions, temperature)
    _, _, test = banque()
    if opt("--qids"):
        qids = {int(x) for x in opt("--qids").split(",")}
        test = [e for e in test if e.qid in qids]
    print(
        f"{tag} : PydanticAI, programme {prog_label}, {n_demos} démo(s), "
        f"temp={temperature}, max_tokens={MAX_OUTPUT_TOKENS}, n={len(test)} q",
        flush=True,
    )
    res = []
    with monty.Monty(pre_warm=threads) as pool:
        for rep in range(1, n_reps + 1):
            res += [dict(r, rep=rep) for r in await evaluer(
                agent, pool, test, threads, f"{tag} répétition {rep}")]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"→ {out}", flush=True)


async def cmd_smoke():
    qids = [int(x) for x in opt("--qids", "19,24,37,41,13").split(",")]
    chemin_prog = opt("--prog", "aucun")
    if chemin_prog != "aucun" and not (HERE / chemin_prog).exists():
        chemin_prog = "aucun"
    instructions, _, _ = resoudre_instructions(chemin_prog)
    agent = creer_agent(instructions, float(opt("--temperature", 0.3)))
    train, val, test = banque()
    exemples = [e for e in train + val + test if e.qid in qids]
    with monty.Monty(pre_warm=2) as pool:
        ok = 0
        for ex in exemples:
            t0 = time.perf_counter()
            try:
                r, erreur, _ = await repondre(agent, pool, ex.question)
                s, fb = juger(ex.attendu, r.valeur if r else None, erreur)
            except Exception as e:
                r, (s, fb) = None, (0.0, f"{type(e).__name__}: {e}")
            ok += s
            print(f"{'✅' if s else '❌'} {time.perf_counter()-t0:4.0f}s  {ex.question[:60]}\n    → {r!r:.150} {'' if s else fb}")
        print(f"\n{int(ok)}/{len(exemples)} justes")


async def main():
    telemetry.setup("olala-pydanticai")
    sous = sys.argv[1] if len(sys.argv) > 1 else ""
    if sous == "bench":
        return await cmd_bench()
    if sous == "smoke":
        return await cmd_smoke()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    train, val, test = banque()
    exemples = [e for e in train + val + test if e.qid in (19, 24, 37, 41, 13)] if not args else []
    agent = creer_agent(instructions_depart())
    with monty.Monty(pre_warm=2) as pool:
        for q in args:
            r, err, _ = await repondre(agent, pool, q)
            print(r if not err else err)
        if exemples:
            ok = 0
            for ex in exemples:
                t0 = time.perf_counter()
                try:
                    r, erreur, _ = await repondre(agent, pool, ex.question)
                    s, fb = juger(ex.attendu, r.valeur if r else None, erreur)
                except Exception as e:
                    r, (s, fb) = None, (0.0, f"{type(e).__name__}: {e}")
                ok += s
                print(f"{'✅' if s else '❌'} {time.perf_counter()-t0:4.0f}s  {ex.question[:60]}\n    → {r!r:.150} {'' if s else fb}")
            print(f"\n{int(ok)}/{len(exemples)} justes")


if __name__ == "__main__":
    asyncio.run(main())