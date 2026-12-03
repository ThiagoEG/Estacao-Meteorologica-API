// ======================================================
// DASHBOARD - CONFIGURACOES GERAIS
// ======================================================

// Quantidade máxima de medições mantidas em cada gráfico.
const LIMITE_PONTOS = 60;

// Tempo máximo permitido sem receber uma nova medição.
// Após 10 segundos, a ESP32 será considerada sem atualização.
const TEMPO_MAXIMO_SEM_DADOS = 10000;

// Localização aproximada da estação meteorológica.
const LOCALIZACAO_ESTACAO = {
    latitude: -23.5118,
    longitude: -46.5810,
    zoom: 12
};

// Classificações aceitas para o indicador experimental.
const CLASSIFICACOES_QUALIDADE_AR = [
    "EXCELENTE",
    "BOA",
    "MODERADA",
    "RUIM",
    "PESSIMA"
];

// Guarda o horário da última medição registrada.
let ultimaAtualizacaoRecebida = null;

// Armazena temporariamente as medições recebidas.
const historico = {
    horarios: [],
    temperatura: [],
    umidade: [],
    pressao: [],
    ppm: []
};

// Armazena as instâncias dos quatro gráficos.
const graficos = {};

// Impede consultas simultâneas à API.
let consultaEmAndamento = false;

// Referência ao elemento visual de alerta.
let elementoAlertaAr = null;


// ======================================================
// CRIACAO DOS GRAFICOS
// ======================================================

