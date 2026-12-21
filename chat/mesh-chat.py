#!/usr/bin/env python3
"""mesh-chat — app web (PWA) para ler e enviar mensagens Meshtastic pelo MQTT.

Abre em http://<servidor>:8096 e pode ser instalado na tela inicial do celular.
  Lê:    <RAIZ_ITJ>/2/json/# e <RAIZ_FLN>/2/json/#  -> histórico (últimas 400)
  Envia: rádio ITJ -> <PREFIXO>/enviar[/publico|/ponte]   (gateway/mesh-serial.py)
         rádio FLN -> <PREFIXO>/enviar/fln/<canal>        (ponte/mesh-ponte.py)
Sem dependências além de paho-mqtt: servidor HTTP da biblioteca padrão.
Não tem autenticação: deixe só na rede local/VPN.
"""
import collections
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paho.mqtt.client as mqtt

E = os.environ
RAIZ_ITJ, RAIZ_FLN = E.get('RAIZ_ITJ', 'msh/itj'), E.get('RAIZ_FLN', 'msh/fln')
PREFIXO = E.get('PREFIXO', 'casa/mesh')
PRIVADO = E.get('NOME_PRIVADO', 'PRIVADO')
PORTA_HTTP = int(E.get('PORTA_HTTP', '8096'))
ESTADO = os.path.expanduser(E.get('DIR_ESTADO', '~/.local/state/mesh-chat'))
os.makedirs(ESTADO, exist_ok=True)
HIST_F = ESTADO + '/hist.json'
ARQ_NOMES = os.path.expanduser(E.get('ARQ_NOMES', '~/.local/state/mesh/nomes.json'))

CANAIS = {0: 'LongFast', 1: PRIVADO, 2: 'PONTE'}
TOP_ITJ = {0: f'{PREFIXO}/enviar/publico', 1: f'{PREFIXO}/enviar', 2: f'{PREFIXO}/enviar/ponte'}
NOSSOS = {int(E[k].lstrip('!'), 16): k[3:] for k in ('NO_ITJ', 'NO_FLN') if E.get(k)}
hist = collections.deque(json.load(open(HIST_F)) if os.path.exists(HIST_F) else [], maxlen=400)
vistos = set()
trava = threading.Lock()


def nomes():
    try:
        return json.load(open(ARQ_NOMES))
    except Exception:
        return {}


def guarda(item):
    with trava:
        hist.append(item)
        json.dump(list(hist), open(HIST_F, 'w'), ensure_ascii=False)


def texto(j):
    # payload pode vir inteiro quando a mensagem é só um número
    p = j.get('payload')
    if isinstance(p, dict) and 'text' in p:
        return str(p['text'])
    return '' if p is None else p if isinstance(p, str) else json.dumps(p, ensure_ascii=False)


def on_msg(cidade, msg):
    try:
        j = json.loads(msg.payload)
    except Exception:
        return
    if j.get('type') != 'text':
        return
    chave = (cidade, j.get('id'))
    if chave in vistos:
        return
    vistos.add(chave)
    fr = j.get('from')
    nid = '!%08x' % fr if isinstance(fr, int) else str(fr)
    partes = msg.topic.split('/')
    canal = partes[4] if len(partes) > 4 else '?'
    guarda({'t': int(time.time()), 'cidade': cidade, 'canal': canal, 'de': nomes().get(nid, NOSSOS.get(fr, nid)),
            'nosso': fr in NOSSOS, 'txt': texto(j), 'snr': j.get('snr'), 'saltos': j.get('hops_away')})


def cliente(cid, host, user, pw, topico, cidade):
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
    c.username_pw_set(user, pw)
    c.on_connect = lambda cl, u, f, rc, p=None: cl.subscribe(topico)

    def seguro(cl, u, msg):
        try:
            on_msg(cidade, msg)
        except Exception as e:
            print('mensagem ignorada:', repr(e), msg.topic, msg.payload[:200], flush=True)
    c.on_message = seguro
    c.reconnect_delay_set(5, 120)
    c.connect_async(host, 1883, 60)
    c.loop_start()
    return c


c_itj = cliente('mesh-chat-itj', E['MQTT_ITJ_HOST'], E.get('MQTT_ITJ_USER', 'meshtastic'), E['MQTT_ITJ_PASS'],
                f'{RAIZ_ITJ}/2/json/#', 'ITJ')
