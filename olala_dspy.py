# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic-monty==1.7.0", "dspy==3.5.0", "pydantic>=2", "logfire>=6.2"]
# ///
"""DSPy optimise le prompt d'Olala ; Monty exécute le code et sert de juge.

    uv run olala_dspy.py optimise                    # BootstrapFewShot (rapide)
    uv run olala_dspy.py optimise --opt gepa         # GEPA : réécrit l'instruction à partir des erreurs
    uv run olala_dspy.py bench --tag q6              # banc d'essai sur les questions de test
    uv run olala_dspy.py bench --prog aucun --tag b  # idem, avec le prompt de départ (sans DSPy)
    uv run olala_dspy.py compare q6 q8               # test apparié Q6 vs Q8
    uv run olala_dspy.py smoke --style pydantic      # vérif rapide ; charge programme_{style}.json si présent
    uv run olala_dspy.py smoke --prog aucun          # prompt de départ sans DSPy exporté

Les réponses attendues sont calculées sur les données, pas écrites à la main.
Olala ne voit jamais les données : il écrit un script, Monty l'exécute, la valeur
renvoyée est comparée à la vérité terrain.
"""
import ast, json, math, os, random, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from typing import Literal

import dspy
import pydantic_monty as monty
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

import telemetry
from olala_monty import PRIX, VENTES, tidy

# Les outils exposent les noms naturels ('pain au chocolat') : c'est ce qu'Olala écrit
# spontanément ; avec 'pain_au_chocolat', il devinait mal la clé et .get() renvoyait 0.
NOM = {p: p.replace("_", " ") for p in PRIX}
TOOLS = {
    "jours": lambda: sorted(VENTES),
    "produits": lambda: list(NOM.values()),
    "ventes": lambda jour: {NOM[p]: n for p, n in VENTES.get(jour, {}).items()},
    "prix": lambda produit: PRIX[produit.replace(" ", "_")],
}

# Variante Pydantic : une ligne de vente typée ; le prompt est généré depuis la classe,
# donc les produits valides (Literal) sont écrits noir sur blanc pour Olala.
Produit = Literal["croissant", "baguette", "pain au chocolat"]

class Vente(BaseModel):
    jour: str = Field(description="'YYYY-MM-DD'")
    produit: Produit
    unites: int
    prix_unitaire: float = Field(description="euros")

LIGNES = [Vente(jour=j, produit=NOM[p], unites=n, prix_unitaire=PRIX[p])
          for j in sorted(VENTES) for p, n in VENTES[j].items()]
TOOLS_PYDANTIC = {
    "jours": lambda: sorted(VENTES),
    "ventes": lambda jour=None: [monty.ClassInstance(v, eager_attrs="all")
                                 for v in LIGNES if jour is None or v.jour == jour],
}

def stub(model):
    """Affiche une classe Pydantic comme du Python, pour le prompt."""
    lignes = [f"class {model.__name__}:"]
    for nom, f in model.model_fields.items():
        t = getattr(f.annotation, "__name__", None) if isinstance(f.annotation, type) else None
        t = t or repr(f.annotation).replace("typing.", "")
        lignes.append(f"    {nom}: {t}" + (f"  # {f.description}" if f.description else ""))
    return "\n".join(lignes)

STYLES = {
    "dict": (TOOLS, "Fonctions disponibles : jours() -> list[str] ; produits() -> list[str] ; "
                    "ventes(jour) -> dict {produit: unités} ; prix(produit) -> float."),
    "pydantic": (TOOLS_PYDANTIC, "Déjà définies dans l'interpréteur, à appeler directement "
                 "(ne les redéfinis pas, n'importe rien) : jours() -> list[str] ; "
                 "ventes(jour: str | None = None) -> list[Vente]  (toutes les lignes si jour est None).\n"
                 "Champs d'une Vente :\n" + stub(Vente).split("\n", 1)[1]),
}
REPONSE = TypeAdapter(int | float | str)   # la réponse doit être UNE valeur simple

HERE = Path(__file__).parent
LIMITS = monty.ResourceLimits(max_feed_duration_secs=1, max_memory=64 * 2**20)
STYLE = "pydantic"
POOL = None  # pool Monty partagé entre threads (ouvert dans main)

