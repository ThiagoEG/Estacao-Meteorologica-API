# ==========================================================
# IMPORTACAO DAS BIBLIOTECAS
# ==========================================================

from flask import Flask, jsonify, request, render_template
from datetime import datetime, timezone
from collections import deque
import json
import math
import os
import threading
import time
import uuid

import paho.mqtt.client as mqtt


# ==========================================================
# INICIALIZACAO DA APLICACAO
# ==========================================================

app = Flask(__name__)


# ==========================================================
# CONFIGURACOES MQTT
# ==========================================================

# O Render assina o mesmo topico em que a ESP32 publica.
# Os valores tambem podem ser configurados como variaveis de ambiente.
MQTT_BROKER = os.environ.get("MQTT_BROKER", "broker.emqx.io")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_TOPIC = os.environ.get(
    "MQTT_TOPIC",
    "estacao_meteorologica/cc68f3/estacao01/dados"
)
MQTT_CLIENT_ID = os.environ.get(
    "MQTT_CLIENT_ID",
    "render-estacao-cc68f3-" + uuid.uuid4().hex[:8]
)
MQTT_KEEPALIVE = 60

# Estado detalhado da conexao, inscricao e recebimento MQTT.
mqtt_conectado = False
mqtt_assinatura_solicitada = False
mqtt_assinatura_confirmada = False
mqtt_codigo_assinatura = None
mqtt_mid_assinatura = None
mqtt_mensagens_recebidas = 0
ultima_mensagem_recebida = None
ultimo_topico_recebido = None
ultimo_resultado_processamento = None
ultimo_erro_mqtt = None
ultima_mensagem_mqtt = None  # Ultima mensagem MQTT validada e armazenada.
cliente_mqtt = None
# Historico curto em memoria para a pagina publica de monitoramento.
historico_mqtt = deque(maxlen=30)

# Protege os dados compartilhados entre a thread MQTT e as requisicoes Flask.
trava_dados = threading.RLock()


# ==========================================================
# CAMPOS E CLASSIFICACOES DA API
# ==========================================================

CAMPOS_OBRIGATORIOS = (
    "temperatura",
    "umidade",
    "pressao",
    "luminosidade",
    "adc_mq135",
    "ppm",
    "indicador_ppm_estimado",
)

CLASSIFICACOES_PPM = (
    "EXCELENTE",
    "BOA",
    "MODERADA",
    "RUIM",
    "PESSIMA",
    "LEITURA_INVALIDA",
)

LIMITE_PPM_EXCELENTE = 234.2
LIMITE_PPM_BOA = 609.1
LIMITE_PPM_MODERADA = 1953.0
LIMITE_PPM_RUIM = 7041.6


# ==========================================================
# PARAMETROS DO FILTRO TEMPORAL
# ==========================================================

TAXA_MAXIMA_TEMPERATURA = 1.0
INTERVALO_MINIMO_TEMPERATURA = 2.0
TAXA_MAXIMA_PRESSAO = 0.5
INTERVALO_MINIMO_PRESSAO = 1.0


# ==========================================================
# ARMAZENAMENTO DOS DADOS DOS SENSORES
# ==========================================================

dados = {
    "temperatura": None,
    "umidade": None,
    "pressao": None,
    "luminosidade": None,
    "adc_mq135": None,
    "ppm": None,
    "indicador_ppm_estimado": None,
}

ultima_atualizacao = None
ultima_temperatura_aceita = None
ultima_pressao_aceita = None
avisos_validacao = []


# ==========================================================
# FUNCOES AUXILIARES
# ==========================================================

def numero_valido(valor):
    return (
        isinstance(valor, (int, float))
        and not isinstance(valor, bool)
        and math.isfinite(valor)
    )


def classificar_indicador_ppm(valor):
    if valor <= LIMITE_PPM_EXCELENTE:
        return "EXCELENTE"
    elif valor <= LIMITE_PPM_BOA:
        return "BOA"
    elif valor <= LIMITE_PPM_MODERADA:
        return "MODERADA"
    elif valor <= LIMITE_PPM_RUIM:
        return "RUIM"
    else:
        return "PESSIMA"


# ==========================================================
# VALIDACAO DOS DADOS RECEBIDOS
# ==========================================================

