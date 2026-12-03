
# ==========================================================
# BIBLIOTECAS E MODULOS
# ==========================================================

# machine: permite acessar os recursos físicos da ESP32.
import machine
import micropython

# Reserva um pequeno buffer para facilitar o diagnóstico de exceções
# relacionadas ao tratamento de interrupções.
micropython.alloc_emergency_exception_buf(100)

# network: disponibiliza os recursos de conexão Wi-Fi.
import network

# time: utilizado para controlar intervalos sem sleep.
import time

# dht: biblioteca responsável pela leitura do DHT22.
import dht

# ujson: converte estruturas Python para JSON.
import ujson

# MQTTClient: publica mensagens no broker MQTT.
# A biblioteca umqtt.simple será instalada separadamente no MicroPython.
from umqtt.simple import MQTTClient

# Importa componentes do módulo machine.
from machine import Pin, ADC, I2C, Timer

# Importa o driver do BMP280.
from bmp280 import BMP280


# ==========================================================
# CONFIGURACOES GERAIS DO PROJETO
# ==========================================================

# Credenciais de wifi
WIFI_SSID = ""
WIFI_PASSWORD = ""


# Configurações do broker MQTT público da EMQX.
# Broker compartilhado para testes e demonstrações.
MQTT_BROKER = "broker.emqx.io"
MQTT_PORT = 1883

# Utilize um tópico específico para evitar misturar mensagens com outros projetos.
MQTT_TOPIC = b"estacao_meteorologica/cc68f3/estacao01/dados"

# Identificador único desta ESP32 no broker.
MQTT_CLIENT_ID = b"esp32_estacao_cc68f3_01"

# Tempo máximo de espera da conexão TCP MQTT, em segundos.
MQTT_TIMEOUT = 5

# Tempo máximo sem comunicação antes de o broker encerrar a sessão.
MQTT_KEEPALIVE = 60

# Intervalo entre tentativas de reconexão ao broker.
INTERVALO_RECONEXAO_MQTT = 5000


# Intervalo entre as publicações MQTT.
INTERVALO_ENVIO = 1000


# Intervalo entre as leituras do DHT22.
INTERVALO_DHT = 2000

# Valor somado à pressão medida pelo BMP280, após a conversão para hPa.
OFFSET_PRESSAO = -10.0


# Número de amostras utilizadas para calcular a média do ADC e da tensão do MQ-135.
QUANTIDADE_LEITURAS_MQ = 20


# ==========================================================
# CONFIGURACOES DAS INTERRUPCOES DE TEMPORIZADOR
# ==========================================================

# Flags pré-alocadas compartilhadas com as interrupções.
# Os callbacks apenas sinalizam os eventos.
# O processamento será realizado no loop principal.

evento_dht = bytearray(1)
evento_envio = bytearray(1)


# ==========================================================
# CONFIGURACOES DA RECONEXAO WI-FI
# ==========================================================

# Tempo máximo permitido para cada tentativa de conexão.
TEMPO_LIMITE_CONEXAO = 30000


# Intervalo de espera entre tentativas de reconexão.
INTERVALO_RECONEXAO = 5000


# Controla se existe uma tentativa de conexão em andamento.
tentativa_conexao_ativa = False


# Armazena o instante em que a tentativa atual começou.
inicio_tentativa_conexao = 0


# Armazena o instante da última tentativa de conexão.
ultima_tentativa_conexao = None


# Indica se a conexão já foi estabelecida anteriormente.
wifi_conectado_anteriormente = False


# Evita repetir mensagens de ausência de conexão
# a cada ciclo de envio.
aviso_sem_wifi = False


# ==========================================================
# ESTADO DA CONEXAO MQTT
# ==========================================================

# Guarda o cliente MQTT ativo e o estado da conexão.
cliente_mqtt = None
mqtt_conectado = False

# Controla o intervalo entre tentativas de conexão ao broker.
ultima_tentativa_mqtt = None

# Evita repetir mensagens de ausência de MQTT a cada segundo.
aviso_sem_mqtt = False


# ==========================================================
# INICIALIZACAO DOS SENSORES
# ==========================================================

