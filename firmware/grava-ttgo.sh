#!/bin/bash
# grava-ttgo.sh — grava Meshtastic num TTGO LoRa32 v1.6.1 (ESP32 + SX1276, 915 MHz) e aplica a config padrão.
# Uso: grava-ttgo.sh <nome-longo> <nome-curto(4)> [porta]
#   ex.: grava-ttgo.sh "ITJ-Base-01" ITJ1
# Pré-requisitos (em DIR, padrão ~/meshtastic):
#   venv/ com esptool + meshtastic CLI;  fw/ com o firmware oficial descompactado (firmware-tlora-v2-1-1_6-*.factory.bin
#   e o device-install.sh que vem junto).
# Canal privado: PSK em $DIR/canal-privado.psk (fora do git). Sem o arquivo, o script gera uma.
set -euo pipefail
NOME="${1:?nome longo}"; CURTO="${2:?nome curto}"
PORTA="${3:-$(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | head -1)}"
DIR="${DIR:-$HOME/meshtastic}"; CANAL="${NOME_PRIVADO:-PRIVADO}"
[ -n "$PORTA" ] || { echo "❌ nenhuma placa no USB"; exit 1; }
cd "$DIR"; V=./venv/bin
FW=$(ls fw/firmware-tlora-v2-1-1_6-*.factory.bin | head -1)

echo "== placa em $PORTA"; $V/esptool --port "$PORTA" chip-id | grep -E "Chip is|Chip type" || true
echo "== gravando $FW (apaga o firmware anterior)"
( cd fw && PATH="$PWD/../venv/bin:$PATH" ./device-install.sh -p "$PORTA" -f "$(basename "$FW")" )
sleep 15

PSKF="$DIR/canal-privado.psk"
[ -s "$PSKF" ] || { head -c 32 /dev/urandom | base64 > "$PSKF"; chmod 600 "$PSKF"; }
M="$V/meshtastic --port $PORTA"
# Padrão da rede comunitária de SC: região ANZ (915 MHz), preset LongFast, hop 3, MQTT desligado no canal público.
$M --set lora.region ANZ --set lora.modem_preset LONG_FAST --set lora.hop_limit 3
sleep 10
$M --set-owner "$NOME" --set-owner-short "$CURTO"
sleep 5
$M --ch-add "$CANAL" >/dev/null; sleep 5
$M --ch-set psk "base64:$(cat "$PSKF")" --ch-index 1
sleep 5
$M --info | grep -E "Owner|region|modemPreset|hopLimit|name" | head -20
echo "✅ $NOME ($CURTO) gravado. Canal 0 = LongFast público · canal 1 = $CANAL privado."
