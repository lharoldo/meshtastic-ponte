# meshtastic-ponte

Rede de rádio **LoRa/Meshtastic entre duas cidades de Santa Catarina** (Florianópolis ↔ Itajaí, ~90 km), com os dois lados ligados por **MQTT sobre VPN**, chat web, respondedor automático para a rede comunitária e vigia de proximidade de rádios portáteis.

Mensagens de texto e posição funcionam sem celular e sem internet dentro do alcance do rádio. Quando não há repetidor no meio do caminho, a ponte MQTT liga as duas cidades.

## Hardware

| Papel | Placa | Observação |
|---|---|---|
| Nó fixo de Itajaí | TTGO LoRa32 v1.6.1 (ESP32-PICO-D4 + SX1276, 915 MHz) | na USB de um SBC Linux, sem Wi-Fi |
| Nó fixo de Florianópolis | ESP32 + SX1276/SX1262 | no Wi-Fi, uplink MQTT do próprio firmware |
| Portáteis | Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262) | Bluetooth com o app Meshtastic |
| Gateway / servidor | qualquer Linux (SBC ARM, LXC, VM) | Mosquitto, Python 3.11+ |

Região **ANZ (915–928 MHz)**, preset **LongFast**, hop limit 3: o padrão da rede comunitária de SC.

> ESP32 consome 80–120 mA (~12 Wh/dia). Serve para nó na tomada; para solar, prefira nRF52 (RAK4631, Heltec T114).

## Arquitetura

```mermaid
flowchart LR
    subgraph ITJ[Itajaí]
        R1[Rádio ITJ<br/>TTGO LoRa32] -- USB serial --> GW[gateway/mesh-serial.py]
        GW <--> B1[(Mosquitto ITJ)]
        RESP[gateway/mesh-responde.py] <--> B1
    end
    subgraph FLN[Florianópolis]
        R2[Rádio FLN<br/>uplink/downlink MQTT] <-- Wi-Fi --> B2[(Mosquitto FLN)]
    end
    B1 <-. VPN .-> P[ponte/mesh-ponte.py]
    B2 <--> P
    P --> TG[Telegram]
    CHAT[chat/mesh-chat.py<br/>PWA :8096] <--> B1
    CHAT <--> B2
    VIV[ferramentas/mesh-vivos.py] -- traceroute cifrado --> B2
    R1 <-. LoRa .-> MESH((Rede comunitária<br/>LongFast))
    R2 <-. LoRa .-> MESH
    R2 <-. LoRa .-> PORT[Portáteis<br/>Heltec V3]
```

### Canais

| Índice | Nome | Chave | Uso |
|---|---|---|---|
| 0 | LongFast | padrão pública | rede comunitária |
| 1 | PRIVADO (configurável) | PSK própria de 32 bytes | grupo da família |
| 2 | PONTE | pública (`AQ==`) | canal aberto repetido entre as duas cidades |
| 3 | mqtt | — | só no rádio de Floripa: exigido pelo downlink JSON do firmware |

### Tópicos MQTT

| Tópico | Quem publica | Conteúdo |
|---|---|---|
| `msh/itj/2/json/<canal>/!id` | gateway serial | JSON no mesmo formato do uplink do firmware |
| `msh/fln/2/json/<canal>/!id` | firmware do rádio FLN | uplink JSON |
| `msh/fln/2/json/mqtt/...` | ponte | `{"type":"sendtext",...}`: o rádio FLN transmite |
| `casa/mesh/grupo`, `casa/mesh/publico` | ponte | texto puro `nome: mensagem` para apps e Home Assistant |
| `casa/mesh/enviar[/publico\|/ponte]` | apps, HA | texto puro; o gateway transmite pelo rádio ITJ |
| `casa/mesh/enviar/fln/<canal>` | chat | texto puro; a ponte transmite pelo rádio FLN |

## Estrutura

```
firmware/    grava-ttgo.sh (TTGO v1.6.1) e cfg-heltec-v3.py (config por Python, com conferência)
gateway/     mesh-serial.py (rádio na USB <-> MQTT) e mesh-responde.py (responde "teste")
ponte/       mesh-ponte.py (liga as duas cidades, Telegram, texto puro)
chat/        mesh-chat.py + mesh-chat.html (PWA instalável no celular)
ferramentas/ mesh-vivos.py (portátil perto/longe) e energia-no.sh (reinicia o rádio pela tomada no HA)
systemd/     units dos quatro serviços
```