def validar_dados(novos_dados):
    erros = []

    campos_faltantes = [
        campo
        for campo in CAMPOS_OBRIGATORIOS
        if campo not in novos_dados
    ]

    for campo in campos_faltantes:
        erros.append(f"O campo '{campo}' nao foi enviado.")

    # Temperatura
    temperatura = novos_dados.get("temperatura")
    if not numero_valido(temperatura):
        erros.append("Temperatura invalida. Envie um numero finito.")
    elif not -40 <= temperatura <= 80:
        erros.append(
            "Temperatura fora da faixa permitida: "
            "utilize valores entre -40 e 80 C."
        )

    # Umidade
    umidade = novos_dados.get("umidade")
    if not numero_valido(umidade):
        erros.append("Umidade invalida. Envie um numero finito.")
    elif not 0 <= umidade <= 100:
        erros.append(
            "Umidade fora da faixa permitida: "
            "utilize valores entre 0 e 100%."
        )

    # Pressao
    pressao = novos_dados.get("pressao")
    if not numero_valido(pressao):
        erros.append("Pressao invalida. Envie um numero finito.")
    elif not 300 <= pressao <= 1100:
        erros.append(
            "Pressao fora da faixa permitida: "
            "utilize valores entre 300 e 1100 hPa."
        )

    # Luminosidade (saida digital do LDR)
    luminosidade = novos_dados.get("luminosidade")
    if (
        not isinstance(luminosidade, int)
        or isinstance(luminosidade, bool)
        or luminosidade not in (0, 1)
    ):
        erros.append(
            "Luminosidade invalida. A saida digital deve ser 0 ou 1."
        )

    # ADC do MQ-135
    adc = novos_dados.get("adc_mq135")
    if not numero_valido(adc):
        erros.append("ADC do MQ-135 invalido. Envie um numero finito.")
    elif not 0 <= adc <= 4095:
        erros.append(
            "ADC do MQ-135 fora da faixa permitida: "
            "utilize valores entre 0 e 4095."
        )

    # PPM e classificacao
    ppm = novos_dados.get("ppm")
    indicador_ppm = novos_dados.get("indicador_ppm_estimado")

    if ppm is None:
        if indicador_ppm != "LEITURA_INVALIDA":
            erros.append(
                "Quando 'ppm' for nulo, "
                "'indicador_ppm_estimado' deve ser LEITURA_INVALIDA."
            )
    elif not numero_valido(ppm):
        erros.append("PPM invalido. Envie um numero finito ou null.")
    elif not 0 <= ppm <= 1_000_000:
        erros.append(
            "PPM fora da faixa permitida: "
            "utilize valores entre 0 e 1.000.000."
        )

    if (
        not isinstance(indicador_ppm, str)
        or indicador_ppm not in CLASSIFICACOES_PPM
    ):
        erros.append(
            "Indicador PPM invalido. Utilize EXCELENTE, BOA, MODERADA, "
            "RUIM, PESSIMA ou LEITURA_INVALIDA."
        )
    elif numero_valido(ppm):
        indicador_esperado = classificar_indicador_ppm(ppm)
        if indicador_ppm != indicador_esperado:
            erros.append(
                "Indicador PPM incompativel com o valor enviado. "
                f"Para {ppm} ppm, o resultado esperado e {indicador_esperado}."
            )

    return erros


# ==========================================================
# FILTRO DE VARIACOES TEMPORAIS
# ==========================================================