# ----------------------------------------------------------
# DHT22 - TEMPERATURA E UMIDADE
# ----------------------------------------------------------

# Inicializa o DHT22 no GPIO 4.
dht_sensor = dht.DHT22(Pin(4))


# Armazena a última leitura válida do DHT22.
temperatura_dht = None
umidade_dht = None


# ----------------------------------------------------------
# BMP280 - PRESSAO ATMOSFERICA
# ----------------------------------------------------------

# Configura a comunicação I2C.
i2c = I2C(
    0,
    scl=Pin(22),
    sda=Pin(21),
    freq=100000
)


# Inicializa o BMP280 no endereço 0x76.
bmp_sensor = BMP280(i2c, addr=0x76)


# ----------------------------------------------------------
# LDR - SENSOR DE LUMINOSIDADE COM INTERRUPCAO
# ----------------------------------------------------------

# A saída DO do módulo fornece 0 para claro e 1 para escuro.
# O potenciômetro do módulo foi ajustado para uma transição próxima de 38 lux.
ldr_sensor = Pin(34, Pin.IN)


# Intervalo sem novas transições exigido para confirmar o estado do LDR.
TEMPO_ESTABILIZACAO_LDR = 50


# Flag pré-alocada compartilhada com o callback da interrupção.
# O callback apenas altera essa flag; não imprime nem lê outros sensores.
ldr_interrupcao_pendente = bytearray(1)


# Estado inicial da saída digital: 0 = claro e 1 = escuro.
estado_ldr_estavel = ldr_sensor.value()


# Controle da verificação de estabilidade, executada no loop principal.
verificacao_ldr_ativa = False
inicio_verificacao_ldr = 0


def interrupcao_ldr(pin):

    # Rotina curta: apenas sinaliza que ocorreu uma transição no pino.
    ldr_interrupcao_pendente[0] = 1


# Detecta tanto a transição claro -> escuro quanto escuro -> claro.
ldr_sensor.irq(
    trigger=Pin.IRQ_RISING | Pin.IRQ_FALLING,
    handler=interrupcao_ldr
)


def processar_evento_ldr():

    global verificacao_ldr_ativa
    global inicio_verificacao_ldr
    global estado_ldr_estavel

    # Acessa a flag por uma seção crítica muito curta para evitar
    # perder uma sinalização enquanto o loop principal a limpa.
    estado_interrupcao = machine.disable_irq()
    evento_detectado = ldr_interrupcao_pendente[0]
    ldr_interrupcao_pendente[0] = 0
    machine.enable_irq(estado_interrupcao)

    # Cada nova transição reinicia a janela de estabilização.
    if evento_detectado:
        verificacao_ldr_ativa = True
        inicio_verificacao_ldr = time.ticks_ms()

    # Só confirma o novo estado após 50 ms sem nova transição.
    if verificacao_ldr_ativa:

        agora = time.ticks_ms()

        if time.ticks_diff(agora, inicio_verificacao_ldr) >= TEMPO_ESTABILIZACAO_LDR:

            novo_estado = ldr_sensor.value()

            if novo_estado != estado_ldr_estavel:

                estado_ldr_estavel = novo_estado

                if novo_estado == 1:
                    print("Interrupção LDR: ambiente escuro (DO=1).")
                else:
                    print("Interrupção LDR: ambiente claro (DO=0).")

            verificacao_ldr_ativa = False


if estado_ldr_estavel == 1:
    print("Estado inicial do LDR: ESCURO (DO=1).")
else:
    print("Estado inicial do LDR: CLARO (DO=0).")

print("Interrupção do LDR configurada nas duas bordas do GPIO 34.")


# ----------------------------------------------------------
# MQ-135 - LEITURA ANALOGICA E CALCULO DE PPM
# ----------------------------------------------------------

# Inicializa o ADC no GPIO 35.
adc_mq135 = ADC(Pin(35))

# Define a atenuação e a resolução do conversor ADC.
adc_mq135.atten(ADC.ATTN_11DB)
adc_mq135.width(ADC.WIDTH_12BIT)

