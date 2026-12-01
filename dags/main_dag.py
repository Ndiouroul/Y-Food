from airflow import DAG
from airflow.operators.python import PythonOperator
from datetime import datetime
from confluent_kafka import Producer
import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def produce_kafka_message(topic, message):
    """
    Envoie un événement vers Redpanda/Kafka.
    """

    try:
        producer = Producer(
            {
                "bootstrap.servers": "redpanda_broker:9092"
            }
        )

        # Timestamp généré au moment réel de l'exécution
        message["timestamp"] = datetime.now(timezone.utc).isoformat()

        producer.produce(
            topic=topic,
            value=json.dumps(message)
        )

        producer.flush()

        logger.info(
            f"✨ [Airflow] Message envoyé avec succès sur le topic '{topic}'"
        )

    except Exception as e:
        logger.error(
            f"❌ [Airflow] Erreur lors de l'envoi vers Redpanda : {e}"
        )
        raise


with DAG(
    dag_id="dag_event_testing_airflow",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule="*/1 * * * *",
    catchup=False,
    tags=["teste"]
) as dag_event_testing_airflow:
    task_trigger_geonames_ingestion = PythonOperator(
        task_id="testing_airflow_starting",
        python_callable=produce_kafka_message,
        op_kwargs={
            "topic": "teste_airflow_starting",
            "message": {
                "source" : "teste",
                "actions" : "testing starting airflow",
            }
        }
    )