def filtrar_variacoes_temporais(novos_dados_validos, instante_atual):
    global ultima_temperatura_aceita, ultima_pressao_aceita

    dados_filtrados = novos_dados_validos.copy()
    avisos = []

    # Filtro da temperatura
    temperatura_anterior = dados["temperatura"]

    if temperatura_anterior is None or ultima_temperatura_aceita is None:
        ultima_temperatura_aceita = instante_atual
    else:
        tempo_decorrido = max(
            instante_atual - ultima_temperatura_aceita,
            INTERVALO_MINIMO_TEMPERATURA
        )
        variacao = abs(
            novos_dados_validos["temperatura"] - temperatura_anterior
        )
        variacao_permitida = TAXA_MAXIMA_TEMPERATURA * tempo_decorrido

        if variacao > variacao_permitida:
            dados_filtrados["temperatura"] = temperatura_anterior
            avisos.append(
                "Temperatura preservada: variacao de "
                f"{variacao:.2f} C em aproximadamente "
                f"{tempo_decorrido:.1f} s; limite calculado de "
                f"{variacao_permitida:.2f} C."
            )
        else:
            ultima_temperatura_aceita = instante_atual

    # Filtro da pressao atmosferica
    pressao_anterior = dados["pressao"]

    if pressao_anterior is None or ultima_pressao_aceita is None:
        ultima_pressao_aceita = instante_atual
    else:
        tempo_decorrido = max(
            instante_atual - ultima_pressao_aceita,
            INTERVALO_MINIMO_PRESSAO
        )
        variacao = abs(
            novos_dados_validos["pressao"] - pressao_anterior
        )
        variacao_permitida = TAXA_MAXIMA_PRESSAO * tempo_decorrido

        if variacao > variacao_permitida:
            dados_filtrados["pressao"] = pressao_anterior
            avisos.append(
                "Pressao preservada: variacao de "
                f"{variacao:.2f} hPa em aproximadamente "
                f"{tempo_decorrido:.1f} s; limite calculado de "
                f"{variacao_permitida:.2f} hPa."
            )
        else:
            ultima_pressao_aceita = instante_atual

    return dados_filtrados, avisos


# ==========================================================
# PROCESSAMENTO CENTRAL DOS DADOS
# ==========================================================

def processar_dados_recebidos(novos_dados):
    """Valida, filtra e armazena um pacote vindo de HTTP ou MQTT."""
    global dados, ultima_atualizacao, avisos_validacao

    if not isinstance(novos_dados, dict):
        return {
            "erro": "Envie um objeto JSON valido."
        }, 400

    erros = validar_dados(novos_dados)
    if erros:
        return {
            "erro": "Dados invalidos.",
            "detalhes": erros
        }, 400

    # Mantem somente os campos previstos no contrato atual da API.
    novos_dados_validos = {
        campo: novos_dados[campo]
        for campo in CAMPOS_OBRIGATORIOS
    }

    # A trava impede que duas mensagens simultaneas corrompam o filtro
    # temporal ou a ultima medicao armazenada.
    with trava_dados:
        instante_atual = time.monotonic()
        dados_filtrados, avisos = filtrar_variacoes_temporais(
            novos_dados_validos,
            instante_atual
        )

        dados = dados_filtrados
        avisos_validacao = avisos
        ultima_atualizacao = datetime.now(timezone.utc).isoformat()

        resposta = {
            "mensagem": "Dados recebidos e processados com sucesso.",
            "dados": dados.copy(),
            "avisos_validacao": list(avisos_validacao),
            "ultima_atualizacao": ultima_atualizacao
        }

    return resposta, 200


# ==========================================================
# RECEBIMENTO DAS MENSAGENS MQTT
# ==========================================================

def ao_conectar_mqtt(cliente, userdata, flags, reason_code, properties):
    global mqtt_conectado
    global mqtt_assinatura_solicitada, mqtt_assinatura_confirmada
    global mqtt_codigo_assinatura, mqtt_mid_assinatura, ultimo_erro_mqtt

    if not reason_code.is_failure:
        mqtt_conectado = True
        mqtt_assinatura_confirmada = False

        resultado, identificador = cliente.subscribe(MQTT_TOPIC, qos=0)
        mqtt_mid_assinatura = identificador
        mqtt_assinatura_solicitada = (resultado == mqtt.MQTT_ERR_SUCCESS)
        mqtt_codigo_assinatura = str(resultado)

        if mqtt_assinatura_solicitada:
            app.logger.warning(
                "MQTT: conectado ao broker; solicitada assinatura do topico %s "
                "(mid=%s). Aguardando confirmacao SUBACK.",
                MQTT_TOPIC,
                identificador
            )
        else:
            ultimo_erro_mqtt = (
                f"Falha ao solicitar assinatura MQTT: codigo {resultado}."
            )
            app.logger.error(ultimo_erro_mqtt)
    else:
        mqtt_conectado = False
        mqtt_assinatura_solicitada = False
        mqtt_assinatura_confirmada = False
        ultimo_erro_mqtt = f"Broker recusou a conexao MQTT: {reason_code}"
        app.logger.error(ultimo_erro_mqtt)


