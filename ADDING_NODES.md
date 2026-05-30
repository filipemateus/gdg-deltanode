# Adicionando Novos Nós Sensores — Delta Node

Este guia mostra três formas de adicionar um novo ponto de monitoramento ao mapa.
Escolha a que faz mais sentido para o seu momento:

| Método | Quando usar |
|--------|-------------|
| [Wizard (UI)](#método-1--wizard-pelo-mapa) | Demo ao vivo, mais rápido |
| [API direta](#método-2--post-direto-na-api) | Integração, scripts, Postman |
| [Código-fonte](#método-3--editando-o-código-fonte) | Entender a arquitetura fundo |

---

## Antes de começar — como escolher um ponto

Todo nó precisa de **coordenadas geográficas** (latitude e longitude).

**Usando o Google Maps:**
1. Abra [maps.google.com](https://maps.google.com)
2. Navegue até a região do **Delta do Parnaíba** (MA/PI)
3. Clique com o botão direito sobre um ponto na água
4. Clique no par de números que aparece no topo do menu (`-2.766, -41.855`)
5. Os valores são copiados para a área de transferência

> **Referência visual:** o delta fica aproximadamente entre
> `lat -2.70 … -2.90` e `lng -41.70 … -42.30`.

### Exemplos de pontos reais

| Nome sugerido | Tipo | Latitude | Longitude |
|---|---|---|---|
| Boia Ilha das Canárias | river | -2.766 | -41.855 |
| Boia Foz do Parnaíba | sea | -2.735 | -41.820 |
| Estação Tutóia | tide | -2.760 | -42.270 |
| Boia Pedra do Sal | sea | -2.808 | -41.715 |
| Estação Ilha Grande | river | -2.840 | -41.780 |
| Boia Lençóis | tide | -2.790 | -41.760 |
| Boia Rio Canindé | river | -2.750 | -41.870 |
| Boia Ilha do Caju | sea | -2.718 | -41.800 |
| Estação Parnaíba Norte | tide | -2.705 | -41.775 |

### Tipos de sensor

| Valor | Ícone | Significado |
|-------|-------|-------------|
| `river` | 💧 | Sensor fluvial (rios, canais) |
| `sea` | ⚓ | Sensor marítimo (mar aberto, estuário) |
| `tide` | 🌊 | Estação de maré |

---

## Método 1 — Wizard pelo mapa

O caminho mais rápido. Funciona com o stack rodando (`docker compose up`).

1. Abra o dashboard em **http://localhost:8080**
2. Clique no botão **`+`** no canto inferior direito
3. **Clique no mapa** no ponto onde quer colocar o sensor — um marcador azul aparece e os campos de latitude/longitude são preenchidos automaticamente
4. Preencha o **Nome** e selecione o **Tipo**
5. Clique em **Registrar Nó**

O novo pino aparece no mapa imediatamente para **todos os navegadores conectados**, via WebSocket — sem precisar recarregar a página.

> **Nota:** o nó começa com status `offline` (cinza). Ele só fica `online` quando
> receber telemetria MQTT no tópico `delta/sensors/<id>/telemetry`.

---

## Método 2 — POST direto na API

Útil para scripts, Postman, ou quando quiser registrar vários nós de uma vez.

### curl

```bash
curl -X POST http://localhost:8080/api/sensors \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Boia Rio Canindé",
    "type": "river",
    "lat": -2.750,
    "lng": -41.870
  }'
```

**Resposta esperada (201 Created):**
```json
{
  "id": "sensor-boia-rio-caninde",
  "name": "Boia Rio Canindé",
  "type": "river",
  "lat": -2.750,
  "lng": -41.870,
  "status": "offline",
  "last_reading": null
}
```

O campo `id` é gerado automaticamente pelo backend a partir do nome — você não precisa escolher.

### Registrar vários nós em sequência (bash)

```bash
NODES='[
  {"name":"Boia Rio Canindé","type":"river","lat":-2.750,"lng":-41.870},
  {"name":"Boia Ilha do Caju","type":"sea","lat":-2.718,"lng":-41.800},
  {"name":"Estação Parnaíba Norte","type":"tide","lat":-2.705,"lng":-41.775}
]'

echo "$NODES" | jq -c '.[]' | while read node; do
  curl -s -X POST http://localhost:8080/api/sensors \
    -H "Content-Type: application/json" \
    -d "$node" | jq .id
done
```

### PowerShell

```powershell
$body = @{
    name = "Boia Rio Canindé"
    type = "river"
    lat  = -2.750
    lng  = -41.870
} | ConvertTo-Json

Invoke-RestMethod -Method Post `
    -Uri "http://localhost:8080/api/sensors" `
    -ContentType "application/json" `
    -Body $body
```

### Erros comuns

| Código | Motivo | Solução |
|--------|--------|---------|
| `422` | Campo fora do range ou tipo inválido | Verifique lat (-90..90), lng (-180..180), type (river/sea/tide) |
| `409` | ID já existe | O backend gerou o mesmo slug — use um nome diferente |
| `429` | Muitas requisições | Aguarde 1 minuto (limite: 10 req/min) |

---

## Método 3 — Editando o código-fonte

Use este método quando quiser que o nó **persista após reiniciar o container** ou para entender como o sistema funciona internamente.

> Nós registrados via API ou Wizard vivem **apenas em memória** — somem com `docker compose down`.
> Nós adicionados no código-fonte são carregados na inicialização.

Dois arquivos precisam ser editados:

```
registry.py   ←  define o sensor (allow-list + metadados do mapa)
simulator.py  ←  define os valores iniciais para a simulação
```

### Passo 1 — `registry.py`

Abra o arquivo e adicione uma entrada ao dicionário `REGISTRY`:

```python
REGISTRY: dict[str, dict] = {
    # ... entradas existentes ...

    "sensor-caninde-07": {                    # ← ID único, padrão: sensor-<local>-<número>
        "name": "Boia Rio Canindé",           # ← nome exibido no mapa
        "type": SensorType.river,             # ← river | sea | tide
        "lat": -2.750,                        # ← latitude (Google Maps)
        "lng": -41.870,                       # ← longitude (Google Maps)
    },
}
```

**Regras do ID:**
- Sempre começa com `sensor-`
- Apenas letras minúsculas, números e hífens
- Único no dicionário
- Deve corresponder exatamente ao que o dispositivo publicará no MQTT

### Passo 2 — `simulator.py`

Adicione um `SensorState` à lista `INITIAL_STATES` com valores de baseline realistas para a região:

```python
INITIAL_STATES: list[SensorState] = [
    # ... entradas existentes ...

    SensorState(
        "sensor-caninde-07",          # ← mesmo ID do registry.py
        water_level_m=1.30,           # ← nível inicial em metros
        temperature_c=28.0,           # ← temperatura inicial em °C
        humidity_pct=76.0,            # ← umidade relativa (0–100)
        air_pressure_hpa=1010.5,      # ← pressão atmosférica (850–1100)
    ),
]
```

**Ranges válidos** (definidos em `models.py`):

| Campo | Mínimo | Máximo |
|-------|--------|--------|
| `water_level_m` | -10.0 m | 20.0 m |
| `temperature_c` | -5.0 °C | 60.0 °C |
| `humidity_pct` | 0 % | 100 % |
| `air_pressure_hpa` | 850 hPa | 1100 hPa |

### Passo 3 — Rebuild

```bash
docker compose up --build
```

O novo nó aparece no mapa automaticamente ao subir o stack.

---

## Como verificar que o nó foi registrado

### Via API

```bash
# Listar todos os sensores
curl http://localhost:8080/api/sensors | jq '[.[] | {id, name, status}]'

# Consultar um sensor específico (substitua o ID)
curl http://localhost:8080/api/sensors/sensor-caninde-07 | jq .
```

### Via MQTT (observar telemetria em tempo real)

```bash
# Requer mosquitto-clients instalado
mosquitto_sub -h localhost -p 1883 -t "delta/sensors/+/telemetry" -v
```

Saída esperada:
```
delta/sensors/sensor-caninde-07/telemetry {"timestamp":"2026-05-30T14:23:01Z","water_level_m":1.31,"temperature_c":28.1,"humidity_pct":75.8,"air_pressure_hpa":1010.6}
```

### Via logs do backend

```bash
docker logs delta-backend --follow
```

Linha de log ao registrar via API:
```
2026-05-30 14:20:00 INFO app.api: sensor_registered id=sensor-boia-rio-caninde name=Boia Rio Canindé
```

---

## Como simular o novo nó manualmente (sem rebuild)

Se você registrou o nó via API (Métodos 1 ou 2) mas quer que ele receba dados do simulador sem rebuild, publique direto no MQTT:

```bash
# Publicar uma leitura avulsa
mosquitto_pub -h localhost -p 1883 \
  -t "delta/sensors/sensor-boia-rio-caninde/telemetry" \
  -m '{"water_level_m":1.25,"temperature_c":28.3,"humidity_pct":77,"air_pressure_hpa":1011.0}'
```

O status do nó no mapa muda de `offline` → `online` em segundos.

---

## Arquitetura do fluxo de dados

```
Dispositivo / Simulator
        │
        │  MQTT  delta/sensors/<id>/telemetry
        ▼
   Broker (Mosquitto :1883)
        │
        ▼
   Backend (FastAPI)
   ├── mqtt_consumer.py  →  valida payload (Pydantic)  →  store.apply_reading()
   ├── store.py          →  atualiza estado em memória
   └── ws.py             →  broadcast para todos os clientes WebSocket
        │
        ▼
   Frontend (Leaflet)
   └── upsertSensor()  →  atualiza marcador + tooltip + painel
```

**Por que o backend rejeita sensores desconhecidos?**
O `registry.py` funciona como *allow-list*: qualquer tópico MQTT com um `sensor_id` não registrado é descartado silenciosamente. Isso evita que dispositivos não autorizados injetem dados no sistema (*fail-secure*).

---

## Exercício sugerido para a turma

1. Cada aluno (ou dupla) escolhe um ponto diferente no Delta do Parnaíba usando o Google Maps
2. Registra o nó pelo Wizard ou `curl`
3. Publica uma leitura avulsa via `mosquitto_pub`
4. Observa o status mudar de offline → online no mapa de todos

**Extensão:** adicione o nó permanentemente no `registry.py` + `simulator.py` e faça o rebuild — agora o simulador gera dados contínuos para ele.