# Divisor externo: R1 entre AO e GPIO35; R2 entre GPIO35 e GND.
R1_DIVISOR_MQ = 10000.0
R2_DIVISOR_MQ = 20000.0
FATOR_DIVISOR_MQ = (R1_DIVISOR_MQ + R2_DIVISOR_MQ) / R2_DIVISOR_MQ

# Tensão de alimentação considerada para o circuito do MQ-135.
VC_SENSOR_MQ = 5.0

# Tensão AO utilizada como referência no cálculo da razão Rs/R0.
V_AO_REFERENCIA_MQ = 0.5302

# Coeficientes da equação que converte a razão Rs/R0 em ppm estimado.
A_PPM_ESTIMADO = 77.255
B_PPM_ESTIMADO = -3.18

# Limite máximo aceito para a estimativa de PPM.
LIMITE_PPM_MAXIMO = 1_000_000


# ==========================================================
# INTERRUPCOES DOS TEMPORIZADORES
# ==========================================================

# ----------------------------------------------------------
# TIMER 0 - INTERRUPCAO DO DHT22
# ----------------------------------------------------------

def interrupcao_timer_dht(timer):

    # Apenas sinaliza que chegou o momento da leitura.
    # A leitura real será realizada no loop principal.
    evento_dht[0] = 1


# ----------------------------------------------------------
# TIMER 1 - INTERRUPCAO DO ENVIO PARA A API
# ----------------------------------------------------------

def interrupcao_timer_envio(timer):

    # Apenas sinaliza que chegou o momento do envio.
    # A coleta e o envio serão realizados no loop principal.
    evento_envio[0] = 1


# ----------------------------------------------------------
# INICIALIZACAO DOS TEMPORIZADORES
# ----------------------------------------------------------

# Cria os objetos dos temporizadores.
timer_dht = Timer(0)
timer_envio = Timer(1)


def iniciar_temporizadores():

    # Configura o Timer 0 para gerar uma interrupção
    # periódica a cada 2000 milissegundos.
    timer_dht.init(
        mode=Timer.PERIODIC,
        period=INTERVALO_DHT,
        callback=interrupcao_timer_dht
    )

    # Configura o Timer 1 para gerar uma interrupção
    # periódica a cada 1000 milissegundos.
    timer_envio.init(
        mode=Timer.PERIODIC,
        period=INTERVALO_ENVIO,
        callback=interrupcao_timer_envio
    )

    print("Interrupção do DHT22 configurada: 2000 ms.")
    print("Interrupção de publicação MQTT configurada: 1000 ms.")


# ----------------------------------------------------------
# PROCESSAMENTO DOS EVENTOS DOS TEMPORIZADORES
# ----------------------------------------------------------

def verificar_eventos_timer():

    # Desabilita temporariamente as interrupções para acessar
    # e limpar as flags sem perder sinalizações.
    estado_irq = machine.disable_irq()

    # Captura os eventos sinalizados pelos temporizadores.
    leitura_dht_pendente = evento_dht[0]
    envio_pendente = evento_envio[0]

    # Limpa as flags após a captura.
    evento_dht[0] = 0
    evento_envio[0] = 0

    # Restaura o estado anterior das interrupções.
    machine.enable_irq(estado_irq)

    return leitura_dht_pendente, envio_pendente


# ==========================================================
# CLASSIFICACAO E LEITURA DO MQ-135
# ==========================================================

def classificar_indicador_ppm(ppm):
    # Compara o PPM calculado com os limites equivalentes aos valores ADC definidos.
    if ppm is None:
        return "LEITURA_INVALIDA"
    elif ppm <= 234.2:
        return "EXCELENTE"
    elif ppm <= 609.1:
        return "BOA"
    elif ppm <= 1953.0:
        return "MODERADA"
    elif ppm <= 7041.6:
        return "RUIM"
    else:
        return "PESSIMA"


