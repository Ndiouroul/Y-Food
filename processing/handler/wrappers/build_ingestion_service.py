from infra_food.controllers.ingestion_controller import IngestionController
from application.use_cases_food.ingestion import ServiceScrapingMagnetVideo
from infra_food.persistence.adapters.postgres_adapter import AdapterPostgresIngestion
from infra_food.persistence.adapters.minio_adapter import AdapterMinioIngestion
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.persistence.executors.minio_executor import MinioExecutor
from messaging.producer_flask.producer_flask import ProducerFlask
from connexion import PostgresConfig, MinioConfig


def init_ingestion_service():
    conn = PostgresConfig.create_connection()
    client = MinioConfig.create_client()

    executor = PostgresExecutor()
    executor_minio = MinioExecutor()

    producer = ProducerFlask()

    port_postgres = AdapterPostgresIngestion(
        conn=conn,
        executor=executor
    )
    port_minio = AdapterMinioIngestion(
        client=client,
        executor=executor_minio
    )

    service = ServiceScrapingMagnetVideo(
        port_postgres=port_postgres,
        port_minio=port_minio,
        producer=producer
    )
    controller = IngestionController(
        service=service
    )

    return controller

