#!/bin/bash
# energia-no.sh — liga/desliga um rádio Meshtastic alimentado por uma tomada/USB inteligente no Home Assistant.
# Útil para "reiniciar na marra" um nó sem bateria que travou.
# Uso: energia-no.sh estado | liga | desliga | reinicia
# Variáveis: HA_URL, HA_TOKEN, ENTIDADE (ex.: switch.tomada_radio), IP_NO (para conferir se voltou à rede).
: "${HA_URL:?}" "${HA_TOKEN:?}" "${ENTIDADE:?}" "${IP_NO:?}"
H="$HA_URL/api"
sv(){ curl -s -m10 -o /dev/null -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
        -d "{\"entity_id\":\"$ENTIDADE\"}" "$H/services/switch/$1"; }
st(){ curl -s -m8 -H "Authorization: Bearer $HA_TOKEN" "$H/states/$ENTIDADE" \
        | python3 -c 'import sys,json;print(json.load(sys.stdin)["state"])'; }
# tomadas na nuvem (Tuya etc.) confirmam com atraso: espera o estado mudar
ate(){ for _ in $(seq 1 20); do [ "$(st)" = "$1" ] && break; sleep 1; done; echo "tomada → $(st)"; }
espera_volta(){
  for k in $(seq 1 30); do
    ping -c1 -W2 "$IP_NO" >/dev/null && { echo "✅ rádio de volta na rede (~$((k*3))s)"; return 0; }
    sleep 1
  done
  echo "❌ rádio não voltou em ~90s"; return 1
}
case "$1" in
  estado)   echo "tomada: $(st) · rede: $(ping -c1 -W2 "$IP_NO" >/dev/null && echo responde || echo fora)";;
  liga)     sv turn_on; ate on; espera_volta;;
  desliga)  sv turn_off; ate off;;
  reinicia) sv turn_off; ate off; sleep 5; sv turn_on; ate on; sleep 10; espera_volta;;
  *) sed -n 2,5p "$0";;
esac