def ler_mq135():
    # Acumula as leituras brutas do ADC e as tensões em microvolts.
    soma_adc = 0
    soma_uv = 0

    for _ in range(QUANTIDADE_LEITURAS_MQ):
        soma_adc += adc_mq135.read()
        soma_uv += adc_mq135.read_uv()

    # Calcula as médias e converte microvolts para volts.
    media_adc = soma_adc / QUANTIDADE_LEITURAS_MQ
    v_gpio = (soma_uv / QUANTIDADE_LEITURAS_MQ) / 1_000_000.0

    # Recupera a tensão na saída AO antes do divisor resistivo.
    v_ao = v_gpio * FATOR_DIVISOR_MQ

    ratio_rs_r0 = None
    ppm = None

    # Verifica se as tensões permitem calcular a razão entre as resistências.
    if (
        0 < v_ao < VC_SENSOR_MQ
        and 0 < V_AO_REFERENCIA_MQ < VC_SENSOR_MQ
    ):
        fator_atual = (VC_SENSOR_MQ / v_ao) - 1.0
        fator_referencia = (VC_SENSOR_MQ / V_AO_REFERENCIA_MQ) - 1.0

        if fator_atual > 0 and fator_referencia > 0:
            # A resistência de carga se cancela na razão Rs/R0.
            ratio_rs_r0 = fator_atual / fator_referencia

            if ratio_rs_r0 > 0:
                try:
                    ppm_calculado = (
                        A_PPM_ESTIMADO
                        * (ratio_rs_r0 ** B_PPM_ESTIMADO)
                    )
                except (ValueError, OverflowError):
                    ppm_calculado = None

                # Mantém apenas resultados numéricos aceitos pela API.
                if (
                    ppm_calculado is not None
                    and 0 <= ppm_calculado <= LIMITE_PPM_MAXIMO
                ):
                    ppm = ppm_calculado

    indicador_ppm_estimado = classificar_indicador_ppm(ppm)

    return (
        media_adc,
        v_gpio,
        v_ao,
        ratio_rs_r0,
        ppm,
        indicador_ppm_estimado
    )


# ==========================================================
# LEITURA DO DHT22
# ==========================================================

# Atualiza independentemente temperatura e umidade.
# Em caso de erro, mantém a última leitura válida.

def atualizar_dht():

    global temperatura_dht, umidade_dht

    try:

        dht_sensor.measure()

        temperatura_dht = dht_sensor.temperature()

        umidade_dht = dht_sensor.humidity()

        print("Nova leitura do DHT22 realizada.")

    except Exception as erro:

        print("Erro na leitura do DHT22:", erro)


# ==========================================================
# INICIALIZACAO DO WI-FI
# ==========================================================

# Cria a interface de rede no modo estação.
wifi = network.WLAN(network.STA_IF)


# Ativa a interface Wi-Fi.
#
# A conexão é iniciada e monitorada pelo loop principal.
def inicializar_wifi():

    wifi.active(True)

    print("Interface Wi-Fi ativada.")
    print("Aguardando conexão com a rede...")


# ==========================================================
# CONTROLE NAO BLOQUEANTE DA CONEXAO WI-FI
# ==========================================================

# Verifica o estado da conexão e inicia tentativas
# de reconexão sem interromper o loop principal.

