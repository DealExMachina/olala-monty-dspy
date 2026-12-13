#!/usr/bin/env bash
# 1) DSPy optimise le prompt sur Q6  2) même programme évalué sur Q6 puis Q8  3) test apparié
set -u
cd "$(dirname "$0")"
# llama-server compilé depuis https://github.com/OVHai-LLM/llama.cpp (branche olala-master)
BIN=${LLAMA_SERVER:-llama-server}
# GGUF publics : https://huggingface.co/OVHaiLLM/Olala-v1.0-mini-7A1B-GGUF
M=${OLALA_MODELS:-models}
# Réflexion plafonnée : au-delà de 1024 tokens, le serveur clôt la réflexion et Olala doit répondre.
FLAGS=(-ngl 99 -fa 1 -c 32768 -np 4 --host 127.0.0.1 --port 9932 --jinja
       --reasoning-effort low --reasoning-budget 1024
       --reasoning-budget-message "Assez réfléchi : j'écris maintenant le script.")
PY=(uv run -q olala_dspy.py)
mkdir -p ab

serve() {  # serve <nom> <fichier gguf>
  "$BIN" -m "$M/$2" "${FLAGS[@]}" > "ab/$1-server.log" 2>&1 &
  SRV=$!
  until curl -sf -m 2 http://127.0.0.1:9932/health >/dev/null; do sleep 2; done
}

serve q6 Olala-v1.0-mini-7A1B-q6_k.gguf
[ -f programme_optimise.json ] || "${PY[@]}" optimise 2>&1 | tee ab/optimise.log
"${PY[@]}" bench --tag q6 2>&1 | tee ab/bench-q6.log
kill $SRV; wait $SRV 2>/dev/null

serve q8 Olala-v1.0-mini-7A1B-q8_0-safe2.gguf
"${PY[@]}" bench --tag q8 2>&1 | tee ab/bench-q8.log
kill $SRV; wait $SRV 2>/dev/null

"${PY[@]}" compare q6 q8 2>&1 | tee ab/compare.txt
echo DONE