def ao_confirmar_assinatura_mqtt(
    cliente, userdata, identificador, codigos_razao, propriedades
):
    global mqtt_assinatura_confirmada, mqtt_codigo_assinatura, ultimo_erro_mqtt

    codigos = list(codigos_razao or [])
    falhas = [
        str(codigo)
        for codigo in codigos
        if getattr(codigo, "is_failure", False)
    ]

    mqtt_codigo_assinatura = ", ".join(str(codigo) for codigo in codigos)
    mqtt_assinatura_confirmada = bool(codigos) and not falhas

    if mqtt_assinatura_confirmada:
        ultimo_erro_mqtt = None
        app.logger.warning(
            "MQTT: inscricao confirmada pelo broker (SUBACK). "
            "topico=%s, mid=%s, QoS concedido=%s.",
            MQTT_TOPIC,
            identificador,
            mqtt_codigo_assinatura
        )
    else:
        ultimo_erro_mqtt = (
            "Broker nao confirmou a inscricao MQTT. "
            f"mid={identificador}; codigos={mqtt_codigo_assinatura or 'nenhum'}."
        )
        app.logger.error(ultimo_erro_mqtt)


def ao_desconectar_mqtt(
    cliente, userdata, disconnect_flags, reason_code, properties
):
    global mqtt_conectado, mqtt_assinatura_confirmada, ultimo_erro_mqtt
    mqtt_conectado = False
    mqtt_assinatura_confirmada = False
    ultimo_erro_mqtt = f"Conexao MQTT encerrada: {reason_code}"
    app.logger.warning(ultimo_erro_mqtt)


def ao_falhar_conexao_mqtt(cliente, userdata):
    global ultimo_erro_mqtt
    ultimo_erro_mqtt = "Falha ao estabelecer conexao inicial com o broker MQTT."
    app.logger.warning(ultimo_erro_mqtt)


def ao_receber_mqtt(cliente, userdata, mensagem):
    global ultima_mensagem_mqtt, mqtt_mensagens_recebidas
    global ultima_mensagem_recebida, ultimo_topico_recebido
    global ultimo_resultado_processamento, ultimo_erro_mqtt

    instante_recebimento = datetime.now(timezone.utc).isoformat()
    conteudo = mensagem.payload.decode("utf-8", errors="replace")

    # Mantem um historico limitado para a pagina publica. O payload e exibido
    # como texto no navegador, nunca interpretado como HTML.
    registro = {
        "recebida_em": instante_recebimento,
        "topico": mensagem.topic,
        "payload": conteudo[:8000],
        "payload_truncado": len(conteudo) > 8000,
        "resultado": "recebida; processando"
    }

    with trava_dados:
        mqtt_mensagens_recebidas += 1
        ultima_mensagem_recebida = instante_recebimento
        ultimo_topico_recebido = mensagem.topic
        ultimo_resultado_processamento = "recebida; processando"
        ultimo_erro_mqtt = None
        historico_mqtt.appendleft(registro)

    try:
        novos_dados = json.loads(conteudo)
        resposta, status = processar_dados_recebidos(novos_dados)

        with trava_dados:
            if status == 200:
                ultima_mensagem_mqtt = datetime.now(timezone.utc).isoformat()
                ultimo_resultado_processamento = "validada e armazenada"
                ultimo_erro_mqtt = None
                registro["resultado"] = "validada e armazenada"
            else:
                ultimo_resultado_processamento = "recebida, mas rejeitada na validacao"
                ultimo_erro_mqtt = json.dumps(resposta, ensure_ascii=False)
                registro["resultado"] = "rejeitada na validacao"
                registro["detalhes"] = resposta

        if status == 200:
            app.logger.warning(
                "MQTT: mensagem recebida e validada no topico %s.",
                mensagem.topic
            )
        else:
            app.logger.warning(
                "MQTT: mensagem recebida, mas rejeitada: %s",
                resposta
            )

    except json.JSONDecodeError as erro:
        with trava_dados:
            ultimo_resultado_processamento = "recebida, mas nao e JSON valido"
            ultimo_erro_mqtt = str(erro)
            registro["resultado"] = "JSON invalido"
            registro["detalhes"] = str(erro)
        app.logger.warning("MQTT: payload recebido nao contem JSON valido: %s", erro)
    except Exception as erro:
        with trava_dados:
            ultimo_resultado_processamento = "erro durante o processamento"
            ultimo_erro_mqtt = str(erro)
            registro["resultado"] = "erro durante o processamento"
            registro["detalhes"] = str(erro)
        app.logger.exception("MQTT: erro ao processar mensagem recebida.")