def verificar_wifi():

    global tentativa_conexao_ativa
    global inicio_tentativa_conexao
    global ultima_tentativa_conexao
    global wifi_conectado_anteriormente
    global aviso_sem_wifi

    agora = time.ticks_ms()


    # ------------------------------------------------------
    # 1. VERIFICA SE O WI-FI ESTA CONECTADO
    # ------------------------------------------------------

    if wifi.isconnected():

        # Exibe a mensagem somente quando a conexão
        # é estabelecida ou restabelecida.
        if not wifi_conectado_anteriormente:

            print("Wi-Fi conectado!")
            print("IP:", wifi.ifconfig()[0])

        wifi_conectado_anteriormente = True

        tentativa_conexao_ativa = False

        # Libera a mensagem de ausência de conexão.
        aviso_sem_wifi = False

        return True


    # ------------------------------------------------------
    # IDENTIFICA A DESCONEXAO
    # ------------------------------------------------------

    if wifi_conectado_anteriormente:

        print("Wi-Fi desconectado.")
        print("Iniciando processo de reconexão...")

    wifi_conectado_anteriormente = False


    # ------------------------------------------------------
    # VERIFICA UMA TENTATIVA EM ANDAMENTO
    # ------------------------------------------------------

    if tentativa_conexao_ativa:

        # Verifica se a tentativa ultrapassou o limite de 15 s.
        tempo_tentativa = time.ticks_diff(
            agora,
            inicio_tentativa_conexao
        )

        if tempo_tentativa >= TEMPO_LIMITE_CONEXAO:

            print("Tempo limite de conexão atingido.")
            print("Uma nova tentativa será realizada.")

            # Encerra a tentativa atual.
            tentativa_conexao_ativa = False

            # Registra o horário para controlar a próxima tentativa.
            ultima_tentativa_conexao = agora

            # Cancela uma possível tentativa que ficou pendente.
            try:

                wifi.disconnect()

            except Exception as erro:

                print("Aviso ao cancelar conexão:", erro)

        # Retorna sem bloquear o programa.
        return False


    # ------------------------------------------------------
    # VERIFICA SE JA PODE INICIAR OUTRA TENTATIVA
    # ------------------------------------------------------

    pode_tentar = (

        ultima_tentativa_conexao is None

        or time.ticks_diff(
            agora,
            ultima_tentativa_conexao
        ) >= INTERVALO_RECONEXAO

    )

    if not pode_tentar:
        return False


    # ------------------------------------------------------
    # INICIA UMA NOVA TENTATIVA DE CONEXAO
    # ------------------------------------------------------

    print("Tentando conectar ao Wi-Fi...")

    try:

        # Solicita conexão com a rede configurada.
        wifi.connect(
            WIFI_SSID,
            WIFI_PASSWORD
        )

        # Registra o início da tentativa.
        inicio_tentativa_conexao = agora

        ultima_tentativa_conexao = agora

        tentativa_conexao_ativa = True

    except Exception as erro:

        print("Erro ao iniciar conexão Wi-Fi:", erro)

        # Registra a tentativa para evitar chamadas
        # repetidas em sequência.
        ultima_tentativa_conexao = agora

    return False


# ==========================================================
# LEITURA DE TODOS OS SENSORES
# ==========================================================

# Reúne as últimas medições disponíveis.
#
# O DHT22 fornece a última leitura válida; o LDR fornece o estado
# confirmado; BMP280 e MQ-135 são lidos durante este ciclo.

def ler_sensores():

    print("\nLendo sensores...")

    # ------------------------------------------------------
    # DHT22
    # ------------------------------------------------------

    temperatura = temperatura_dht
    umidade = umidade_dht


    # ------------------------------------------------------
    # BMP280 - PRESSAO ATMOSFERICA
    # ------------------------------------------------------

    # O driver retorna Pascal (Pa).
    # A divisão por 100 converte para hPa.
    # Em seguida, aplicamos o offset configurado em hPa.
    pressao_bruta = bmp_sensor.pressure / 100
    pressao = pressao_bruta + OFFSET_PRESSAO


    # ------------------------------------------------------
    # LDR - LUMINOSIDADE DIGITAL
    # ------------------------------------------------------

    # Utiliza o último estado confirmado pela interrupção e pela
    # verificação de estabilidade no loop principal.
    luminosidade = estado_ldr_estavel


    # ------------------------------------------------------
    # MQ-135 - ADC, TENSAO, RAZAO E ESTIMATIVA EM PPM
    # ------------------------------------------------------

    (
        adc_mq135,
        v_gpio_mq135,
        v_ao_mq135,
        ratio_rs_r0,
        ppm,
        indicador_ppm_estimado
    ) = ler_mq135()


    # ------------------------------------------------------
    # EXIBICAO NO MONITOR SERIAL
    # ------------------------------------------------------

    print("--------------------------------")
    print("Temperatura:", temperatura, "C")
    print("Umidade:", umidade, "%")
    print("Pressao:", round(pressao, 2), "hPa")
    print("Luminosidade (DO):", luminosidade)
    print("ADC MQ-135:", round(adc_mq135, 2))
    print("GPIO MQ-135:", round(v_gpio_mq135, 4), "V")
    print("AO MQ-135:", round(v_ao_mq135, 4), "V")

    if ratio_rs_r0 is not None:
        print("Rs/R0:", round(ratio_rs_r0, 4))
    else:
        print("Rs/R0: leitura invalida")

    if ppm is not None:
        print(
            "PPM estimado:",
            round(ppm, 1), "ppm"
        )
    else:
        print("PPM estimado: indisponivel")

    print("Indicador ppm estimado:", indicador_ppm_estimado)
    print("--------------------------------")


    # ------------------------------------------------------
    # ORGANIZACAO DOS DADOS PARA PUBLICACAO MQTT
    # ------------------------------------------------------

    dados = {
        "temperatura": temperatura,
        "umidade": umidade,
        "pressao": pressao,
        "luminosidade": luminosidade,
        "adc_mq135": adc_mq135,
        "ppm": ppm,
        "indicador_ppm_estimado": indicador_ppm_estimado
    }

    return dados


