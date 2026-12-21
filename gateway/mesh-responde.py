#!/usr/bin/env python3
"""mesh-responde — respondedor automático de "teste" na rede aberta (LongFast).

Lê o que o gateway publica em <RAIZ_ITJ>/2/json/LongFast/#. Se alguém manda
"teste", "test" ou "ping" para todos, responde no LongFast com o sinal recebido:
  "Mensagem automática: teste recebido em <LOCAL> (SNR x dB, RSSI y, n salto(s))"

Ajuda quem está montando um nó a saber se está sendo ouvido.
Travas: 1 resposta por remetente a cada 5 min, no máximo 1 por minuto no total,
nunca responde aos nós próprios nem a mensagens "automáticas" (evita loop entre
robôs) e só responde a mensagens para todos (broadcast).
"""
import json
import os
import re
import time

import paho.mqtt.client as mqtt

LOCAL = os.environ.get('LOCAL_RESPOSTA', 'Itajaí')
RAIZ = os.environ.get('RAIZ_ITJ', 'msh/itj')
PREFIXO = os.environ.get('PREFIXO', 'casa/mesh')
NOSSOS = {int(os.environ[k].lstrip('!'), 16) for k in ('NO_ITJ', 'NO_FLN') if os.environ.get(k)}
GATILHO = re.compile(r'\b(teste?s?|test|ping)\b', re.I)
POR_REMETENTE, GLOBAL = 300, 60  # segundos

ultimo, vistos = {}, {}
ultimo_global = 0


def on_msg(cl, userdata, msg):
    global ultimo_global
    try:
        j = json.loads(msg.payload)
    except Exception:
        return
    if j.get('type') != 'text':
        return
    fr = j.get('from')
    p = j.get('payload')
    txt = (p.get('text') if isinstance(p, dict) else str(p or '')).strip()
    if not isinstance(fr, int) or fr in NOSSOS or not txt:
        return
    if j.get('to') not in (None, 0xffffffff):
        return
    if 'automátic' in txt.lower() or 'automatic' in txt.lower() or not GATILHO.search(txt):
        return
    mid, agora = j.get('id'), time.time()
    if mid in vistos:
        return
    vistos[mid] = agora
    for k in [k for k, t in vistos.items() if agora - t > 3600]:
        vistos.pop(k)
    if agora - ultimo.get(fr, 0) < POR_REMETENTE or agora - ultimo_global < GLOBAL:
        print('ignorado (trava):', hex(fr), txt, flush=True)
        return
    ultimo[fr] = ultimo_global = agora
    s = []
    if j.get('snr') is not None:
        s.append(f"SNR {j['snr']} dB")
    if j.get('rssi') is not None:
        s.append(f"RSSI {j['rssi']}")
    hs, hl = j.get('hop_start'), j.get('hop_limit')
    if hs is not None and hl is not None:
        s.append('direto' if hs == hl else f'{hs - hl} salto(s)')
    resp = f'Mensagem automática: teste recebido em {LOCAL}' + (f" ({', '.join(s)})" if s else '')
    cl.publish(f'{PREFIXO}/enviar/publico', resp[:200], qos=1)
    print('respondido', '!%08x' % fr, '|', txt, '→', resp, flush=True)


def on_conn(cl, userdata, flags, rc, props=None):
    cl.subscribe(f'{RAIZ}/2/json/LongFast/#')
    print('mqtt ok', flush=True)


cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='mesh-responde')
cli.username_pw_set(os.environ.get('MQTT_ITJ_USER', 'meshtastic'), os.environ['MQTT_ITJ_PASS'])
cli.on_message = on_msg
cli.on_connect = on_conn
cli.connect(os.environ.get('MQTT_LOCAL', '127.0.0.1'), 1883, 60)
cli.loop_forever()