## Como usar

1. **Gravar os rádios**
   - TTGO v1.6.1: baixe o firmware oficial (alvo `tlora-v2-1-1_6`) em `~/meshtastic/fw/` e rode
     `firmware/grava-ttgo.sh "ITJ-Base-01" ITJ1`.
   - Heltec V3: grave com o esptool (veja as lições abaixo) e rode
     `PSK_PRIVADO=$(cat canal-privado.psk) firmware/cfg-heltec-v3.py /dev/ttyUSB0 "Portatil-01" PT01`.
2. **Configurar**: `cp mesh.env.example mesh.env` e preencha brokers, IDs dos nós e PSK.
3. **Instalar**:
   ```bash
   python3 -m venv venv && venv/bin/pip install -r requirements.txt
   sudo cp systemd/*.service /etc/systemd/system/   # ajuste caminhos e usuário
   sudo systemctl enable --now mesh-serial mesh-responde   # no gateway de Itajaí
   sudo systemctl enable --now mesh-ponte mesh-chat        # no servidor
   ```
4. **Rádio de Floripa**: Wi-Fi ligado, `mqtt.enabled=true`, `mqtt.root=msh/fln`, `json_enabled=true`, `encryption_enabled=false`,
   `lora.config_ok_to_mqtt=true`, uplink nos canais 0–2 e um canal 3 chamado `mqtt` com downlink.
5. **Testar**: mande "teste" no LongFast perto do rádio de Itajaí. A resposta automática traz SNR, RSSI e número de saltos.

## Lições aprendidas

- **A API TCP do ESP32 é frágil.** Com o firmware 2.7.x, cada conexão TCP que falhava derrubava o rádio por ~1,5 min, e um app conectado junto com o MQTT fazia o MQTT cair a cada ~20 s. Solução: **um único cliente por rádio**. Em Itajaí o rádio ficou na USB de um SBC e o `mesh-serial` é o dono exclusivo; em Floripa o envio passou a ser por **downlink JSON no broker**, sem abrir TCP.
- **Downlink JSON só funciona com um canal chamado `mqtt`** com downlink ligado, e o rádio não avisa se ignorou o pedido. Por isso a ponte só considera enviado quando vê o **eco** que o próprio rádio sobe depois de transmitir; sem eco, tenta de novo até 5 vezes.
- **A API TCP conecta em 1 s com `noNodes=True`.** O "timeout" que parecia defeito era o download da lista de nós.
- **Gravar config em transação.** Várias escritas seguidas sem `beginSettingsTransaction`/`commitSettingsTransaction` (ou sem reconectar entre elas) se perdiam quando o rádio reiniciava no meio.
- **`device-install.sh` do Heltec V3 (2.7.26) grava o LittleFS em cima da partição OTA.** Gravar direto: `esptool erase-flash` e `write-flash 0x0 firmware-heltec-v3-*.factory.bin 0x340000 mt-esp32s3-ota.bin 0x670000 littlefs-heltec-v3-*.bin`.
- **Mensagem só com número chega com `payload` inteiro**, sem `{"text": ...}`. Isso derrubava em silêncio a thread do paho-mqtt. Todo callback agora tem `try/except` com log.
- **Fila que insiste derruba o rádio.** Mensagem com mais de 15 min e 3 falhas seguidas vão para o descarte: tentar para sempre mantinha o rádio em ciclo de queda.
- **Fonte de alimentação importa.** Uma fonte USB ruim reiniciava o rádio a cada ~40 s. A posição também: no rack, mais baixo, o rádio não alcançava ninguém; na prateleira, falava com o repetidor da cidade com SNR de 4–9 dB.
- **Robôs conversam entre si.** O respondedor tem trava por remetente, trava global e ignora mensagens que contêm "automática", para não entrar em loop com outro respondedor da rede.
- **Traceroute serve de "ping" de rádio.** Montar o pacote cifrado (AES-CTR, nonce = id + remetente) e injetar pelo broker mede o RSSI de um portátil sem mandar texto a ninguém.

## Licença

MIT — veja [LICENSE](LICENSE).