# ── 1. Banque de questions, vérité terrain calculée ─────────────────────────────
def banque():
    J, P = sorted(VENTES), list(PRIX)
    nom = {"croissant": "croissants", "baguette": "baguettes", "pain_au_chocolat": "pains au chocolat"}
    u = lambda p: [VENTES[j][p] for j in J]                      # unités par jour
    ca_j = {j: sum(VENTES[j][p] * PRIX[p] for p in P) for j in J}
    ca_p = {p: sum(u(p)) * PRIX[p] for p in P}
    ca = sum(ca_j.values())
    seuil = {"croissant": 130, "baguette": 300, "pain_au_chocolat": 100}
    q = []
    fem = {"baguette"}
    for p in P:
        n, e, il = nom[p], ("es" if p in fem else "s"), ("elles" if p in fem else "ils")
        q += [(f"Combien de {n} ont été vendu{e} au total sur la période ?", sum(u(p))),
              (f"Quel est le chiffre d'affaires total des {n} sur la période, en euros (2 décimales) ?", round(ca_p[p], 2)),
              (f"Quel jour a-t-on vendu le plus de {n} ?", J[u(p).index(max(u(p)))]),
              (f"Quel jour a-t-on vendu le moins de {n} ?", J[u(p).index(min(u(p)))]),
              (f"Quelle part du chiffre d'affaires total de la période les {n} représentent-{il}, en % (1 décimale) ?", round(100 * ca_p[p] / ca, 1)),
              (f"De combien de % les ventes de {n} (en unités) ont-elles évolué entre le premier et le dernier jour (1 décimale) ?", round(100 * (u(p)[-1] / u(p)[0] - 1), 1)),
              (f"Quelle est la moyenne journalière des ventes de {n}, en unités (1 décimale) ?", round(sum(u(p)) / len(J), 1)),
              (f"De combien de % le meilleur jour des {n} dépasse-t-il leur moyenne journalière (en unités, 1 décimale) ?", round(100 * (max(u(p)) / (sum(u(p)) / len(J)) - 1), 1)),
              (f"Combien de jours a-t-on vendu plus de {seuil[p]} {n} ?", sum(x > seuil[p] for x in u(p)))]
    for j in J:
        q += [(f"Quel est le chiffre d'affaires total (tous produits) du {j}, en euros (2 décimales) ?", round(ca_j[j], 2)),
              (f"Combien d'articles (tous produits) ont été vendus le {j} ?", sum(VENTES[j].values()))]
    q += [("Quel jour le chiffre d'affaires total a-t-il été le plus élevé ?", max(ca_j, key=ca_j.get)),
          ("Quel jour le chiffre d'affaires total a-t-il été le plus faible ?", min(ca_j, key=ca_j.get)),
          ("Quel produit a rapporté le plus de chiffre d'affaires sur la période ?", max(ca_p, key=ca_p.get)),
          ("Quel produit a rapporté le moins de chiffre d'affaires sur la période ?", min(ca_p, key=ca_p.get)),
          ("Quel est le prix moyen d'un article vendu sur la période (CA total / unités totales), en euros (3 décimales) ?",
           round(ca / sum(sum(VENTES[j].values()) for j in J), 3))]
    ex = [dspy.Example(qid=i, question=t, attendu=a).with_inputs("question") for i, (t, a) in enumerate(q)]
    random.Random(0).shuffle(ex)
    return ex[:10], ex[10:20], ex[20:]          # train, val, test

# ── 2. Le programme DSPy : Olala écrit, Monty exécute, on corrige jusqu'à 3 fois ──
class EcrireScript(dspy.Signature):
    """Écris un script Python qui répond à la question sur les ventes d'une boulangerie.
    La dernière ligne du script est une expression : sa valeur est la réponse."""
    question: str = dspy.InputField()
    essais_precedents: str = dspy.InputField(desc="scripts déjà essayés et erreurs obtenues")
    code: str = dspy.OutputField(desc="le script Python seul")

