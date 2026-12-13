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

## Les scripts

| Fichier | Ce qu'il montre |
|---|---|
| [`olala_monty.py`](olala_monty.py) | La boucle agent minimale : une session Monty en mode REPL sur plusieurs questions enchaînées, avec démonstration des garde-fous (fichiers, `os`, boucle infinie, mémoire) |
| [`olala_dspy.py`](olala_dspy.py) | DSPy optimise le prompt (`BootstrapFewShot` ou `GEPA`), Monty exécute et sert de juge ; banc d'essai et test statistique apparié |
| [`olala_pydanticai.py`](olala_pydanticai.py) | La même chose sous forme d'agent [PydanticAI](https://ai.pydantic.dev) : Monty est un outil `python(code)`, la réponse finale est un objet Pydantic validé |
| [`telemetry.py`](telemetry.py) | Traces [Logfire](https://pydantic.dev/logfire) des sessions Monty, des appels DSPy et PydanticAI et des requêtes HTTP vers Olala |
| [`bench.sh`](bench.sh) | Le pipeline complet : optimisation sur Q6, banc Q6, banc Q8, comparaison |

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
git clone -b olala-master https://github.com/OVHai-LLM/llama.cpp
```

```bash
cmake -S llama.cpp -B llama.cpp/build -DGGML_METAL=ON && cmake --build llama.cpp/build -j --target llama-server
```

**2. Les poids.** Téléchargez les GGUF publics depuis
[OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF](https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF)
(Apache 2.0) :

```bash
uvx --from huggingface_hub hf download OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF Olala-v1.0-mini-7A1B-q6_k.gguf --local-dir models
```

**3. Le serveur**, avec la réflexion plafonnée à 1 024 tokens. Sans ce plafond, Olala peut
consommer tout son budget à réfléchir et ne jamais écrire le code :

```bash
llama.cpp/build/bin/llama-server -m models/Olala-v1.0-mini-7A1B-q6_k.gguf -ngl 99 -fa 1 -c 32768 -np 4 --port 9932 --jinja --reasoning-effort low --reasoning-budget 1024
```

**4. Les exemples :**

```bash
uv run olala_monty.py
```

```bash
uv run olala_pydanticai.py
```

```bash
uv run olala_dspy.py smoke
```

Pour le pipeline complet (optimisation et banc Q6/Q8, environ une heure sur un Mac M-series) :

```bash
LLAMA_SERVER=llama.cpp/build/bin/llama-server OLALA_MODELS=models bash bench.sh
```

**Traces Logfire (optionnel).** Rien n'est envoyé sans `LOGFIRE_TOKEN`. Pour voir les spans
dans le terminal sans rien envoyer :

```bash
LOGFIRE_CONSOLE=1 uv run olala_dspy.py smoke
```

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
