#!/usr/bin/env python3
"""mesh-serial — gateway entre um rádio Meshtastic na USB e o broker MQTT.

Este serviço é o ÚNICO cliente do rádio. Ele substitui o Wi-Fi/MQTT do próprio
firmware, que no ESP32 travava a cada conexão na API TCP.

  rádio -> MQTT : texto e nodeinfo recebidos viram JSON em
                  <RAIZ_ITJ>/2/json/<canal>/!<id-do-rádio>
                  (mesmo formato do uplink JSON do firmware; quem já lia o
                  uplink não precisa mudar nada). DM cifrada = canal "PKI".
  MQTT -> rádio : <PREFIXO>/enviar          -> canal 1 (privado)
                  <PREFIXO>/enviar/publico  -> canal 0 (LongFast)
                  <PREFIXO>/enviar/ponte    -> canal 2 (PONTE, aberto)

Se a porta serial cair, o processo sai e o systemd religa.
"""
import json
import os
import queue
import time

import meshtastic.serial_interface as si
import paho.mqtt.client as mqtt
from pubsub import pub

PORTA = os.environ.get('PORTA_SERIAL', '/dev/ttyACM0')
RAIZ = os.environ.get('RAIZ_ITJ', 'msh/itj')
PREFIXO = os.environ.get('PREFIXO', 'casa/mesh')
NOME_PRIVADO = os.environ.get('NOME_PRIVADO', 'PRIVADO')

CANAIS = {0: 'LongFast', 1: NOME_PRIVADO, 2: 'PONTE'}
ENVIO = {f'{PREFIXO}/enviar': 1, f'{PREFIXO}/enviar/publico': 0, f'{PREFIXO}/enviar/ponte': 2}
fila = queue.Queue()
EU = 0  # preenchido depois de abrir a serial


def publica(canal, j):
    cli.publish(f'{RAIZ}/2/json/{canal}/!{EU:08x}', json.dumps(j, ensure_ascii=False), qos=1)


def recebido(packet, interface):
    d = packet.get('decoded') or {}
    porta = d.get('portnum')
    print('rx', porta or 'cifrado', '!%08x' % (packet.get('from') or 0), 'snr', packet.get('rxSnr'), flush=True)
    j = {'from': packet.get('from'), 'to': packet.get('to'), 'id': packet.get('id'),
         'channel': packet.get('channel', 0), 'sender': f'!{EU:08x}', 'timestamp': int(time.time())}
    for origem, destino in (('rxSnr', 'snr'), ('rxRssi', 'rssi'), ('hopStart', 'hop_start'), ('hopLimit', 'hop_limit')):
        if packet.get(origem) is not None:
            j[destino] = packet[origem]
    if 'hop_start' in j and 'hop_limit' in j:
        j['hops_away'] = j['hop_start'] - j['hop_limit']
    if porta == 'TEXT_MESSAGE_APP':
        j['type'] = 'text'
        j['payload'] = {'text': d.get('text', '')}
    elif porta == 'NODEINFO_APP':
        u = d.get('user') or {}
        j['type'] = 'nodeinfo'
        j['payload'] = {'id': u.get('id'), 'longname': u.get('longName'), 'shortname': u.get('shortName')}
    else:
        return
    canal = 'PKI' if packet.get('pkiEncrypted') else CANAIS.get(j['channel'], str(j['channel']))
    publica(canal, j)
    if j['type'] == 'text':
        print('recebido', canal, '!%08x' % (j['from'] or 0), j['payload']['text'], flush=True)


def caiu(interface, topic=pub.AUTO_TOPIC):
    print('porta serial caiu — saindo para o systemd religar', flush=True)
    os._exit(1)


def on_msg(cl, userdata, msg):
    t = msg.payload.decode('utf8', 'replace').strip()[:200]
    canal = ENVIO.get(msg.topic)
    if t and canal is not None:
        fila.put((t, canal))
        print(f'na fila (canal {canal}):', t, flush=True)


def on_conn(cl, userdata, flags, rc, props=None):
    for t in ENVIO:
        cl.subscribe(t, qos=1)
    print('mqtt ok', flush=True)


cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='mesh-serial')
cli.username_pw_set(os.environ.get('MQTT_ITJ_USER', 'meshtastic'), os.environ['MQTT_ITJ_PASS'])
cli.on_message = on_msg
cli.on_connect = on_conn
# o gateway roda na mesma máquina do broker local; ajuste MQTT_LOCAL se não for o caso
cli.connect_async(os.environ.get('MQTT_LOCAL', '127.0.0.1'), 1883, 60)
cli.loop_start()

pub.subscribe(recebido, 'meshtastic.receive')
pub.subscribe(caiu, 'meshtastic.connection.lost')
iface = si.SerialInterface(PORTA)
EU = iface.myInfo.my_node_num
print('rádio ok:', iface.getLongName(), f'!{EU:08x}', flush=True)

while True:
    t, canal = fila.get()
    try:
        p = iface.sendText(t, channelIndex=canal)
        print(f'enviado (canal {canal}):', t, flush=True)
        # o rádio não devolve pela serial o que ele mesmo enviou: publica o eco para a ponte e o chat
        publica(CANAIS[canal], {'from': EU, 'to': 0xffffffff, 'id': getattr(p, 'id', None), 'channel': canal,
                                'sender': f'!{EU:08x}', 'timestamp': int(time.time()), 'type': 'text',
                                'payload': {'text': t}})
    except Exception as e:
        print('erro ao enviar, saindo:', e, flush=True)
        os._exit(1)
    time.sleep(3)  # espaço entre transmissões (duty cycle e fila do firmware)