def redefinitions(code, noms):
    """{nom fourni par l'hôte: comment le script le masque} — def/class, import ou affectation."""
    try:
        arbre = ast.parse(code)
    except SyntaxError:
        return {}                                # Monty renverra l'erreur de syntaxe
    pris = {}
    def cibles(t):                               # x = …, x, y = …, for x in …
        if isinstance(t, ast.Name):
            yield t.id
        elif isinstance(t, (ast.Tuple, ast.List)):
            for e in t.elts:
                yield from cibles(e)
    for n in ast.walk(arbre):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            pris.setdefault(n.name, "définition")
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            for a in n.names:
                pris.setdefault((a.asname or a.name).split(".")[0], "import")
            pris.setdefault((getattr(n, "module", None) or "").split(".")[0], "import")
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.For)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                for nom in cibles(t):
                    pris.setdefault(nom, "affectation")
    return {k: v for k, v in sorted(pris.items()) if k in noms}

CONSEIL = {
    "définition": "ne redéfinis pas {n} : il existe déjà, appelle-le directement",
    "import": "n'importe pas {n} : il est déjà disponible, sans import",
    "affectation": "n'utilise pas {n} comme nom de variable, cela écrase la fonction fournie "
                   "(écris par exemple lignes = {n}() au lieu de {n} = {n}())",
}

def executer(session, code, tools=TOOLS, valider=False):
    masques = redefinitions(code, set(tools) | {"Vente"})
    if masques:                                  # garde AVANT exécution : la session REPL reste propre
        return None, " ; ".join(CONSEIL[g].format(n=n) for n, g in masques.items())
    out = monty.CollectString()
    try:
        val = session.feed_run(code, external_lookup=tools, print_callback=out)
    except monty.MontyError as e:
        return None, f"{type(e).__name__}: {e}"
    if val is None and out.output:
        val = out.output.strip()
    if val is None:
        return None, "le script ne renvoie rien : termine par une expression"
    if valider:                                  # Pydantic valide la forme de la réponse
        try:
            val = REPONSE.validate_python(val)
        except ValidationError:
            return None, f"la réponse doit être UNE valeur (nombre ou texte), pas {type(val).__name__} : {val!r:.120}"
    return val, ""

class AnalysteMonty(dspy.Module):
    def __init__(self, style="pydantic"):
        super().__init__()
        self.tools, doc = STYLES[style]
        self.valider = style == "pydantic"
        sig = EcrireScript.with_instructions(EcrireScript.instructions.replace(
            "\n", "\n" + doc + "\n", 1))
        self.ecrire = dspy.Predict(sig)

    def forward(self, question):
        essais, code, err = "", "", ""
        with POOL.checkout(limits=LIMITS) as session:      # une sandbox neuve par question
            for k in range(1, 4):
                try:
                    code = self.ecrire(question=question, essais_precedents=essais or "(aucun)").code
                except Exception as e:                       # réponse illisible (tokens épuisés…)
                    code, err = "", f"réponse illisible ({type(e).__name__})"
                else:
                    code = tidy(re.sub(r"^```(?:python)?\s*|```\s*$", "", code.strip()))
                    val, err = executer(session, code, self.tools, self.valider)
                    if not err:
                        return dspy.Prediction(code=code, valeur=val, erreur="", essais=k)
                essais += f"--- essai {k}\n{code}\n→ {err}\n"
        return dspy.Prediction(code=code, valeur=None, erreur=err, essais=3)

# ── 3. Le juge : compare la valeur renvoyée par Monty à la vérité terrain ───────
def feuilles(v):
    if isinstance(v, dict):
        return [x for w in v.values() for x in feuilles(w)]
    if isinstance(v, (list, tuple)):
        return [x for w in v for x in feuilles(w)]
    return [v]

