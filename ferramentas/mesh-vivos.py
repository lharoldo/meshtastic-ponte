#!/usr/bin/env python3
"""mesh-vivos — os rádios portáteis estão no ar? Perto ou longe da antena de casa?

  mesh-vivos.py                 consulta todos os portáteis na hora
  mesh-vivos.py portatil-1      só um
  mesh-vivos.py --vigia NOME    modo cron: atualiza sensor no Home Assistant e avisa
                                no Telegram quando sai de perto (2 rodadas) ou volta

Como funciona: monta um TRACEROUTE cifrado no canal privado e publica no tópico de
descida (downlink) do rádio de casa no broker. O rádio de casa transmite no ar, o
portátil responde, e o uplink cifrado do rádio de casa traz o RSSI/SNR medidos.
Não usa a API TCP do rádio (que travava o ESP32) nem manda texto para ninguém.

O pedido sai "em nome" do outro nó próprio (NO_ITJ): pacote com from == o próprio
rádio de casa seria ignorado por ele.
Sem resposta = NÃO SEI (fora de alcance, desligado ou sem bateria).
Os limites de RSSI são empíricos: calibre com o medidas.csv gerado em cada consulta.
"""
import base64
import json
import os
import secrets
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request

import paho.mqtt.client as mqtt
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from meshtastic.protobuf import mesh_pb2, mqtt_pb2, portnums_pb2

E = os.environ
PERTO, SAIU = -88, -95          # dBm: entra em "perto" com >= PERTO; só deixa de ser perto abaixo de SAIU (histerese)
ESTADO = os.path.expanduser(E.get('DIR_ESTADO', '~/.local/state/mesh-vivos')) + '/'
os.makedirs(ESTADO, exist_ok=True)
hexid = lambda s: int(s.strip().lstrip('!'), 16)
ORIGEM = hexid(E['NO_ITJ'])     # remetente do pedido
CASA = hexid(E['NO_FLN'])       # rádio de casa (gateway que transmite e mede)
ALVO = {k: hexid(v) for k, v in (p.split('=') for p in E['PORTATEIS'].split(','))}
NOME = {v: k for k, v in ALVO.items()}
RAIZ = E.get('RAIZ_FLN', 'msh/fln')
CANAL = E.get('NOME_PRIVADO', 'PRIVADO')
psk = base64.b64decode(E['PSK_PRIVADO'])
HASH = 0
for b in CANAL.encode() + psk:  # "channel hash" do Meshtastic = XOR do nome com XOR da chave
    HASH ^= b
ouvi = {}


def on_msg(cl, userdata, x):
    env = mqtt_pb2.ServiceEnvelope()
    try:
        env.ParseFromString(x.payload)
    except Exception:
        return
    p = env.packet
    f = getattr(p, 'from')
    # só vale o que o rádio de casa ouviu DIRETO pelo ar (não o que veio pelo MQTT)
    if f in NOME and not x.retain and env.gateway_id == '!%08x' % CASA and p.rx_rssi and not p.via_mqtt:
        ouvi[f] = {'rssi': p.rx_rssi, 'snr': p.rx_snr, 'saltos': max(0, p.hop_start - p.hop_limit)}


def conecta():
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='mesh-vivos-%d' % os.getpid())
    c.username_pw_set(E.get('MQTT_FLN_USER', 'meshtastic'), E['MQTT_FLN_PASS'])
    c.on_message = on_msg
    c.connect(E['MQTT_FLN_HOST'])
    c.subscribe(f'{RAIZ}/2/e/#')
    c.loop_start()
    time.sleep(2)
    return c


def pede(c, dest, saltos, espera):
    pid = secrets.randbits(32) | 1
    ouvi.pop(dest, None)
    d = mesh_pb2.Data(portnum=portnums_pb2.TRACEROUTE_APP, payload=mesh_pb2.RouteDiscovery().SerializeToString(),
                      want_response=True, bitfield=1)
    # AES-CTR com nonce = id do pacote (64 bits) + remetente (32 bits) + zeros, como no firmware
    k = Cipher(algorithms.AES(psk), modes.CTR(struct.pack('<QII', pid, ORIGEM, 0))).encryptor()
    p = mesh_pb2.MeshPacket(to=dest, id=pid, channel=HASH, hop_limit=saltos, hop_start=saltos,
                            encrypted=k.update(d.SerializeToString()))
    setattr(p, 'from', ORIGEM)
    gw = '!%08x' % ORIGEM
    env = mqtt_pb2.ServiceEnvelope(packet=p, channel_id=CANAL, gateway_id=gw)
    c.publish(f'{RAIZ}/2/e/{CANAL}/{gw}', env.SerializeToString(), qos=1)
    fim = time.time() + espera
    while time.time() < fim and dest not in ouvi:
        time.sleep(.3)
    return ouvi.get(dest)


