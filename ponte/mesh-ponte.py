#!/usr/bin/env python3
"""mesh-ponte — liga as redes Meshtastic de duas cidades pelo MQTT e avisa no Telegram.

Escuta os dois brokers:
  ITJ: <RAIZ_ITJ>/2/json/#   (publicado pelo gateway serial, gateway/mesh-serial.py)
  FLN: <RAIZ_FLN>/2/json/#   (uplink JSON do próprio firmware do rádio de Floripa)

Para cada mensagem de texto:
  - avisa no Telegram (opcional) com cidade, canal e remetente;
  - republica em texto puro em <PREFIXO>/grupo (canal privado) ou <PREFIXO>/publico;
  - no canal aberto PONTE, repete o texto na outra cidade como "[ITJ] nome: texto".

Envio pelo rádio de Floripa SEM a API TCP (que travava o ESP32): publica um JSON
"sendtext" no tópico de descida do firmware (<RAIZ_FLN>/2/json/mqtt/...). O rádio
precisa ter um canal chamado "mqtt" com downlink ligado. A prova de envio é o eco
que o próprio rádio sobe depois de transmitir; sem eco, tenta de novo (5 vezes).

Anti-loop: textos que já começam com [ITJ]/[FLN] nunca são repetidos, e cada
texto repassado fica 3 min numa lista de "já enviado".
"""
import json
import os
import queue
import threading
import time
import urllib.parse
import urllib.request

import paho.mqtt.client as mqtt

E = os.environ
RAIZ_ITJ, RAIZ_FLN = E.get('RAIZ_ITJ', 'msh/itj'), E.get('RAIZ_FLN', 'msh/fln')
PREFIXO = E.get('PREFIXO', 'casa/mesh')
PRIVADO = E.get('NOME_PRIVADO', 'PRIVADO')
NO_FLN = int(E['NO_FLN'].lstrip('!'), 16)
NOSSOS = {int(E[k].lstrip('!'), 16) for k in ('NO_ITJ', 'NO_FLN') if E.get(k)}
CANAIS_FLN = {0: 'LongFast', 1: PRIVADO, 2: 'PONTE'}
ARQ_NOMES = os.path.expanduser(E.get('ARQ_NOMES', '~/.local/state/mesh/nomes.json'))
os.makedirs(os.path.dirname(ARQ_NOMES), exist_ok=True)

nomes = json.load(open(ARQ_NOMES)) if os.path.exists(ARQ_NOMES) else {}
vistos = {}         # id da mensagem -> hora (dedup: o mesmo pacote chega por mais de um caminho)
repassados = {}     # texto repassado -> hora (anti-duplicata, 3 min)
fila_fln = queue.Queue()
eco_fln = {}        # 'espera' -> (canal, texto normalizado, evento) do envio em andamento


def tg(txt):
    if not E.get('TG_TOKEN'):
        return
    d = urllib.parse.urlencode({'chat_id': E['TG_CHAT'], 'text': txt}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{E['TG_TOKEN']}/sendMessage", d, timeout=15)
    except Exception as e:
        print('telegram erro', e, flush=True)


def texto(j):
    # Mensagem só com número ("3") chega com payload inteiro, sem {"text": ...}.
    # Sem este cuidado a thread do MQTT morria em silêncio.
    p = j.get('payload')
    if isinstance(p, dict) and 'text' in p:
        return str(p['text'])
    return '' if p is None else p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)


def so_letras(t):
    return ''.join(c for c in t if c.isascii() and c.isalnum())


def ja_repassado(rep):
    agora = time.time()
    for k in [k for k, v in repassados.items() if agora - v > 180]:
        repassados.pop(k)
    if rep in repassados:
        return True
    repassados[rep] = agora
    return False


def envia_fln():
    """Fila de envio pelo rádio de Floripa, via broker (downlink JSON), com confirmação por eco."""
    while True:
        t = fila_fln.get()
        ch = 2
        if isinstance(t, tuple):
            t, ch = t
        t = t.encode()[:200].decode('utf8', 'ignore')  # o limite do rádio é em bytes
        eco = threading.Event()
        eco_fln['espera'] = (CANAIS_FLN[ch], so_letras(t), eco)
        corpo = json.dumps({'from': NO_FLN, 'to': 0xffffffff, 'channel': ch, 'type': 'sendtext', 'payload': t},
                           ensure_ascii=False)
        for tent, pausa in enumerate((0, 30, 60, 90, 120), 1):
            if eco.wait(pausa):
                break
            c_fln.publish(f'{RAIZ_FLN}/2/json/mqtt/ponte', corpo, qos=1)
            if eco.wait(30):
                break
            print(f'FLN sem eco (tentativa {tent}/5): {t}', flush=True)
        eco_fln.pop('espera', None)
        if eco.is_set():
            print(f'→ FLN canal {ch} (eco ok):', t, flush=True)
        else:
            print('❌ FLN desisti:', t, flush=True)
            tg(f'❌ FLN · {CANAIS_FLN[ch]} · o rádio não confirmou o envio\n{t}')
        time.sleep(5)  # espaço entre transmissões