def juger(attendu, valeur, erreur):
    if valeur is None:
        return 0.0, f"Le script a échoué : {erreur}"
    fs = feuilles(valeur)
    if len(fs) > 6:
        return 0.0, f"Le script renvoie {len(fs)} valeurs : il doit renvoyer seulement la réponse."
    norm = lambda s: re.sub(r"[^a-z0-9]", "", str(s).lower().replace("pains", "pain"))
    for f in fs:
        if isinstance(attendu, str) and norm(attendu) in norm(f):
            return 1.0, "Correct."
        if not isinstance(attendu, str) and not isinstance(f, bool):
            try:
                x = f if isinstance(f, (int, float)) else float(re.search(r"-?\d+(?:[.,]\d+)?", str(f)).group().replace(",", "."))
                if abs(x - attendu) <= max(0.06, abs(attendu) * 1e-3):
                    return 1.0, "Correct."
            except (TypeError, ValueError, AttributeError):
                pass
    return 0.0, f"Faux : attendu {attendu!r}, le script a renvoyé {valeur!r}."

def metrique(gold, pred, trace=None, pred_name=None, pred_trace=None):
    score, feedback = juger(gold.attendu, pred.valeur, pred.erreur)
    if pred_name is not None:                                # appel de GEPA : on renvoie le pourquoi
        return dspy.Prediction(score=score, feedback=feedback)
    if trace is not None:                                    # Bootstrap : démos réussies du 1er coup seulement
        return score == 1.0 and pred.essais == 1
    return score

def evaluer(prog, exemples, threads=4, titre=""):
    def un(ex):
        t0 = time.perf_counter()
        try:
            p = prog(question=ex.question)
        except Exception as e:
            p = dspy.Prediction(code="", valeur=None, erreur=f"{type(e).__name__}: {e}", essais=0)
        s, fb = juger(ex.attendu, p.valeur, p.erreur)
        print(f"  {'✅' if s else '❌'} q{ex.qid:<2} {p.essais} essai(s) {time.perf_counter()-t0:5.0f}s  {ex.question[:70]}", flush=True)
        return {"qid": ex.qid, "score": s, "valeur": repr(p.valeur)[:200], "feedback": fb,
                "essais": p.essais, "code": p.code, "secs": round(time.perf_counter() - t0, 1)}
    with ThreadPoolExecutor(threads) as pool:
        res = list(pool.map(un, exemples))
    acc = sum(r["score"] for r in res) / len(res)
    print(f"{titre} : {acc:.0%} ({int(sum(r['score'] for r in res))}/{len(res)})\n", flush=True)
    return res

# ── 4. Statistiques ─────────────────────────────────────────────────────────────
def wilson(k, n, z=1.96):
    p, d = k / n, 1 + z * z / n
    c, h = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return c - h, c + h

def binom_bilateral(k, n):
    """p-valeur exacte bilatérale du test du signe (H0 : p = 0,5)."""
    if n == 0:
        return 1.0
    pk = lambda i: math.comb(n, i) / 2 ** n
    return min(1.0, sum(pk(i) for i in range(n + 1) if pk(i) <= pk(k) + 1e-12))

def compare(a, b):
    ra, rb = (json.loads((HERE / f"ab/bench-{t}.json").read_text()) for t in (a, b))
    for tag, r in ((a, ra), (b, rb)):
        k, n = int(sum(x["score"] for x in r)), len(r)
        lo, hi = wilson(k, n)
        print(f"{tag:>4} : {k}/{n} = {k/n:.0%}  (IC 95 % {lo:.0%}–{hi:.0%})")
    key = lambda x: (x["qid"], x["rep"])
    sb = {key(x): x["score"] for x in rb}
    paires = [(x["score"], sb[key(x)]) for x in ra if key(x) in sb]
    n10 = sum(1 for x, y in paires if x > y)
    n01 = sum(1 for x, y in paires if y > x)
    print(f"\nTentatives appariées : {len(paires)} · {a} seul juste : {n10} · {b} seul juste : {n01}"
          f" · McNemar exact p = {binom_bilateral(n10, n10 + n01):.3f}")
    # unité statistique plus prudente : la question (les répétitions ne sont pas indépendantes)
    qa, qb = {}, {}
    for x in ra: qa.setdefault(x["qid"], []).append(x["score"])
    for x in rb: qb.setdefault(x["qid"], []).append(x["score"])
    d = [sum(qa[q]) / len(qa[q]) - sum(qb[q]) / len(qb[q]) for q in qa if q in qb]
    plus, moins = sum(x > 0 for x in d), sum(x < 0 for x in d)
    print(f"Par question ({len(d)}) : {a} meilleur sur {plus}, {b} meilleur sur {moins}, égalité {len(d)-plus-moins}"
          f" · test du signe p = {binom_bilateral(plus, plus + moins):.3f}")

