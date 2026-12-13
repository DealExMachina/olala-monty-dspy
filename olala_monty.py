# /// script
# requires-python = ">=3.11"
# dependencies = ["pydantic-monty==1.7.0", "logfire>=6.2"]
# ///
"""Olala écrit du Python, Monty l'exécute en sandbox. Toy example « code mode ».

    uv run olala_monty.py                       # Olala local (llama-server :9932)
    uv run olala_monty.py --llm olala           # Olala hébergé (OLALA_BASE_URL, OLALA_API_KEY)
    uv run olala_monty.py "Question 1 ?" "Question 2 qui s'appuie sur la 1 ?"

Boucle agent : Olala écrit du code → Monty l'exécute → Olala lit le résultat et
continue (nouveau code ou réponse finale). La session Monty est un REPL : les variables
d'une étape restent disponibles à la suivante. Le LLM ne voit jamais les données brutes,
seulement les signatures des fonctions hôte (pas de fichiers/réseau, 1 s et 64 Mo max).
"""
import json, os, re, sys, time, urllib.request
from pathlib import Path

import pydantic_monty as monty

# ── 1. Les « outils » côté hôte : de simples fonctions Python ──────────────────
VENTES = {  # boulangerie fictive, unités vendues par jour
    "2026-12-01": {"croissant": 120, "baguette": 310, "pain_au_chocolat": 95},
    "2026-12-02": {"croissant": 135, "baguette": 290, "pain_au_chocolat": 110},
    "2026-12-03": {"croissant": 98,  "baguette": 330, "pain_au_chocolat": 87},
    "2026-12-04": {"croissant": 160, "baguette": 305, "pain_au_chocolat": 140},
    "2026-12-05": {"croissant": 210, "baguette": 420, "pain_au_chocolat": 190},
}
PRIX = {"croissant": 1.30, "baguette": 1.20, "pain_au_chocolat": 1.45}

def ventes(jour: str) -> dict:
    """Unités vendues par produit pour un jour 'YYYY-MM-DD'."""
    return VENTES.get(jour, {})

def jours() -> list:
    """Liste des jours disponibles."""
    return sorted(VENTES)

def prix(produit: str) -> float:
    """Prix unitaire TTC en euros."""
    return PRIX[produit]

TOOLS = {"ventes": ventes, "jours": jours, "prix": prix}

SYSTEM = """Tu es un analyste. Tu disposes d'un interpréteur Python restreint (un REPL :
les variables créées restent disponibles d'une étape à l'autre).
Fonctions disponibles (déjà définies, ne pas importer) :
  jours() -> list[str]            # jours disponibles, format 'YYYY-MM-DD'
  ventes(jour: str) -> dict       # {produit: unités vendues}
  prix(produit: str) -> float     # prix unitaire en euros

À chaque tour, fais UNE seule chose :
  - soit un bloc ```python``` pour UNE étape de calcul. Pas d'import.
    La dernière ligne
    est une expression (un dict) : c'est le résultat que tu recevras au tour suivant ;
  - soit, quand tu as tous les chiffres, une phrase qui commence par « RÉPONSE : ».
Avance pas à pas : une étape, lis le résultat, puis décide de la suivante.

Exemple
Question : Combien de pains au chocolat ont été vendus sur toute la période ?
Toi :
```python
par_jour = {j: ventes(j).get("pain_au_chocolat", 0) for j in jours()}
{"nb_jours": len(par_jour), "total": sum(par_jour.values())}
```
Résultat : {'nb_jours': 5, 'total': 622}
Toi : RÉPONSE : 622 pains au chocolat ont été vendus sur les 5 jours."""

# ── 2. Appel Olala (API OpenAI-compatible, stdlib) ─────────────────────────────
def load_env(path=Path(os.environ.get("OLALA_ENV_FILE", ".env")).expanduser()):
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"\''))