def classe(r, antes=None):
    if not r:
        return 'sem resposta'
    if r['saltos'] > 0:
        return 'longe'
    return 'perto' if r['rssi'] >= (SAIU if antes == 'perto' else PERTO) else 'na região'


def mede(c, dest, plano):
    r = None
    for saltos, espera in plano:
        r = pede(c, dest, saltos, espera)
        if r:
            break
    with open(ESTADO + 'medidas.csv', 'a') as f:
        f.write('%s,%s,%s\n' % (time.strftime('%F %T'), NOME[dest],
                                '%(rssi)d,%(snr)s,%(saltos)d' % r if r else ',,'))
    return r


def casa_na_rede():
    ip = E.get('IP_NO_FLN')
    return not ip or subprocess.run(['ping', '-c3', '-W2', ip], stdout=subprocess.DEVNULL).returncode == 0


def tg(t):
    if E.get('TG_TOKEN'):
        urllib.request.urlopen(f"https://api.telegram.org/bot{E['TG_TOKEN']}/sendMessage",
                               urllib.parse.urlencode({'chat_id': E['TG_CHAT'], 'text': t}).encode(), timeout=15)


def ha(nome, est, r):
    if not E.get('HA_TOKEN'):
        return
    ent = 'sensor.mesh_%s_distancia' % nome.replace('-', '_')
    attrs = {'friendly_name': f'{nome} distância', 'icon': 'mdi:radio-handheld',
             'medido_em': time.strftime('%d/%m %H:%M'), **(r or {})}
    q = urllib.request.Request(f"{E['HA_URL']}/api/states/{ent}", json.dumps({'state': est, 'attributes': attrs}).encode(),
                               {'Authorization': 'Bearer ' + E['HA_TOKEN'], 'Content-Type': 'application/json'})
    urllib.request.urlopen(q, timeout=10)


def vigia(nome):
    if not casa_na_rede():
        return print('rádio de casa fora da rede: não dá para julgar')
    arq = ESTADO + nome + '.json'
    s = json.load(open(arq)) if os.path.exists(arq) else {}
    antes = s.get('estado')
    c = conecta()
    r = mede(c, ALVO[nome], [(1, 15), (1, 15)])
    c.loop_stop()
    agora = classe(r, antes)
    try:
        ha(nome, agora, r)
    except Exception as e:
        print('HA:', e)
    perto = agora == 'perto'
    aviso = None
    if antes is None:
        s = {'estado': 'perto' if perto else 'fora', 'n': 0}
    elif perto:
        if antes != 'perto':
            aviso = '✅ [%s] de volta: perto da antena de casa (sinal %d dBm).' % (nome, r['rssi'])
        s = {'estado': 'perto', 'n': 0}
    elif antes == 'perto':
        s['n'] = s.get('n', 0) + 1  # 2 rodadas seguidas antes de avisar (evita alarme por um pacote perdido)
        if s['n'] >= 2:
            aviso = ('ℹ️ [%s] saiu de perto de casa, mas ainda responde (sinal %d dBm).' % (nome, r['rssi'])) if r \
                else '⚠️ [%s] parou de responder há 2 consultas: fora de alcance, desligado ou sem bateria.' % nome
            s = {'estado': 'fora', 'n': 0}
    print(time.strftime('%F %T'), agora, r, s, aviso or '')
    if aviso:
        tg(aviso)  # se o envio falhar, levanta exceção e o estado não é gravado: tenta na próxima rodada
    json.dump(s, open(arq, 'w'))


def consulta(quem):
    if not casa_na_rede():
        sys.exit('❌ rádio de casa fora da rede: não dá para consultar')
    c = conecta()
    for n in quem:
        r = mede(c, ALVO[n], [(1, 12), (1, 12), (3, 30)])  # 2 tentativas diretas e 1 aceitando repetidores
        if r:
            print('✅ %s: %s (sinal %d dBm, SNR %s, %d rádio(s) no caminho)' % (n, classe(r).upper(), r['rssi'], r['snr'], r['saltos']))
        else:
            print('⚠️ %s: SEM RESPOSTA em 3 pedidos (fora de alcance, desligado ou sem bateria)' % n)
    c.loop_stop()


if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) == 2 and a[0] == '--vigia' and a[1] in ALVO:
        vigia(a[1])
    elif all(x in ALVO for x in a):
        consulta(a or list(ALVO))
    else:
        sys.exit('uso: mesh-vivos.py [nome ...] | --vigia nome')