# ── 5. Ligne de commande ────────────────────────────────────────────────────────
def lm(cache=True, temperature=0.1):
    # effort et budget de réflexion : réglés côté serveur (--reasoning-effort / --reasoning-budget)
    base = os.environ.get("LOCAL_LLM_BASE_URL", "http://127.0.0.1:9932/v1")
    return dspy.LM("openai/olala", api_base=base, api_key="none", temperature=temperature,
                   max_tokens=4000, cache=cache, num_retries=1, engine="lm15", model_type="chat")

def opt(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default

def main():
    global POOL
    telemetry.setup("olala-dspy")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "optimise"
    if cmd == "compare":
        return compare(sys.argv[2], sys.argv[3])
    global STYLE
    STYLE = opt("--style", "pydantic")
    train, val, test = banque()
    threads = int(opt("--threads", 4))
    with monty.Monty(pre_warm=threads) as POOL:
        if cmd == "optimise":
            dspy.configure(lm=lm())
            base = AnalysteMonty(STYLE)
            evaluer(base, val, threads, "Prompt de départ (validation)")
            t0 = time.perf_counter()
            if opt("--opt", "bootstrap") == "gepa":
                optimiseur = dspy.GEPA(metric=metrique, max_metric_calls=int(opt("--budget", 60)),
                                       reflection_lm=lm(temperature=0.7), num_threads=threads,
                                       track_stats=True, log_dir=str(HERE / "ab/gepa"))
                prog = optimiseur.compile(AnalysteMonty(STYLE), trainset=train, valset=val)
            else:
                optimiseur = dspy.BootstrapFewShot(metric=metrique, max_bootstrapped_demos=3, max_labeled_demos=0)
                prog = optimiseur.compile(AnalysteMonty(STYLE), trainset=train)
            print(f"Optimisation : {time.perf_counter()-t0:.0f}s\n")
            evaluer(prog, val, threads, "Prompt optimisé (validation)")
            prog.save(str(HERE / f"programme_{STYLE}.json"))
            print("Instruction :", prog.ecrire.signature.instructions)
            print(f"Démos : {len(prog.ecrire.demos)} → programme_{STYLE}.json")
        elif cmd == "smoke":                                  # quelques questions, une fois : vérif rapide
            qids = [int(x) for x in opt("--qids", "19,22,24,25,26,13,37,41").split(",")]
            dspy.configure(lm=lm(cache=False))
            prog = AnalysteMonty(STYLE)
            chemin = opt("--prog", f"programme_{STYLE}.json")
            if chemin != "aucun":
                path = HERE / chemin
                if path.exists():
                    prog.load(str(path))
                elif "--prog" in sys.argv:
                    prog.load(str(path))                    # chemin explicite absent → erreur claire
            res = evaluer(prog, [e for e in train + val + test if e.qid in qids], threads, "smoke")
            for r in res:
                if not r["score"]:
                    print(f"── q{r['qid']} {r['feedback']}\n{r['code']}\n")
        elif cmd == "bench":
            tag, reps = opt("--tag", "run"), int(opt("--repeats", 3))
            dspy.configure(lm=lm(cache=False, temperature=float(opt("--temperature", 0.3))))
            prog = AnalysteMonty(STYLE)
            chemin = opt("--prog", f"programme_{STYLE}.json")     # --prog aucun : prompt de départ
            if chemin != "aucun":
                prog.load(str(HERE / chemin))                         # absent : erreur, pas de repli muet
            print(f"{tag} : style {STYLE}, programme {chemin}, {len(prog.ecrire.demos)} démo(s)", flush=True)
            res = []
            for rep in range(1, reps + 1):
                res += [dict(r, rep=rep) for r in evaluer(prog, test, threads, f"{tag} répétition {rep}")]
            (HERE / "ab").mkdir(exist_ok=True)
            (HERE / f"ab/bench-{tag}.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))

if __name__ == "__main__":
    main()