# ==========================================================
# INICIALIZACAO DO CLIENTE MQTT
# ==========================================================

def iniciar_cliente_mqtt():
    global cliente_mqtt

    cliente = mqtt.Client(
        callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
        client_id=MQTT_CLIENT_ID,
        protocol=mqtt.MQTTv311
    )

    cliente.on_connect = ao_conectar_mqtt
    cliente.on_subscribe = ao_confirmar_assinatura_mqtt
    cliente.on_disconnect = ao_desconectar_mqtt
    cliente.on_connect_fail = ao_falhar_conexao_mqtt
    cliente.on_message = ao_receber_mqtt

    # O Paho tenta restabelecer a conexao automaticamente quando ela cai.
    cliente.reconnect_delay_set(min_delay=2, max_delay=30)

    try:
        cliente.connect_async(
            MQTT_BROKER,
            port=MQTT_PORT,
            keepalive=MQTT_KEEPALIVE
        )
        cliente.loop_start()
        cliente_mqtt = cliente
        app.logger.warning(
            "MQTT: cliente iniciado. Broker=%s, porta=%s, topico=%s, client_id=%s.",
            MQTT_BROKER,
            MQTT_PORT,
            MQTT_TOPIC,
            MQTT_CLIENT_ID
        )
    except Exception:
        app.logger.exception("Nao foi possivel iniciar o cliente MQTT.")


# ==========================================================
# ROTAS FLASK
# ==========================================================

@app.route("/dashboard")
def dashboard():
    return render_template("index.html")


@app.route("/")
def inicio():
    return jsonify({
        "mensagem": "API FUNCIONANDO."
    })


@app.route("/dados", methods=["GET", "POST"])
def gerenciar_dados():
    if request.method == "POST":
        novos_dados = request.get_json(silent=True)
        resposta, status = processar_dados_recebidos(novos_dados)
        return jsonify(resposta), status

    with trava_dados:
        resposta = {
            **dados,
            "ultima_atualizacao": ultima_atualizacao,
            "avisos_validacao": list(avisos_validacao)
        }

    return jsonify(resposta)


@app.route("/mqtt-status")
def status_mqtt():
    conectado = (
        cliente_mqtt is not None
        and cliente_mqtt.is_connected()
    )

    with trava_dados:
        resposta = {
            "conectado": conectado,
            "broker": MQTT_BROKER,
            "porta": MQTT_PORT,
            "topico": MQTT_TOPIC,
            "assinatura_solicitada": mqtt_assinatura_solicitada,
            "assinatura_confirmada": mqtt_assinatura_confirmada,
            "codigo_assinatura": mqtt_codigo_assinatura,
            "mid_assinatura": mqtt_mid_assinatura,
            "mensagens_mqtt_recebidas": mqtt_mensagens_recebidas,
            "ultima_mensagem_recebida": ultima_mensagem_recebida,
            "ultimo_topico_recebido": ultimo_topico_recebido,
            "ultimo_resultado_processamento": ultimo_resultado_processamento,
            "ultimo_erro_mqtt": ultimo_erro_mqtt,
            "ultima_mensagem_mqtt": ultima_mensagem_mqtt
        }

    return jsonify(resposta)


@app.route("/mqtt-mensagens")
def mensagens_mqtt():
    """Retorna as ultimas mensagens recebidas para o monitor publico."""
    with trava_dados:
        resposta = list(historico_mqtt)
    return jsonify(resposta)


@app.route("/mqtt-monitor")
def monitor_mqtt():
    """Pagina publica, somente leitura, de acompanhamento do MQTT."""
    return render_template("mqtt_monitor.html")


# ==========================================================
# EXECUCAO LOCAL DA APLICACAO
# ==========================================================

if __name__ == "__main__":
    # Ao executar diretamente (python app.py), inicia o MQTT aqui.
    # No Render/Gunicorn, a inicializacao ocorre em gunicorn.conf.py,
    # depois que o worker ja foi criado (post_worker_init).
    iniciar_cliente_mqtt()

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False
    )