# ==========================================================
# CONEXAO E ENVIO DOS DADOS VIA MQTT
# ==========================================================


def desconectar_mqtt():

    global cliente_mqtt, mqtt_conectado

    # Tenta encerrar a conexão MQTT atual.
    if cliente_mqtt is not None:

        try:
            cliente_mqtt.disconnect()

        except Exception:

            # Se a conexão já caiu, tenta fechar o socket diretamente.
            try:
                if cliente_mqtt.sock is not None:
                    cliente_mqtt.sock.close()
            except Exception:
                pass

    cliente_mqtt = None
    mqtt_conectado = False


def verificar_mqtt():

    global cliente_mqtt, mqtt_conectado
    global ultima_tentativa_mqtt, aviso_sem_mqtt

    # O MQTT depende primeiro da conexão Wi-Fi.
    if not wifi.isconnected():
        return False

    # Se o cliente já está conectado, não cria outra sessão.
    if mqtt_conectado and cliente_mqtt is not None:
        return True

    agora = time.ticks_ms()

    # Evita tentar conectar continuamente em caso de falha.
    if (
        ultima_tentativa_mqtt is not None
        and time.ticks_diff(agora, ultima_tentativa_mqtt)
        < INTERVALO_RECONEXAO_MQTT
    ):
        return False

    ultima_tentativa_mqtt = agora
    novo_cliente = None

    print("Conectando ao broker MQTT...")

    try:

        # Cria um novo cliente MQTT para esta tentativa.
        novo_cliente = MQTTClient(
            MQTT_CLIENT_ID,
            MQTT_BROKER,
            port=MQTT_PORT,
            keepalive=MQTT_KEEPALIVE
        )

        # O timeout limita a espera da conexão TCP.
        novo_cliente.connect(timeout=MQTT_TIMEOUT)

        cliente_mqtt = novo_cliente
        mqtt_conectado = True
        aviso_sem_mqtt = False

        print("Conectado ao broker MQTT!")
        print("Broker:", MQTT_BROKER)
        print("Tópico:", MQTT_TOPIC.decode())

        return True

    except Exception as erro:

        print("Falha na conexão MQTT:", erro)

        # Fecha o socket de uma tentativa que não foi concluída.
        if novo_cliente is not None:
            try:
                if novo_cliente.sock is not None:
                    novo_cliente.sock.close()
            except Exception:
                pass

        cliente_mqtt = None
        mqtt_conectado = False
        return False


def publicar_mqtt(dados):

    global aviso_sem_mqtt

    # Não tenta publicar se a conexão MQTT não estiver ativa.
    if not mqtt_conectado or cliente_mqtt is None:

        if not aviso_sem_mqtt:
            print("MQTT indisponível. Aguardando conexão com o broker.")
            aviso_sem_mqtt = True

        return False

    try:

        # Converte o dicionário de sensores para JSON em bytes.
        payload = ujson.dumps(dados).encode("utf-8")

        # Publica a mensagem no tópico definido, usando QoS 0.
        cliente_mqtt.publish(
            MQTT_TOPIC,
            payload,
            qos=0,
            retain=False
        )

        print("Dados publicados via MQTT.")
        aviso_sem_mqtt = False
        return True

    except Exception as erro:

        print("Erro ao publicar via MQTT:", erro)

        # Força uma nova conexão na próxima tentativa permitida.
        desconectar_mqtt()
        return False