c_fln = cliente('mesh-chat-fln', E['MQTT_FLN_HOST'], E.get('MQTT_FLN_USER', 'meshtastic'), E['MQTT_FLN_PASS'],
                f'{RAIZ_FLN}/2/json/#', 'FLN')


def envia(cidade, canal, txt):
    txt = txt.strip()[:200]
    if not txt or canal not in CANAIS or cidade not in ('ITJ', 'FLN'):
        return 'pedido inválido'
    if cidade == 'ITJ':
        r = c_itj.publish(TOP_ITJ[canal], txt, qos=1)
    else:
        r = c_fln.publish(f'{PREFIXO}/enviar/fln/{canal}', txt, qos=1)
    if r.rc != 0:
        return f'MQTT recusou (rc={r.rc})'
    guarda({'t': int(time.time()), 'cidade': cidade, 'canal': CANAIS[canal], 'de': 'eu (app)', 'nosso': True,
            'txt': txt, 'enviado': True})
    return ''


_D = os.path.dirname(os.path.realpath(__file__))
PAGINA = open(os.path.join(_D, 'mesh-chat.html'), encoding='utf8').read().replace('__PRIVADO__', PRIVADO)
PNG = {n: open(os.path.join(_D, f'mesh-chat-{n}.png'), 'rb').read() for n in (192, 512)
       if os.path.exists(os.path.join(_D, f'mesh-chat-{n}.png'))}
MANIFEST = json.dumps({
    'name': 'Mesh Chat', 'short_name': 'MeshChat', 'start_url': '/', 'display': 'standalone',
    'background_color': '#111827', 'theme_color': '#111827', 'id': '/', 'scope': '/', 'orientation': 'any',
    'icons': [{'src': '/icon-192.png', 'sizes': '192x192', 'type': 'image/png', 'purpose': 'any'},
              {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'any'},
              {'src': '/icon-512.png', 'sizes': '512x512', 'type': 'image/png', 'purpose': 'maskable'},
              {'src': '/icon.svg', 'sizes': 'any', 'type': 'image/svg+xml'}]})
# service worker mínimo: só existe para o navegador oferecer "instalar app"
SW = ("self.addEventListener('install',e=>self.skipWaiting());"
      "self.addEventListener('activate',e=>self.clients.claim());self.addEventListener('fetch',e=>{});")
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><rect width="96" height="96" rx="20" fill="#16a34a"/>'
        '<path d="M20 60a28 28 0 0 1 56 0M32 60a16 16 0 0 1 32 0" stroke="#fff" stroke-width="7" fill="none" '
        'stroke-linecap="round"/><circle cx="48" cy="62" r="7" fill="#fff"/></svg>')


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _out(self, code, body, tipo):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', tipo)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path == '/':
            self._out(200, PAGINA, 'text/html; charset=utf-8')
        elif self.path.startswith('/msgs'):
            with trava:
                self._out(200, json.dumps(list(hist)[-150:], ensure_ascii=False), 'application/json')
        elif self.path == '/manifest.json':
            self._out(200, MANIFEST, 'application/manifest+json')
        elif self.path == '/icon.svg':
            self._out(200, ICON, 'image/svg+xml')
        elif self.path in ('/icon-192.png', '/icon-512.png') and int(self.path[6:9]) in PNG:
            self._out(200, PNG[int(self.path[6:9])], 'image/png')
        elif self.path == '/sw.js':
            self._out(200, SW, 'application/javascript')
        else:
            self._out(404, 'não achei', 'text/plain')

    def do_POST(self):
        if self.path != '/enviar':
            return self._out(404, 'não achei', 'text/plain')
        try:
            d = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
            erro = envia(d.get('cidade'), int(d.get('canal')), d.get('txt', ''))
        except Exception as e:
            erro = f'erro: {e}'
        self._out(400 if erro else 200, json.dumps({'erro': erro}, ensure_ascii=False), 'application/json')


# POST /enviar transmite no rádio sem autenticação: por padrão só localhost; para a LAN,
# defina HOST_HTTP=0.0.0.0 e ponha atrás de um proxy com senha.
ThreadingHTTPServer((E.get('HOST_HTTP', '127.0.0.1'), PORTA_HTTP), Handler).serve_forever()