def olala(messages, backend, effort="low"):
    if backend == "local":
        base, key = os.environ.get("LOCAL_LLM_BASE_URL", "http://127.0.0.1:9932/v1"), "none"
    else:
        load_env()
        base, key = os.environ["OLALA_BASE_URL"], os.environ["OLALA_API_KEY"]
    body = {"model": os.environ.get("OLALA_MODEL", "olala"), "messages": messages,
            "max_tokens": 2500, "temperature": 0.1,
            # "low" : Olala réfléchit dans un canal séparé (reasoning_content), la réponse reste propre
            "chat_template_kwargs": {"reasoning_effort": effort}}
    req = urllib.request.Request(f"{base.rstrip('/')}/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    with urllib.request.urlopen(req, timeout=300) as r:
        content = json.load(r)["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()

def parse(reply):
    """-> ("answer", texte) | ("code", source). Tolère un bloc ``` non refermé."""
    if "RÉPONSE" in reply and "```" not in reply.split("RÉPONSE")[0]:
        return "answer", reply[reply.index("RÉPONSE"):].split(":", 1)[-1].strip()
    m = re.search(r"```(?:python)?\s*\n(.*?)(?:```|$)", reply, re.S)
    return ("code", m.group(1).strip()) if m else ("answer", reply.strip())

def tidy(code):
    """Indulgence côté hôte : on retire les lignes « RÉPONSE » glissées dans le code,
    et si le script finit par `x = ...`, on ajoute `x` pour en renvoyer la valeur."""
    lines = [l for l in code.splitlines() if not l.lstrip().startswith("RÉPONSE")]
    last = next((l for l in reversed(lines) if l.strip() and not l.lstrip().startswith("#")), "")
    # Monty ne sait pas passer une méthode liée en valeur : key=d.get -> key=lambda k: d[k]
    lines = [re.sub(r"key=([A-Za-z_]\w*)\.get\b", r"key=lambda _k: \1[_k]", l) for l in lines]
    m = re.match(r"^([A-Za-z_]\w*)\s*=[^=]", last)
    if m:
        lines.append(m.group(1))
    return "\n".join(lines)

def run(session, code):
    """Exécute une étape dans la sandbox ; renvoie (ok, résultat texte, ms)."""
    t0 = time.perf_counter()
    out = monty.CollectString()
    try:
        result = session.feed_run(code, external_lookup=TOOLS, print_callback=out)
        if result is None and out.output:        # Olala a fait print() : on prend la sortie
            result = out.output.strip()
        ok = result is not None
        text = repr(result) if ok else "rien : termine le script par une expression"
    except monty.MontyError as e:
        ok, text = False, f"{type(e).__name__}: {e}"
    return ok, text, (time.perf_counter() - t0) * 1000

# ── 3. La boucle agent ─────────────────────────────────────────────────────────
def main():
    import telemetry
    telemetry.setup("olala-monty")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    backend = "olala" if "--llm" in sys.argv and "olala" in sys.argv else "local"
    questions = args or [
        "Quel produit a rapporté le plus de chiffre d'affaires sur la période, "
        "et quelle est sa part du CA total en % (1 décimale) ?",
        "Pour ce produit, quel a été son meilleur jour, et de combien de % ce jour-là "
        "dépasse-t-il sa moyenne journalière (en unités, 1 décimale) ?",
    ]
    limits = monty.ResourceLimits(max_feed_duration_secs=1, max_memory=64 * 2**20)
    messages = [{"role": "system", "content": SYSTEM}]
    t_llm_total = t_sbx_total = 0.0

    # Une seule session Monty pour toute la conversation : c'est un REPL,
    # les variables créées pour la question 1 servent encore à la question 2.
    with monty.Monty(pre_warm=1) as pool, pool.checkout(limits=limits) as session:
        for question in questions:
            print(f"❓ {question}\n")
            messages.append({"role": "user", "content": question})
            for step in range(1, 6):
                t0 = time.perf_counter()
                # "low" d'abord ; si Olala épuise ses tokens à réfléchir, on relance sans raisonnement
                reply = olala(messages, backend) or olala(
                    messages + [{"role": "user", "content": "Réponds directement : uniquement le bloc "
                                 "```python``` ou « RÉPONSE : … », sans aucune explication."}],
                    backend, effort="none")
                t_llm = time.perf_counter() - t0
                t_llm_total += t_llm
                kind, code = parse(reply)

                if kind == "answer":                           # Olala conclut
                    print(f"── Olala ({t_llm:.1f} s) ──\n💬 {code}\n")
                    messages.append({"role": "assistant", "content": reply})
                    break

                code = tidy(code)
                print(f"── Olala ({t_llm:.1f} s) écrit du code ──\n{code}\n")
                ok, text, ms = run(session, code)
                t_sbx_total += ms
                print(f"── Monty ({ms:.1f} ms) ── {'✅' if ok else '❌'} {text}\n")
                messages += [{"role": "assistant", "content": f"```python\n{code}\n```"},
                             {"role": "user", "content": (
                                 f"Résultat : {text}\nSi tu as tout, réponds « RÉPONSE : … »."
                                 if ok else f"Erreur : {text}\nCorrige le code.")}]
            else:
                print("⚠️  pas de réponse finale après 5 étapes\n")

        print(f"⏱  Olala {t_llm_total:.1f} s au total · Monty {t_sbx_total:.1f} ms au total\n")

        # Démo isolation : le même pool refuse ce qu'un LLM ne devrait jamais pouvoir faire.
        print("── Garde-fous ──")
        for evil in ['open("/etc/passwd").read()', "import os; os.listdir('/')",
                     "while True: pass", "[0] * 10**9"]:
            t0 = time.perf_counter()
            try:
                with pool.checkout(limits=limits) as s:
                    s.feed_run(evil)
                verdict = "exécuté ?!"
            except monty.MontyError as e:
                verdict = str(e).splitlines()[-1][:70]
            print(f"  {evil:<32} → {verdict}  ({(time.perf_counter() - t0) * 1000:.0f} ms)")

if __name__ == "__main__":
    main()
