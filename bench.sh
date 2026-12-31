#!/usr/bin/env bash
# Banc complet : isole l'effet de la quantization, de DSPy et des outils Pydantic.
#   q6-pydantic           style pydantic, prompt optimisé par DSPy, Olala Q6   (référence)
#   q8-pydantic           idem en Q8                                             → effet de la quantization
#   q6-pydantic-sans-dspy idem sans démos DSPy                                   → effet de DSPy
#   q6-dict               style dict (noms naturels), prompt optimisé par DSPy   → effet des classes Pydantic
#   q6-pydanticai         (optionnel) agent PydanticAI, même programme / test   → PydanticAI vs DSPy
# Activer le 5e bras : PYDANTICAI_BENCH=1 bash bench.sh
set -u
cd "$(dirname "$0")"
# llama-server compilé depuis https://github.com/OVHai-LLM/llama.cpp (branche olala-master)
BIN=${LLAMA_SERVER:-llama-server}
# GGUF publics : https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF
M=${OLALA_MODELS:-models}
# Slots parallèles (-np) : le contexte -c est partagé (n_ctx ≈ c / np par slot).
# DSPy bench : 4 slots pour --threads 4. PydanticAI : 1 slot (prompt agent + boucle outils > 8k).
OLALA_LLAMA_NP=${OLALA_LLAMA_NP:-4}
PY=(uv run -q olala_dspy.py)
PYAI=(uv run -q olala_pydanticai.py)
mkdir -p ab

serve() {  # serve <nom_log> <fichier gguf> [np]
  local np="${3:-$OLALA_LLAMA_NP}"
  # Réflexion plafonnée : au-delà de 1024 tokens, le serveur clôt la réflexion et Olala doit répondre.
  "$BIN" -m "$M/$2" -ngl 99 -fa 1 -c 32768 -np "$np" --host 127.0.0.1 --port 9932 --jinja \
    --alias olala --reasoning-effort low --reasoning-budget 1024 \
    --reasoning-budget-message "Assez réfléchi : j'écris maintenant le script." \
    > "ab/$1-server.log" 2>&1 &
  SRV=$!
  until curl -sf -m 2 http://127.0.0.1:9932/health >/dev/null; do sleep 2; done
}

serve q6 Olala-v1.0-mini-7A1B-q6_k.gguf
for st in pydantic dict; do
  [ -f "programme_$st.json" ] || "${PY[@]}" optimise --style $st 2>&1 | tee "ab/optimise-$st.log"
done
"${PY[@]}" bench --style pydantic --tag q6-pydantic 2>&1 | tee ab/bench-q6-pydantic.log
"${PY[@]}" bench --style pydantic --prog aucun --tag q6-pydantic-sans-dspy 2>&1 | tee ab/bench-q6-pydantic-sans-dspy.log
"${PY[@]}" bench --style dict --tag q6-dict 2>&1 | tee ab/bench-q6-dict.log
if [ "${PYDANTICAI_BENCH:-0}" = 1 ]; then
  kill $SRV; wait $SRV 2>/dev/null
  serve q6-pydanticai Olala-v1.0-mini-7A1B-q6_k.gguf 1
  "${PYAI[@]}" bench --tag q6-pydanticai --prog programme_pydantic.json 2>&1 | tee ab/bench-q6-pydanticai.log
fi
kill $SRV; wait $SRV 2>/dev/null

serve q8 Olala-v1.0-mini-7A1B-q8_0-safe2.gguf
"${PY[@]}" bench --style pydantic --tag q8-pydantic 2>&1 | tee ab/bench-q8-pydantic.log
kill $SRV; wait $SRV 2>/dev/null

for pair in "q6-pydantic q8-pydantic" "q6-pydantic q6-pydantic-sans-dspy" "q6-pydantic q6-dict"; do
  echo "===== $pair"; "${PY[@]}" compare $pair
done 2>&1 | tee ab/compare.txt
echo DONE
