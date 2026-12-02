from infra_food.controllers.ingestion_controller import IngestionController
from application.use_cases_food.ingestion import ServiceScrapingMagnetVideo
from infra_food.persistence.adapters.postgres_adapter import AdapterPostgresIngestion
from infra_food.persistence.adapters.seaweed_adapter import AdapterSeaweedIngestion
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.persistence.executors.seaweed_executor import SeaweedExecutor
from messaging.producer_flask.producer_flask import ProducerFlask
from connexion import PostgresConfig, SeaweedConfig


def init_ingestion_service():
    conn = PostgresConfig.create_connection()
    client = SeaweedConfig.create_client()

    executor = PostgresExecutor()
    executor_seaweed = SeaweedExecutor()

    producer = ProducerFlask()

    port_postgres = AdapterPostgresIngestion(
        conn=conn,
        executor=executor
    )
    port_seaweed = AdapterSeaweedIngestion(
        client=client,
        executor=executor_seaweed
    )

    service = ServiceScrapingMagnetVideo(
        port_postgres=port_postgres,
        port_seaweed=port_seaweed,
        producer=producer
    )
    controller = IngestionController(
        service=service
    )

    return controller

