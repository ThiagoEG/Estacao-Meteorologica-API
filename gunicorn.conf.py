# Mantem somente um processo web, pois os dados da estacao
# ficam em memoria e sao compartilhados com a thread MQTT.
workers = 1


def post_worker_init(worker):
    """Inicia MQTT dentro do worker, depois do fork do Gunicorn."""
    from app import iniciar_cliente_mqtt

    iniciar_cliente_mqtt()
