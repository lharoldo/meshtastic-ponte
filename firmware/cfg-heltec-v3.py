#!/usr/bin/env python3
"""cfg-heltec-v3.py — configura um Heltec WiFi LoRa 32 V3 recém-gravado com Meshtastic.

Uso: PSK_PRIVADO=<base64> cfg-heltec-v3.py /dev/ttyUSB0 <nome-longo> <nome-curto>

Aplica: região ANZ, LongFast, hop 3; canal 1 privado (PSK de 32 bytes) e canal 2
PONTE (aberto, chave padrão AQ==). No fim relê tudo do rádio e imprime.

Cada escrita é feita numa conexão nova com pausa depois: gravar várias coisas na
mesma sessão serial fazia o rádio reiniciar no meio e perder parte da config.
"""
import base64
import os
import sys
import time

import meshtastic.serial_interface as si
from meshtastic.protobuf import channel_pb2, config_pb2

PORTA, NOME, CURTO = sys.argv[1:4]
PRIVADO = os.environ.get('NOME_PRIVADO', 'PRIVADO')
psk = base64.b64decode(os.environ['PSK_PRIVADO'])
assert len(psk) == 32, 'PSK_PRIVADO precisa ter 32 bytes (base64 de 44 caracteres)'


def con():
    for _ in range(6):
        try:
            return si.SerialInterface(PORTA)
        except BaseException as e:
            print('reconectando', type(e).__name__)
            time.sleep(8)
    sys.exit('sem conexão com o rádio')


i = con(); n = i.localNode
lora = n.localConfig.lora
lora.use_preset = True
lora.region = config_pb2.Config.LoRaConfig.RegionCode.ANZ
lora.modem_preset = config_pb2.Config.LoRaConfig.ModemPreset.LONG_FAST
lora.hop_limit = 3
lora.tx_enabled = True
n.writeConfig('lora'); time.sleep(4); i.close(); time.sleep(20)   # mudar a região reinicia o rádio

i = con(); n = i.localNode
n.setOwner(NOME, CURTO); time.sleep(4); i.close(); time.sleep(15)

for idx, nome, chave in ((1, PRIVADO, psk), (2, 'PONTE', b'\x01')):
    i = con(); n = i.localNode; c = n.channels[idx]
    c.role = channel_pb2.Channel.Role.SECONDARY
    c.settings.name = nome
    c.settings.psk = chave
    n.writeChannel(idx); time.sleep(5); i.close(); time.sleep(5)

# conferência
i = con(); n = i.localNode; lora = n.localConfig.lora
print('DONO', i.getLongName(), i.getShortName(), '!%08x' % i.myInfo.my_node_num)
print('LORA região', config_pb2.Config.LoRaConfig.RegionCode.Name(lora.region), 'preset', lora.modem_preset,
      'hop', lora.hop_limit, 'tx', lora.tx_enabled)
for c in n.channels[:4]:
    ok = 'psk ok' if (c.index != 1 or c.settings.psk == psk) else 'PSK ERRADA'
    print('CANAL', c.index, channel_pb2.Channel.Role.Name(c.role), c.settings.name or '(LongFast)', ok, len(c.settings.psk))
print('BT', n.localConfig.bluetooth.enabled, '| wifi', n.localConfig.network.wifi_enabled,
      '| mqtt', n.moduleConfig.mqtt.enabled)
i.close()