def _on_msg(cl, userdata, msg):
    # Pedido de envio pelo rádio de Floripa (vem do mesh-chat): <PREFIXO>/enviar/fln/<canal>
    if msg.topic.startswith(f'{PREFIXO}/enviar/fln/'):
        t = msg.payload.decode('utf8', 'replace').strip()[:200]
        try:
            ch = int(msg.topic.rsplit('/', 1)[1])
        except ValueError:
            return
        if t and ch in CANAIS_FLN:
            fila_fln.put((t, ch))
            print(f'chat → FLN canal {ch}:', t, flush=True)
        if t and ch == 2 and not t.startswith(('[ITJ]', '[FLN]')):
            rep = f'[FLN] {t}'[:200]
            if not ja_repassado(rep):
                c_itj.publish(f'{PREFIXO}/enviar/ponte', rep, qos=1)
        return

    try:
        j = json.loads(msg.payload)
    except Exception:
        return
    fr = j.get('from')
    nid = '!%08x' % fr if isinstance(fr, int) else str(fr)

    if j.get('type') == 'nodeinfo':  # aprende os nomes dos nós para mostrar no aviso
        p = j.get('payload', {})
        n = p.get('longname') or p.get('shortname')
        if n and nomes.get(nid) != n:
            nomes[nid] = n
            json.dump(nomes, open(ARQ_NOMES, 'w'))
        return
    if j.get('type') != 'text':
        return
    mid = j.get('id')
    if mid in vistos:
        return
    vistos[mid] = time.time()
    for k in [k for k, t in vistos.items() if time.time() - t > 3600]:
        vistos.pop(k)

    partes = msg.topic.split('/')
    canal = partes[4] if len(partes) > 4 else '?'
    cidade = 'FLN' if msg.topic.startswith(RAIZ_FLN + '/') else 'ITJ'
    txt = texto(j)

    esp = eco_fln.get('espera')
    if esp and cidade == 'FLN' and fr == NO_FLN and esp[0] == canal and esp[1] == so_letras(txt):
        esp[2].set()  # eco do envio em andamento

    quem = nomes.get(nid, nid)
    etiqueta = '🏠 ' + canal if canal == PRIVADO else '🌐 ' + canal
    saltos = j.get('hops_away')
    extra = f' · {saltos} salto(s)' if saltos not in (None, 0) else ''
    tg(f'📻 {cidade} · {etiqueta} · {quem}{extra}\n{txt}')
    c_itj.publish(f'{PREFIXO}/grupo' if canal == PRIVADO else f'{PREFIXO}/publico', f'{quem}: {txt}')
    print(cidade, canal, quem, txt, flush=True)

    # Canal PONTE: o que uma cidade ouve é repetido na outra.
    # Anti-eco pelo PREFIXO: o que a ponte repassou começa com [ITJ]/[FLN].
    if canal == 'PONTE' and txt and not txt.startswith(('[ITJ]', '[FLN]')):
        rep = f'[{cidade}] {quem}: {txt}'[:200]
        if ja_repassado(rep):
            return
        if cidade == 'ITJ':
            fila_fln.put(rep)
        else:
            c_itj.publish(f'{PREFIXO}/enviar/ponte', rep, qos=1)
            print('PONTE → ITJ:', rep, flush=True)


trava = threading.Lock()


def on_msg(cl, userdata, msg):
    # Uma exceção aqui mataria a thread do paho sem aviso: registra e segue.
    with trava:
        try:
            _on_msg(cl, userdata, msg)
        except Exception as e:
            print('mensagem ignorada:', repr(e), msg.topic, msg.payload[:200], flush=True)


def conecta(cid, host, user, pw, topicos):
    def on_conn(cl, userdata, flags, rc, props=None):
        print('conectado', host, rc, flush=True)
        for tp in topicos:
            cl.subscribe(tp)
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
    c.username_pw_set(user, pw)
    c.on_message = on_msg
    c.on_connect = on_conn
    c.reconnect_delay_set(5, 120)
    c.connect_async(host, 1883, 60)
    c.loop_start()
    return c


c_itj = conecta('mesh-ponte-itj', E['MQTT_ITJ_HOST'], E.get('MQTT_ITJ_USER', 'meshtastic'), E['MQTT_ITJ_PASS'],
                [f'{RAIZ_ITJ}/2/json/#'])
c_fln = conecta('mesh-ponte-fln', E['MQTT_FLN_HOST'], E.get('MQTT_FLN_USER', 'meshtastic'), E['MQTT_FLN_PASS'],
                [f'{RAIZ_FLN}/2/json/#', f'{PREFIXO}/enviar/fln/#'])
threading.Thread(target=envia_fln, daemon=True).start()
while True:
    time.sleep(3600)
