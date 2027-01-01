# olala-monty-dspy

**Olala écrit du Python, Monty l'exécute en sandbox, DSPy optimise le prompt.**
Un exemple local, petit et mesuré, du *code mode* avec un LLM français de 7 B paramètres.

[![Olala sur Hugging Face](https://img.shields.io/badge/%F0%9F%A4%97%20Olala-v1.0--mini--7A1B--GGUF-FFD21E)](https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF)
[![llama.cpp OVHai-LLM](https://img.shields.io/badge/llama.cpp-OVHai--LLM%20fork-2C3E50?logo=github)](https://github.com/OVHai-LLM/llama.cpp)
[![Pydantic v2](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/pydantic/pydantic/main/docs/badge/v2.json)](https://docs.pydantic.dev)
[![Monty](https://img.shields.io/badge/sandbox-pydantic--monty%201.7-E92063)](https://github.com/pydantic/monty)
[![PydanticAI](https://img.shields.io/badge/agent-PydanticAI%202.81-E92063)](https://ai.pydantic.dev)
[![Logfire](https://img.shields.io/badge/observabilit%C3%A9-Logfire%206.2-E92063)](https://pydantic.dev/logfire)
[![DSPy](https://img.shields.io/badge/prompt-DSPy%203.5-1F6FEB)](https://dspy.ai)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Licence MIT](https://img.shields.io/badge/licence-MIT-green)](LICENSE)

## L'idée

Le modèle ne voit jamais les données. Il connaît seulement des signatures de fonctions
(`jours()`, `ventes(jour)`) et des classes Pydantic, et il écrit un script pour répondre.
[Monty](https://github.com/pydantic/monty), l'interpréteur Python en Rust de Pydantic,
exécute ce script dans un sous-processus sans fichiers, sans réseau, avec 1 s et 64 Mo au
maximum. Les fonctions appelées par le script tournent côté hôte. La valeur ou l'erreur
revient au modèle, qui continue ou se corrige.

```
question ──► Olala écrit du code ──► Monty l'exécute ──► valeur / erreur ──► Olala
                                    (≈ 1 ms, sandbox)       │
                                                            └──► juge : valeur vs vérité terrain
```

Le jeu de données est une boulangerie fictive : 5 jours et 3 produits. La banque compte
42 questions dont les réponses attendues sont **calculées sur les données**, pas écrites
à la main.

## Pourquoi c'est utile

Demander à un LLM « quelle part du CA font les baguettes ? » en lui collant les données
dans le prompt pose quatre problèmes. Le *code mode* règle chacun d'eux.

| Problème quand le LLM lit les données | Ce que change le code mode |
|---|---|
| **Confidentialité et volume** : toutes les lignes partent dans le prompt, et le contexte limite la taille du jeu de données. | Le modèle ne voit que des **signatures** (`ventes(jour) -> list[Vente]`) et le résultat final (`51.9`). Les données restent chez l'hôte, qu'il y ait 15 lignes ou 15 millions. |
| **Arithmétique approximative** : un 7B qui additionne 15 produits « de tête » se trompe. | Le calcul est fait par Python, donc il est **exact**. Le modèle choisit seulement *quoi* calculer. |
| **Opacité** : impossible de savoir comment le chiffre a été obtenu. | Le script **est** l'explication : il est relisible, rejouable et tracé dans Logfire. |
| **Sécurité** : exécuter du code généré sur sa machine est dangereux. | Monty refuse fichiers, réseau et `os`, coupe à 1 s et 64 Mo, et démarre en quelques millisecondes, sans conteneur ni VM. |

Ça rend possible de **petits modèles locaux** (Olala 7B en Q6 sur un portable) pour de
l'analyse de données d'entreprise sans rien envoyer à l'extérieur. Comme chaque réponse
est une valeur vérifiable, on peut aussi **mesurer** la fiabilité au lieu de l'estimer à
l'œil : c'est ce qui a permis de trancher entre Q6 et Q8 (voir plus bas).

Le même schéma s'applique à d'autres cas :
- requêtes sur une base comptable ou un CRM exposé en fonctions Python ;
- calculs de conformité ou de risque, où l'on veut la formule et pas seulement le chiffre ;
- agents qui enchaînent des appels d'API internes dans une boucle, en un seul script plutôt qu'en vingt appels d'outil.

## Les scripts

| Fichier | Ce qu'il montre |
|---|---|
| [`olala_monty.py`](olala_monty.py) | La boucle agent minimale : une session Monty en mode REPL sur plusieurs questions enchaînées, avec démonstration des garde-fous (fichiers, `os`, boucle infinie, mémoire) |
| [`olala_dspy.py`](olala_dspy.py) | DSPy optimise le prompt (`BootstrapFewShot` ou `GEPA`), Monty exécute et sert de juge ; banc d'essai et test statistique apparié |
| [`olala_pydanticai.py`](olala_pydanticai.py) | La même chose sous forme d'agent [PydanticAI](https://ai.pydantic.dev) : Monty est un outil `python(code)`, la réponse finale est un objet Pydantic validé |
| [`telemetry.py`](telemetry.py) | Traces [Logfire](https://pydantic.dev/logfire) des sessions Monty, des appels DSPy et PydanticAI et des requêtes HTTP vers Olala |
| [`bench.sh`](bench.sh) | Le pipeline complet : optimisation sur Q6, banc Q6, banc Q8, comparaison ; 5e bras PydanticAI si `PYDANTICAI_BENCH=1` |

Deux styles d'outils sont disponibles (`--style`) :

* `dict` : `ventes(jour) -> dict {produit: unités}` et `prix(produit)` ;
* `pydantic` (par défaut) : `ventes(jour=None) -> list[Vente]`, où `Vente` est une classe
  Pydantic exposée dans la sandbox avec `pydantic_monty.ClassInstance`. Le prompt est
  **généré depuis la classe**, donc les produits valides y figurent noir sur blanc
  (`produit: Literal['croissant', 'baguette', 'pain au chocolat']`). La réponse du script
  est validée par un `TypeAdapter` : une liste ou un dict renvoie une erreur au modèle,
  qui se corrige.

## Démarrer

Prérequis : [uv](https://docs.astral.sh/uv/) et un Mac Apple Silicon (Metal) ou une machine
équipée d'un GPU.

**1. Le moteur.** Compilez `llama-server` depuis le fork officiel OVHai-LLM de llama.cpp,
qui prend en charge l'architecture hybride d'Olala (Mamba3-MIMO, attention différentielle, MoE) :

```bash
git clone -b olala-master https://github.com/OVHai-LLM/llama.cpp ~/llama.cpp-olala
```

```bash
cmake -S ~/llama.cpp-olala -B ~/llama.cpp-olala/build -DGGML_METAL=ON \
  && cmake --build ~/llama.cpp-olala/build -j --target llama-server
```

Utilisez ce binaire compilé depuis le fork Olala (`$HOME/llama.cpp-olala/build/bin/llama-server`,
ou `LLAMA_SERVER` dans `bench.sh`) — pas un `llama-server` Homebrew générique (versions trop
anciennes pour Olala).

**2. Les poids.** Téléchargez les GGUF publics depuis
[OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF](https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF)
(Apache 2.0) :

```bash
uvx --from huggingface_hub hf download OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF Olala-v1.0-mini-7A1B-q6_k.gguf --local-dir models
```

**3. Le serveur**, avec la réflexion plafonnée à 1 024 tokens. Sans ce plafond, Olala peut
consommer tout son budget à réfléchir et ne jamais écrire le code :

```bash
$HOME/llama.cpp-olala/build/bin/llama-server -m models/Olala-v1.0-mini-7A1B-q6_k.gguf -ngl 99 -fa 1 -c 32768 -np 4 --port 9932 --jinja \
  --alias olala --reasoning-effort low --reasoning-budget 1024
```

Avec `-np 4` et `-c 32768`, chaque slot n'a environ **8 192** tokens de contexte (`c / np`). C'est le réglage
attendu pour **`olala_dspy.py` smoke et bench** avec `programme_pydantic.json` (prompt court, `--threads 4`).
Pour **`olala_pydanticai.py`** (instruction few-shot + historique des appels `python()`), relancez le serveur avec
**`-np 1`** pour les 32k sur une seule requête, sinon `exceed_context_size_error` (ex. fumée q41 avec `-np 4`,
voir [PR #6](https://github.com/DealExMachina/olala-monty-dspy/pull/6)). `bench.sh` fait ce redémarrage pour le
bras `q6-pydanticai` ; `OLALA_LLAMA_NP` vaut **4** par défaut et **1** pour ce segment.

### Smoke vs bench

| | **Smoke** | **Bench** |
|---|---|---|
| Objectif | Vérification rapide (quelques questions) | Mesure sur tout le jeu de test (22 q × répétitions) |
| `olala_dspy.py` | `smoke` ; charge `programme_{style}.json` si le fichier est là (comme bench, sans `--opt`) | `bench --tag …` ; même chargement programme, défaut `programme_{style}.json` |
| `olala_pydanticai.py` | `smoke` ; défaut `programme_pydantic.json` si présent | `bench --tag …` ; même règle |
| Sans DSPy exporté | `--prog aucun` sur les deux CLI | idem |

Générez `programme_pydantic.json` avec `uv run olala_dspy.py optimise --style pydantic` (ou copiez un artefact
sous la racine du dépôt). Ne modifiez pas localement les outils `ventes()` / `banque` dans `olala_dspy.py` pour
des essais : les démos du programme et le juge supposent l'API commitée ; des forks locaux (ex. variante
`journees()`) cassent les smokes qui chargent le programme.

**4. Les exemples :**

```bash
uv run olala_monty.py
```

Serveur Olala Q6 sur le port 9932 avec **`-np 1`** et **`--alias olala`** avant smoke ou bench PydanticAI.

```bash
uv run olala_pydanticai.py smoke
```

Charge `programme_pydantic.json` automatiquement s'il est présent (`--prog aucun` pour l'instruction de départ).

```bash
uv run olala_pydanticai.py
```

Sans sous-commande : requête libre ou petit lot de questions avec l'instruction de base (sans programme).

**Banc PydanticAI** (même jeu de test que `olala_dspy.py bench` : 22 questions × 3 répétitions,
juge `juger()` sur `Reponse.valeur`). Charge `programme_pydantic.json` si présent (instruction
et démos exportées par `olala_dspy.py optimise --style pydantic`) ; `--prog aucun` pour l'instruction
de départ sans few-shot :

```bash
uv run olala_pydanticai.py bench --tag q6-pydanticai --reps 3 --temperature 0.3
```

```bash
uv run olala_pydanticai.py bench --tag q6-pydanticai-sans-dspy --prog aucun --out ab/bench-q6-pydanticai-sans-dspy.json
```

Alias `--repeats` (comme DSPy) et `--threads` (défaut 4) sont aussi acceptés. JSON par défaut :
`ab/bench-<tag>.json`.

Le harness PydanticAI coupe les boucles outil comme le bras DSPy avec `essais_precedents` : si le même
code `python()` est envoyé deux fois de suite, si Monty renvoie deux fois la même erreur, ou après
**8** appels outil (`OLALA_PYAI_MAX_TOOL_ROUNDS`), le run agent est interrompu, la session Monty est
jetée et la question est relancée (jusqu'à **3** runs, nouvelle session à chaque fois) avec un résumé
des essais dans le prompt. Les métadonnées `tentatives` du JSON de banc listent chaque run (`loop`,
`appels`, durée).

```bash
uv run olala_dspy.py smoke --style pydantic
```

Avec `programme_pydantic.json` à la racine, même comportement que un mini-bench (pas besoin de `--opt`).
Serveur recommandé : **`-np 4`** (voir ci-dessus).

Pour le pipeline complet (optimisation et banc Q6/Q8, environ une heure sur un Mac M-series) ;
5e bras PydanticAI optionnel sur le même serveur Q6 :

```bash
LLAMA_SERVER=$HOME/llama.cpp-olala/build/bin/llama-server OLALA_MODELS=models bash bench.sh
```

```bash
PYDANTICAI_BENCH=1 LLAMA_SERVER=$HOME/llama.cpp-olala/build/bin/llama-server OLALA_MODELS=models bash bench.sh
```

**Traces Logfire (optionnel).** Rien n'est envoyé sans `LOGFIRE_TOKEN`. Pour voir les spans
dans le terminal sans rien envoyer :

```bash
LOGFIRE_CONSOLE=1 uv run olala_dspy.py smoke
```

## Exemples commentés

Tous les extraits ci-dessous viennent de vrais runs d'Olala `q6_k` ou `q8_0` en local.
Les commentaires du code sont retirés, et les passages coupés sont marqués `…`.

### 1. La boucle : écrire, exécuter, se corriger (`olala_monty.py`)

Olala écrit un premier script faux. Monty renvoie l'erreur Python telle quelle, et Olala
corrige seul :

```text
❓ Quel produit a rapporté le plus de chiffre d'affaires sur la période,
   et quelle est sa part du CA total en % (1 décimale) ?

── Olala écrit du code ──
max_product = max(ventes(jour) for jour in jours())
…
── Monty (38.6 ms) ── ❌ TypeError: '>' not supported between instances of 'dict' and 'dict'

── Olala écrit du code ──
total_revenue = {}
for jour in jours():
    ventes_jour = ventes(jour)
    for produit, quantite in ventes_jour.items():
        total_revenue[produit] = total_revenue.get(produit, 0) + quantite * prix(produit)
total_ca = sum(total_revenue.values())
produit_max = max(total_revenue, key=lambda p: total_revenue[p])
part = (total_revenue[produit_max] / total_ca) * 100
part_rounded = round(part, 1)
print({"produit": produit_max, "part": part_rounded})
── Monty (45.4 ms) ── ✅ "{'produit': 'baguette', 'part': 51.9}"

💬 baguette a rapporté 51.9% du CA total.
```

**Pourquoi c'est utile :** l'erreur est le meilleur signal possible. Elle est précise,
gratuite et instantanée. Et comme la session est un REPL, la question suivante (« pour
ce produit, quel a été son meilleur jour ? ») peut réutiliser `total_revenue` sans tout
recalculer.

### 2. Les garde-fous de la sandbox

`olala_monty.py` se termine par une démonstration : quatre bouts de code interdits, exécutés exprès dans des sessions neuves :

```text
open("/etc/passwd").read()   → PermissionError: Permission denied: '/etc/passwd'   (10 ms)
import os; os.listdir('/')   → PermissionError: Permission denied: '/'             (4 ms)
while True: pass             → TimeoutError: feed time limit exceeded: 1.0005s > 1s
[0] * 10**9                  → MemoryError: memory limit exceeded: 16000044392 bytes > 67108864 bytes
```

**Pourquoi c'est utile :** on peut exécuter du code écrit par un modèle, y compris par
un modèle manipulé par une injection de prompt, sans risque pour la machine.

### 3. Monty dit « ça tourne », pas « c'est juste »

Un autre run, avec dans le prompt un exemple écrit à la main qui ne portait que sur le premier jour :

```text
── Olala écrit du code ──
max_product = max(ventes(jours()[0]).items(), key=lambda x: x[1])
ca_total = sum(ventes(jours()[0]).values())
…
── Monty (36.3 ms) ── ✅ {'product': 'baguette', 'revenue_share': 59.04761904761905}
💬 … sa part du CA total est de 59.0 %.          ← faux : 51.9 %
```

Le code est valide, mais il ne regarde que le premier jour et compte des unités au lieu
d'euros. **Pourquoi c'est utile :** c'est pour ça que `olala_dspy.py` compare la valeur
renvoyée à une vérité terrain calculée sur les données. Sans juge, on ne mesure que la
syntaxe.

### 4. DSPy choisit les exemples du prompt (`olala_dspy.py optimise`)

`BootstrapFewShot` fait tourner Olala sur les questions d'entraînement. Il ne garde comme
démos que les traces exécutées **du premier coup** et dont la valeur est **juste**.
Par exemple :

```python
# démo retenue pour « Quel est le chiffre d'affaires total (tous produits) du 2026-12-04 ? »
date = "2026-12-04"
sales = ventes(date)
total = sum(qty * prix(p) for p, qty in sales.items())
print(f"{total:.2f}")
```

Résultat sur la validation : **70 % → 90 %** en 74 secondes d'optimisation.

**Pourquoi c'est utile :** un exemple écrit à la main est recopié tel quel. Ici, un
exemple « premier jour » donnait `jours()[0]` dans 3 runs sur 4. Les démos choisies
par DSPy sont des réussites du modèle lui-même, vérifiées par Monty.

### 5. Des outils typés avec Pydantic (`--style pydantic`)

Les outils renvoient des objets `Vente` (une classe Pydantic exposée par
`pydantic_monty.ClassInstance`). Le prompt est **généré depuis la classe** :

```text
Déjà définies dans l'interpréteur, à appeler directement (ne les redéfinis pas, n'importe rien) :
jours() -> list[str] ; ventes(jour: str | None = None) -> list[Vente]  (toutes les lignes si jour est None).
Champs d'une Vente :
    jour: str  # 'YYYY-MM-DD'
    produit: Literal['croissant', 'baguette', 'pain au chocolat']
    unites: int
    prix_unitaire: float  # euros
```

Une ligne suffit alors, sans clé à deviner :

```python
sum(v.unites * v.prix_unitaire for v in ventes() if v.produit == 'pain au chocolat')   # → 901.9
```

**Pourquoi c'est utile :** les valeurs valides (`Literal`) sont dans le prompt. Avec un
simple dict, Olala écrivait `'pain au chocolat'` au lieu de `'pain_au_chocolat'`,
obtenait 0 sans erreur, et ratait 15 tentatives sur 15. La réponse est aussi validée
par un `TypeAdapter` : un script qui renvoie une liste au lieu d'une valeur reçoit une
erreur et se corrige.

### 6. La garde anti-redéfinition

Avec un stub de classe dans le prompt, Olala avait tendance à le réécrire :

```python
def main():
    ventes = ventes()                     # écrase la fonction fournie
    total_ca = sum(v.prix_unitaire * v.unites for v in ventes)
    …
```

Une analyse AST côté hôte refuse ce script **avant** de l'exécuter, ce qui garde la
session REPL propre, et explique pourquoi :

```text
n'utilise pas ventes comme nom de variable, cela écrase la fonction fournie
(écris par exemple lignes = ventes() au lieu de ventes = ventes())
```

Au smoke test, cette question passe de ❌ (3 essais) à ✅ au 2e essai.

### 7. Le même agent avec PydanticAI (`olala_pydanticai.py`)

Monty devient un outil `python(code)` que l'agent appelle autant qu'il veut. La réponse
finale est un objet Pydantic validé :

```text
✅ 26s  Quel jour le chiffre d'affaires total a-t-il été le plus élevé ?
    → Reponse(valeur='2026-12-05', explication='Le jour avec le plus grand total de ventes est le 5 décembre 2026.')
✅ 35s  Quelle part du chiffre d'affaires total de la période les baguettes représentent-elles ?
    → Reponse(valeur=51.9, explication="Les baguettes représentent environ 51,9 % du chiffre d'affaires total.")
✅ 24s  Quel est le chiffre d'affaires total des pains au chocolat sur la période ?
    → Reponse(valeur=901.9, explication='… de 901.90 euros.')

5/5 justes
```

**Pourquoi c'est utile :** c'est la forme à brancher dans une application. On obtient un
objet typé, `valeur` pour la machine et `explication` pour l'humain, au lieu d'un texte
à analyser.

### 8. Les traces Logfire

Avec `LOGFIRE_CONSOLE=1`, chaque exécution sandbox apparaît comme un span, avec le code
exécuté et les limites appliquées. Avec `LOGFIRE_TOKEN`, les mêmes traces partent vers
Logfire, avec les appels DSPy, PydanticAI et HTTP vers Olala :

```text
15:24:00.221   session main.py
             │ monty_version='1.7.0'
             │ max_feed_duration_micros=None …
15:24:00.221   run code
             │ code='sum(range(10))'
             │ sandbox.execution.language='python'
```

**Pourquoi c'est utile :** en production, on veut savoir quel code le modèle a exécuté,
combien de temps il a pris et ce qui a échoué. Le code généré devient une donnée
d'observabilité comme une autre.

## Résultats : faut-il du Q6 ou du Q8 ?

Le banc a tourné le 13/12/2026 sur un MacBook Pro M-series. Les deux GGUF utilisés ont
exactement le même SHA-256 que les fichiers publiés sur Hugging Face, et le build de
llama-server provient de la branche `olala-master` du fork officiel. Le programme évalué
est celui produit par DSPy (style `dict`), et il est identique pour les deux quantizations.
L'échantillon compte 22 questions de test, jamais vues pendant l'optimisation, répétées
3 fois (température 0,3).

**Optimisation du prompt (DSPy `BootstrapFewShot`, 74 s)**

| Prompt | Validation (10 questions) |
|---|---|
| Instruction seule, sans exemple | 70 % |
| + 3 démos choisies par DSPy parmi les réussites d'Olala vérifiées par Monty | **90 %** |

**Q6 contre Q8** ([détail](results/2026-12-13-q6-vs-q8/compare.txt))

| | Justes | IC 95 % (Wilson) | Temps moyen par question |
|---|---|---|---|
| `q6_k` (6,3 Go) | 48/66 (73 %) | 61–82 % | 53 s |
| `q8_0-safe2` (6,9 Go) | 48/66 (73 %) | 61–82 % | 59 s |

* Par tentative appariée, Q6 est seul juste 3 fois et Q8 seul juste 3 fois : McNemar exact,
  **p = 1,0**.
* Par question : égalité sur 18 questions et 2 questions pour chacun, test du signe **p = 1,0**.
* **Le Q6 suffit** : aucune différence mesurable, et un écart réel de plus de 7 points
  environ est peu probable. Limites : le prompt a été optimisé sur Q6, et il n'y a
  qu'un type de tâche et un build.

**Ce qui fait vraiment échouer le modèle.** 15 des 18 échecs étaient identiques sur Q6 et Q8.
Olala écrivait `ventes(j).get('pain au chocolat', 0)` alors que la clé était
`pain_au_chocolat`. Le script tournait et renvoyait 0. Le défaut venait de la conception
des outils, pas de la quantization. D'où les deux corrections du dépôt : des noms de
produits naturels, et le style `pydantic`, qui énumère les valeurs valides dans le prompt.

Trois leçons tirées en chemin :

1. **Un exemple écrit à la main dans le prompt est recopié.** Avec un exemple « premier
   jour », 3 runs sur 4 ne calculaient que `jours()[0]`. Il vaut mieux laisser DSPy choisir
   les démos parmi les réussites du modèle lui-même.
2. **Monty valide l'exécution, pas la justesse.** Il faut un juge qui compare la *valeur*
   renvoyée à une vérité terrain.
3. **Dans DSPy 3.5, utilisez `model_type="chat"` face à llama-server.** Le moteur natif
   `lm15` parle par défaut l'API *Responses*, et llama-server y rejette les tours
   `assistant` des démos (« Cannot determine type of 'item' »).

## Banc 2 : style Pydantic, avec et sans DSPy

Relancé le 13/12/2026, avec les mêmes GGUF publics, le même build et les mêmes 22 questions
de test × 3 répétitions. Quatre bras, et un seul facteur qui change par comparaison
([détail](results/2026-12-13-pydantic-dspy/compare.txt)) :

| Bras | Justes | IC 95 % | Juste au 1er essai | Essais moyens | Temps moyen |
|---|---|---|---|---|---|
| `q6-pydantic` (classes Pydantic + démos DSPy) | 55/66 (83 %) | 73–90 % | 53/66 | 1,09 | 44 s |
| `q8-pydantic` | 57/66 (86 %) | 76–93 % | 56/66 | 1,05 | 43 s |
| `q6-pydantic-sans-dspy` (même instruction, aucune démo) | 56/66 (85 %) | 74–92 % | 42/66 | 1,48 | 84 s |
| `q6-dict` (dicts à noms naturels + démos DSPy) | 58/66 (88 %) | 78–94 % | 58/66 | 1,03 | 43 s |

* **Q6 contre Q8** (style `pydantic`) : 5 contre 7 tentatives discordantes, McNemar
  **p = 0,77**. Le verdict du premier banc tient : **le Q6 suffit**.
* **DSPy** : la justesse *finale* ne bouge pas (p = 1,0), car sans démos Olala finit par
  y arriver grâce aux messages d'erreur. Mais il réussit au **premier essai** 53 fois
  au lieu de 42 (17 contre 6 discordants, McNemar **p = 0,035**). Il est aussi
  **deux fois plus rapide** (44 s contre 84 s en moyenne, plus rapide sur 60 tentatives
  sur 66). Sans démos, il redéfinit `Vente`, importe des modules ou invente des variables
  (`days`), et la garde puis les relances rattrapent l'erreur.
* **Pydantic contre dict** : pas de différence significative (6 contre 9 discordants,
  p = 0,61). Les deux styles échouent sur des questions *différentes* (5 questions
  chacun, test du signe p = 1,0).

**Ce que les classes Pydantic ont réellement apporté.** Le type `Literal` énumère les noms
de produits dans le prompt. Le piège de clé du premier banc (15 échecs sur 18) a disparu :
aucune erreur de nom de produit dans ce banc. Les noms naturels des dicts le corrigent aussi,
et c'est pourquoi `dict` remonte au même niveau. Les nouveaux échecs viennent de la forme
*en lignes* : `ventes()` renvoie une ligne par (jour, produit), et Olala confond lignes et
quantités :

* « Combien d'articles le 2026-12-04 ? » → `len(ventes('2026-12-04'))` = 3 lignes, au lieu de 605 unités.
* « De combien de % le meilleur jour dépasse la moyenne ? » → `len(ventes())` jours, soit 3 fois trop.
* « CA total des pains au chocolat » → somme de toutes les lignes, sans filtre sur le produit.
* « Combien de jours plus de 300 baguettes ? » → `for jour in ventes(): ventes(jour)` : la boucle parcourt des *lignes* au lieu de `jours()`, et le script renvoie 0 sans erreur.

Le dict `{produit: unités}` par jour encode déjà l'agrégation, et la ligne Pydantic la laisse
au modèle. Pydantic garde deux atouts : la **validation de la réponse** (`TypeAdapter`, qui
refuse un dict ou une liste) et une **documentation générée depuis le code**, qui ne peut
pas diverger des outils. Sur ce jeu de données, cela ne s'est pas traduit en justesse.

## Crédits

* **[Olala](https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF)** (v1.0-mini-7A1B) :
  [OVHai-LLM](https://github.com/OVHai-LLM), licence Apache 2.0.
* **[llama.cpp](https://github.com/ggml-org/llama.cpp)** et ggml : Georgi Gerganov et les
  contributeurs ; support d'Olala dans le fork [OVHai-LLM/llama.cpp](https://github.com/OVHai-LLM/llama.cpp).
* **[Monty](https://github.com/pydantic/monty)**, **[Pydantic](https://github.com/pydantic/pydantic)**,
  **[PydanticAI](https://github.com/pydantic/pydantic-ai)** et **[Logfire](https://github.com/pydantic/logfire)** :
  l'équipe [Pydantic](https://pydantic.dev).
* **[DSPy](https://github.com/stanfordnlp/dspy)** : Stanford NLP et les contributeurs.
* **[uv](https://github.com/astral-sh/uv)** : Astral.

Exemple réalisé par [Deal ex Machina](https://github.com/DealExMachina).

## Licences

**Le code de ce dépôt** est sous licence [MIT](LICENSE), © 2026 Deal ex Machina SAS.

Cette licence couvre uniquement les scripts et les résultats publiés ici. Les dépendances
et le modèle gardent leur propre licence. Ils ne sont **pas redistribués** par ce dépôt :
`uv` les télécharge depuis PyPI, et les poids viennent de Hugging Face.

| Composant | Rôle ici | Licence |
|---|---|---|
| [Olala v1.0-mini-7A1B GGUF](https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF) | modèle (poids) | Apache 2.0 |
| [OVHai-LLM/llama.cpp](https://github.com/OVHai-LLM/llama.cpp) (fork de [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp)) | serveur d'inférence | MIT |
| [pydantic-monty](https://github.com/pydantic/monty) | sandbox Python | MIT |
| [Pydantic](https://github.com/pydantic/pydantic) | classes et validation | MIT |
| [PydanticAI](https://github.com/pydantic/pydantic-ai) (`pydantic-ai-slim`) | agent | MIT |
| [Logfire](https://github.com/pydantic/logfire) (SDK) | traces | MIT (le SDK ; la plateforme Logfire est un service hébergé avec ses propres conditions) |
| [DSPy](https://github.com/stanfordnlp/dspy) | optimisation du prompt | MIT |
| [uv](https://github.com/astral-sh/uv) | exécution des scripts | MIT ou Apache 2.0 |
| [huggingface_hub](https://github.com/huggingface/huggingface_hub) (`hf`) | téléchargement des poids | Apache 2.0 |

Si vous redistribuez les poids d'Olala, la licence Apache 2.0 impose de conserver ses
fichiers `LICENSE` et `NOTICE`, présents dans le dépôt Hugging Face.