function criarGrafico(id, titulo, unidade, faixa, unidadeValor) {
    const canvas = document.getElementById(id);

    if (!canvas) {
        console.error("Canvas não encontrado:", id);
        return null;
    }

    return new Chart(canvas, {
        type: "line",
        data: {
            labels: [],
            datasets: [{
                label: titulo,
                data: [],
                borderColor: "#67e8f9",
                backgroundColor: "rgba(103, 232, 249, 0.12)",
                borderWidth: 2,
                tension: 0.25,
                fill: false,
                pointRadius: 2,
                pointHoverRadius: 5,
                pointBackgroundColor: "#67e8f9",
                pointBorderColor: "#070b16"
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            interaction: {
                mode: "index",
                intersect: false
            },
            plugins: {
                legend: {
                    display: true,
                    labels: {
                        color: "#f1f5ff",
                        usePointStyle: true
                    }
                },
                tooltip: {
                    backgroundColor: "#111827",
                    titleColor: "#ffffff",
                    bodyColor: "#f1f5ff",
                    borderColor: "rgba(255, 255, 255, 0.14)",
                    borderWidth: 1,
                    callbacks: {
                        label: function(context) {
                            const valor = Number(context.parsed.y);
                            return `${context.dataset.label}: ${valor.toFixed(2)} ${unidadeValor}`;
                        }
                    }
                }
            },
            scales: {
                x: {
                    title: {
                        display: true,
                        text: "Horário",
                        color: "#94a3c4"
                    },
                    ticks: {
                        color: "#94a3c4",
                        maxTicksLimit: 6
                    },
                    grid: {
                        color: "rgba(255, 255, 255, 0.07)"
                    }
                },
                y: {
                    suggestedMin: faixa.min,
                    suggestedMax: faixa.max,
                    title: {
                        display: true,
                        text: unidade,
                        color: "#94a3c4"
                    },
                    ticks: {
                        color: "#94a3c4",
                        maxTicksLimit: 6
                    },
                    grid: {
                        color: "rgba(255, 255, 255, 0.07)"
                    }
                }
            }
        }
    });
}


// ======================================================
// INICIALIZACAO DOS QUATRO GRAFICOS
// ======================================================

function inicializarGraficos() {
    if (typeof Chart === "undefined") {
        console.error("A biblioteca Chart.js não foi carregada.");
        return false;
    }

    // Temperatura: 0 a 50 °C.
    graficos.temperatura = criarGrafico(
        "graficoTemperatura",
        "Temperatura",
        "Temperatura (°C)",
        { min: 0, max: 50 },
        "°C"
    );

    // Umidade: 0 a 100%.
    graficos.umidade = criarGrafico(
        "graficoUmidade",
        "Umidade",
        "Umidade (%)",
        { min: 0, max: 100 },
        "%"
    );

    // Pressão: 800 a 1100 hPa.
    graficos.pressao = criarGrafico(
        "graficoPressao",
        "Pressão",
        "Pressão (hPa)",
        { min: 800, max: 1100 },
        "hPa"
    );

    // MQ-135: acompanha a estimativa experimental em ppm.
    graficos.ppm = criarGrafico(
        "graficoPPM",
        "PPM estimado",
        "PPM estimado",
        { min: 0, max: 1000 },
        "ppm"
    );

    return true;
}


// ======================================================
// INICIALIZACAO DO MAPA
// ======================================================

function inicializarMapa() {
    const elementoMapa = document.getElementById("mapa-estacao");
    const statusMapa = document.getElementById("mapa-status");

    if (!elementoMapa) {
        console.error("Elemento do mapa não encontrado.");
        return;
    }

    if (typeof L === "undefined") {
        console.error("A biblioteca Leaflet não foi carregada.");

        if (statusMapa) {
            statusMapa.textContent =
                "Não foi possível carregar o mapa. Verifique sua conexão com a internet.";
        }
        return;
    }

    const coordenadas = [
        LOCALIZACAO_ESTACAO.latitude,
        LOCALIZACAO_ESTACAO.longitude
    ];

    const mapa = L.map("mapa-estacao", {
        scrollWheelZoom: false
    }).setView(coordenadas, LOCALIZACAO_ESTACAO.zoom);

    // Adiciona os mapas do OpenStreetMap.
    L.tileLayer(
        "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        {
            maxZoom: 19,
            attribution:
                '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        }
    ).addTo(mapa);

    // Cria o marcador da estação.
    const marcador = L.marker(coordenadas).addTo(mapa);
    marcador.bindPopup(
        "<strong>Estação Meteorológica ESP32</strong><br>" +
        "Localização aproximada — São Paulo/SP"
    );

    if (statusMapa) {
        statusMapa.textContent =
            "Marcador em localização aproximada da estação";
    }

    console.log("Mapa inicializado com sucesso.");
}


// ======================================================
// INICIALIZACAO DO ELEMENTO DE ALERTA
// ======================================================

function inicializarAlertaQualidadeAr() {
    const status = document.getElementById("status");

    if (!status) {
        console.error("Elemento de status não encontrado.");
        return;
    }

    const alerta = document.createElement("div");
    alerta.id = "alerta-ar";
    alerta.className = "alerta-ar";
    alerta.setAttribute("role", "status");
    alerta.setAttribute("aria-live", "polite");
    alerta.hidden = true;

    status.insertAdjacentElement("afterend", alerta);
    elementoAlertaAr = alerta;
}


// ======================================================
// ATUALIZACAO DO ALERTA DE QUALIDADE DO AR
// ======================================================

function atualizarAlertaQualidadeAr(qualidade) {
    const campoQualidade = document.getElementById("indicador_ppm_estimado");

    if (!campoQualidade || !elementoAlertaAr) {
        return;
    }

    const classificacao = String(qualidade ?? "")
        .trim()
        .toUpperCase();

    campoQualidade.classList.remove(
        "excelente",
        "boa",
        "moderada",
        "ruim",
        "pessima"
    );

    if (
        classificacao === "LEITURA_INVALIDA" ||
        !CLASSIFICACOES_QUALIDADE_AR.includes(classificacao)
    ) {
        campoQualidade.textContent = classificacao === "LEITURA_INVALIDA"
            ? "Indisponível"
            : "--";

        elementoAlertaAr.hidden = true;
        elementoAlertaAr.textContent = "";
        elementoAlertaAr.className = "alerta-ar";
        return;
    }

    campoQualidade.classList.add(classificacao.toLowerCase());

    const mensagens = {
        MODERADA:
            "Atenção: o indicador experimental do MQ-135 está na faixa MODERADA. Continue acompanhando as medições.",
        RUIM:
            "Alerta: o indicador experimental do MQ-135 está na faixa RUIM. Verifique as condições do ambiente.",
        PESSIMA:
            "Alerta: o indicador experimental do MQ-135 está na faixa PÉSSIMA. Verifique o ambiente e acompanhe as leituras."
    };

    const mensagem = mensagens[classificacao];

    if (!mensagem) {
        elementoAlertaAr.hidden = true;
        elementoAlertaAr.textContent = "";
        elementoAlertaAr.className = "alerta-ar";
        return;
    }

    elementoAlertaAr.textContent = mensagem;
    elementoAlertaAr.className = "alerta-ar " + classificacao.toLowerCase();
    elementoAlertaAr.hidden = false;
}


// ======================================================
// REGISTRO DE UMA NOVA MEDICAO NOS GRAFICOS
// ======================================================

function registrarMedicao(dados) {
    const horario = dados.ultima_atualizacao;

    if (!horario || horario === ultimaAtualizacaoRecebida) {
        return;
    }

    const data = new Date(horario);

    if (Number.isNaN(data.getTime())) {
        console.error("Horário inválido recebido da API:", horario);
        return;
    }

    // Temperatura, umidade e pressão são obrigatórias para registrar o ponto.
    const chaves = ["temperatura", "umidade", "pressao"];
    const valores = {};

    for (const chave of chaves) {
        const valor = dados[chave];

        if (
            valor === null ||
            valor === undefined ||
            !Number.isFinite(Number(valor))
        ) {
            console.error(
                "Valor inválido recebido para o gráfico:",
                chave,
                valor
            );
            return;
        }

        valores[chave] = Number(Number(valor).toFixed(2));
    }

    const ppmRecebido = dados.ppm;
    valores.ppm = (
        ppmRecebido !== null &&
        ppmRecebido !== undefined &&
        Number.isFinite(Number(ppmRecebido))
    )
        ? Number(Number(ppmRecebido).toFixed(1))
        : null;

    ultimaAtualizacaoRecebida = horario;

    const horarioFormatado = data.toLocaleTimeString("pt-BR", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit"
    });

    historico.horarios.push(horarioFormatado);
    historico.temperatura.push(valores.temperatura);
    historico.umidade.push(valores.umidade);
    historico.pressao.push(valores.pressao);
    historico.ppm.push(valores.ppm);

    if (historico.horarios.length > LIMITE_PONTOS) {
        historico.horarios.shift();
        historico.temperatura.shift();
        historico.umidade.shift();
        historico.pressao.shift();
        historico.ppm.shift();
    }

    Object.keys(graficos).forEach(chave => {
        const grafico = graficos[chave];

        if (!grafico) {
            return;
        }

        grafico.data.labels = [...historico.horarios];
        grafico.data.datasets[0].data = [...historico[chave]];
        grafico.update("none");
    });
}


// ======================================================
// FUNCAO AUXILIAR PARA ATUALIZAR OS CARTOES
// ======================================================

function atualizarElemento(id, valor, casasDecimais = null) {
    const elemento = document.getElementById(id);

    if (!elemento) {
        console.error("Elemento HTML não encontrado:", id);
        return;
    }

    if (valor === null || valor === undefined) {
        elemento.textContent = "--";
        return;
    }

    if (casasDecimais !== null) {
        const numero = Number(valor);
        elemento.textContent = Number.isFinite(numero)
            ? numero.toFixed(casasDecimais)
            : "--";
        return;
    }

    elemento.textContent = valor;
}


// ======================================================
// ATUALIZACAO VISUAL DO STATUS DA API
// ======================================================

function atualizarStatus(tipo, mensagem) {
    const status = document.getElementById("status");

    if (!status) {
        return;
    }

    status.textContent = mensagem;
    status.classList.remove("ok", "erro");

    if (tipo) {
        status.classList.add(tipo);
    }
}


// ======================================================
// FORMATACAO DO TEMPO SEM ATUALIZACAO DA ESP32
// ======================================================

function formatarTempoSemAtualizacao(tempoMS) {
    const segundos = Math.floor(tempoMS / 1000);

    if (segundos < 60) {
        return segundos === 1 ? "1 segundo" : `${segundos} segundos`;
    }

    const minutos = Math.floor(segundos / 60);
    if (segundos < 3600) {
        return minutos === 1 ? "1 minuto" : `${minutos} minutos`;
    }

    const horas = Math.floor(segundos / 3600);
    if (segundos < 86400) {
        return horas === 1 ? "1 hora" : `${horas} horas`;
    }

    const dias = Math.floor(segundos / 86400);
    return dias === 1 ? "1 dia" : `${dias} dias`;
}


// ======================================================
// VERIFICACAO DO STATUS DA ESTACAO ESP32
// ======================================================

function atualizarStatusEstacao(ultimaAtualizacao, horarioServidor) {
    if (!ultimaAtualizacao) {
        atualizarStatus(
            "erro",
            "API conectada • aguardando primeira leitura da ESP32"
        );
        return;
    }

    const dataUltimaAtualizacao = new Date(ultimaAtualizacao);
    const dataServidor = new Date(horarioServidor);

    if (Number.isNaN(dataUltimaAtualizacao.getTime())) {
        atualizarStatus(
            "erro",
            "API conectada • horário da última leitura inválido"
        );
        return;
    }

    if (Number.isNaN(dataServidor.getTime())) {
        atualizarStatus(
            "erro",
            "API conectada • não foi possível verificar o horário do servidor"
        );
        return;
    }

    const tempoMS = Math.max(
        0,
        dataServidor.getTime() - dataUltimaAtualizacao.getTime()
    );

    if (tempoMS <= TEMPO_MAXIMO_SEM_DADOS) {
        atualizarStatus("ok", "ESP32 enviando dados • API conectada");
        return;
    }

    const tempoSemAtualizacao = formatarTempoSemAtualizacao(tempoMS);
    atualizarStatus(
        "erro",
        `API conectada • ESP32 sem atualização há ${tempoSemAtualizacao}`
    );
}


// ======================================================
// FUNCAO RESPONSAVEL POR ATUALIZAR A DASHBOARD
// ======================================================

async function atualizarDados() {
    if (consultaEmAndamento) {
        return;
    }

    consultaEmAndamento = true;

    try {
        const resposta = await fetch("/dados", {
            cache: "no-store"
        });

        if (!resposta.ok) {
            throw new Error("Erro HTTP: " + resposta.status);
        }

        const dados = await resposta.json();
        const horarioServidor = resposta.headers.get("Date");

        atualizarElemento("temperatura", dados.temperatura, 2);
        atualizarElemento("umidade", dados.umidade, 2);
        atualizarElemento("pressao", dados.pressao, 2);
        atualizarElemento("luminosidade", dados.luminosidade);
        atualizarElemento("adc_mq135", dados.adc_mq135, 2);
        atualizarElemento("ppm", dados.ppm, 1);
        atualizarElemento("indicador_ppm_estimado", dados.indicador_ppm_estimado);

        atualizarAlertaQualidadeAr(dados.indicador_ppm_estimado);
        registrarMedicao(dados);
        atualizarStatusEstacao(dados.ultima_atualizacao, horarioServidor);

    } catch (erro) {
        atualizarStatus(
            "erro",
            "Falha ao carregar os dados. Tentando novamente..."
        );
        console.error("Erro ao consultar a API:", erro);

    } finally {
        consultaEmAndamento = false;
    }
}


// ======================================================
// INICIALIZACAO CONDICIONAL DA DASHBOARD
// ======================================================

// Este arquivo também é carregado pelo monitor MQTT.
// Só inicializa gráficos, mapa e consulta /dados quando
// encontra elementos próprios da dashboard principal.
if (document.getElementById("graficoTemperatura")) {
    inicializarGraficos();
    inicializarMapa();
    inicializarAlertaQualidadeAr();
    atualizarDados();
    window.setInterval(atualizarDados, 1000);
}


// ======================================================
// MONITOR MQTT - FUNCOES ISOLADAS DA DASHBOARD
// ======================================================

(function iniciarMonitorMQTT() {
    const raizMonitor = document.getElementById("mqtt-monitor-page");

    // Na dashboard principal, não executa nenhuma rotina do monitor.
    if (!raizMonitor) {
        return;
    }

    const elMonitor = (id) => document.getElementById(id);

    function formatarDataMQTT(valor) {
        if (!valor) {
            return "—";
        }

        const data = new Date(valor);
        if (Number.isNaN(data.getTime())) {
            return valor;
        }

        return data.toLocaleString("pt-BR", {
            timeZone: "America/Sao_Paulo"
        });
    }

    function atualizarStatusMQTT(status) {
        const conectado = status.conectado === true;
        const inscrito = status.assinatura_confirmada === true;
        const led = elMonitor("mqttConnectionLed");
        const texto = elMonitor("mqttConnectionText");
        const subtitulo = elMonitor("mqttConnectionSubtext");
        const badge = elMonitor("mqttSubscriptionBadge");

        if (!led || !texto || !subtitulo || !badge) {
            return;
        }

        led.className = "mqtt-led " + (
            conectado && inscrito ? "online" : "offline"
        );

        texto.textContent = conectado
            ? "Backend conectado ao broker MQTT"
            : "Backend desconectado do broker MQTT";

        subtitulo.textContent = conectado
            ? `Broker ${status.broker || "—"} · tópico ${status.topico || "—"}`
            : (status.ultimo_erro_mqtt || "Aguardando restabelecimento da conexão");

        badge.className = "mqtt-pill " + (inscrito ? "ok" : "bad");
        badge.textContent = inscrito
            ? `Inscrição confirmada · ${status.codigo_assinatura || "QoS 0"}`
            : "Inscrição não confirmada";

        elMonitor("mqttMessageCount").textContent =
            Number(status.mensagens_mqtt_recebidas || 0).toLocaleString("pt-BR");
        elMonitor("mqttLastMessage").textContent =
            formatarDataMQTT(status.ultima_mensagem_recebida);
        elMonitor("mqttLastResult").textContent =
            status.ultimo_resultado_processamento || "Aguardando mensagens";
        elMonitor("mqttBrokerName").textContent = status.broker || "—";
        elMonitor("mqttBrokerPort").textContent = `Porta TCP ${status.porta ?? "—"}`;
        elMonitor("mqttTopicValue").textContent = status.topico || "—";
        elMonitor("mqttUpdatedAt").textContent =
            `Status consultado em ${new Date().toLocaleTimeString("pt-BR")} · atualização automática a cada 1,5 s`;
    }

    function criarMensagemMQTT(item) {
        const article = document.createElement("article");
        article.className = "mqtt-message";

        const topo = document.createElement("div");
        topo.className = "mqtt-message-top";

        const horario = document.createElement("span");
        horario.className = "mqtt-message-time";
        horario.textContent = formatarDataMQTT(item.recebida_em);

        const badge = document.createElement("span");
        const validada = item.resultado === "validada e armazenada";
        badge.className = "mqtt-pill " + (validada ? "ok" : "bad");
        badge.textContent = item.resultado || "recebida";
        topo.append(horario, badge);

        const topico = document.createElement("div");
        topico.className = "mqtt-message-topic";
        topico.textContent = "Tópico: " + (item.topico || "—");

        const payload = document.createElement("pre");
        try {
            payload.textContent = JSON.stringify(
                JSON.parse(item.payload || ""),
                null,
                2
            );
        } catch (_) {
            payload.textContent = item.payload || "Payload vazio";
        }

        if (item.payload_truncado) {
            payload.textContent += "\n… conteúdo truncado para exibição";
        }

        article.append(topo, topico, payload);
        return article;
    }

    function atualizarMensagensMQTT(mensagens) {
        const lista = elMonitor("mqttMessageList");

        if (!lista) {
            return;
        }

        lista.replaceChildren();
        elMonitor("mqttHistoryCount").textContent =
            `${mensagens.length} ${mensagens.length === 1 ? "mensagem" : "mensagens"}`;

        if (!mensagens.length) {
            const vazio = document.createElement("div");
            vazio.className = "mqtt-empty";
            vazio.textContent =
                "Ainda não foram recebidas mensagens MQTT neste processo.";
            lista.appendChild(vazio);
            return;
        }

        mensagens.forEach(item => {
            lista.appendChild(criarMensagemMQTT(item));
        });
    }

    async function atualizarMonitorMQTT() {
        try {
            const [resStatus, resMensagens] = await Promise.all([
                fetch("/mqtt-status", { cache: "no-store" }),
                fetch("/mqtt-mensagens", { cache: "no-store" })
            ]);

            if (!resStatus.ok || !resMensagens.ok) {
                throw new Error("Falha ao consultar os dados do monitor.");
            }

            const [status, mensagens] = await Promise.all([
                resStatus.json(),
                resMensagens.json()
            ]);

            atualizarStatusMQTT(status);
            atualizarMensagensMQTT(mensagens);

        } catch (erro) {
            const led = elMonitor("mqttConnectionLed");
            const texto = elMonitor("mqttConnectionText");
            const subtitulo = elMonitor("mqttConnectionSubtext");
            const badge = elMonitor("mqttSubscriptionBadge");

            if (led) led.className = "mqtt-led offline";
            if (texto) texto.textContent = "Não foi possível consultar o monitor";
            if (subtitulo) subtitulo.textContent = erro.message;
            if (badge) {
                badge.className = "mqtt-pill bad";
                badge.textContent = "Falha de consulta";
            }
        }
    }

    function configurarBotoesCopiarMQTT() {
        raizMonitor.querySelectorAll("button[data-copy]").forEach(botao => {
            botao.addEventListener("click", async () => {
                const valor = botao.getAttribute("data-copy");
                const textoOriginal = botao.textContent;

                try {
                    await navigator.clipboard.writeText(valor);
                    botao.textContent = "Copiado!";
                } catch (_) {
                    botao.textContent = "Não foi possível copiar";
                }

                window.setTimeout(() => {
                    botao.textContent = textoOriginal;
                }, 1400);
            });
        });
    }

    configurarBotoesCopiarMQTT();
    atualizarMonitorMQTT();
    window.setInterval(atualizarMonitorMQTT, 1500);
})();