# ==========================================================
# INICIALIZACAO DO PROJETO
# ==========================================================

print("================================")
print(" ESTACAO METEOROLOGICA ESP32 - MQTT")
print("================================")


# ----------------------------------------------------------
# ATIVACAO DO WI-FI
# ----------------------------------------------------------

# Apenas ativa a interface.
# A conexão será controlada pelo loop principal.
inicializar_wifi()


# ----------------------------------------------------------
# PRIMEIRA LEITURA DO DHT22
# ----------------------------------------------------------

# Realiza a primeira leitura antes dos envios.
atualizar_dht()


# ----------------------------------------------------------
# INICIALIZACAO DAS INTERRUPCOES DE TEMPORIZADOR
# ----------------------------------------------------------

# Inicia os temporizadores responsáveis por sinalizar
# os eventos periódicos do DHT22 e da publicação MQTT.
iniciar_temporizadores()


# ==========================================================
# LOOP PRINCIPAL
# ==========================================================

while True:

    # ------------------------------------------------------
    # 0. PROCESSAMENTO DO EVENTO DO LDR
    # ------------------------------------------------------

    # A interrupção apenas sinaliza a mudança. A confirmação do
    # estado é executada aqui, fora do callback, com debounce.
    processar_evento_ldr()


    # ------------------------------------------------------
    # 1. VERIFICACAO DO WI-FI
    # ------------------------------------------------------

    # Verifica a conexão Wi-Fi e controla a sessão MQTT.
    # O cliente MQTT só é conectado quando o Wi-Fi está ativo.
    if verificar_wifi():
        verificar_mqtt()
    elif mqtt_conectado:
        print("Wi-Fi indisponível. Encerrando sessão MQTT.")
        desconectar_mqtt()


    # ------------------------------------------------------
    # 2. VERIFICACAO DOS EVENTOS DOS TEMPORIZADORES
    # ------------------------------------------------------

    # Captura os eventos sinalizados pelas interrupções.
    # As flags são limpas dentro de uma seção crítica.
    leitura_dht_pendente, envio_pendente = verificar_eventos_timer()


    # ------------------------------------------------------
    # 3. CONTROLE INDEPENDENTE DO DHT22
    # ------------------------------------------------------

    if leitura_dht_pendente:

        # Realiza uma nova leitura fora da interrupção.
        atualizar_dht()


    # ------------------------------------------------------
    # 4. CONTROLE DO INTERVALO DE PUBLICACAO MQTT
    # ------------------------------------------------------

    if envio_pendente:


        # --------------------------------------------------
        # 5. VERIFICAR SE EXISTE UMA LEITURA VALIDA DO DHT22
        # --------------------------------------------------

        if temperatura_dht is None or umidade_dht is None:

            print("Aguardando uma leitura válida do DHT22.")

        else:

            try:

                # A coleta continua acontecendo mesmo quando
                # a ESP32 está temporariamente sem Wi-Fi.
                dados = ler_sensores()


                # --------------------------------------------------
                # 6. VERIFICAR SE OS DADOS PODEM SER PUBLICADOS
                # --------------------------------------------------

                if wifi.isconnected():

                    if mqtt_conectado:
                        publicar_mqtt(dados)
                    elif not aviso_sem_mqtt:
                        print(
                            "Wi-Fi conectado, mas MQTT indisponível. "
                            "Aguardando conexão com o broker."
                        )
                        aviso_sem_mqtt = True

                else:

                    # Evita repetir esta mensagem a cada ciclo de envio.
                    if not aviso_sem_wifi:

                        print(
                            "Sem Wi-Fi. As leituras continuam, "
                            "mas esta medição não será publicada."
                        )

                        aviso_sem_wifi = True

            except Exception as erro:

                print("Erro na leitura dos sensores:", erro)


    # ------------------------------------------------------
    # 7. AGUARDAR EVENTOS
    # ------------------------------------------------------

    # Permite que a ESP32 aguarde eventos do sistema
    # sem bloquear a lógica de reconexão.
    machine.idle()



