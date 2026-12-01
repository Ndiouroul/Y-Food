from application.use_cases_food.login import LoginService
from infra_food.persistence.adapters.postgres_adapter import AdapterLogin
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.controllers.login_controller import LoginController
from connexion import PostgresConfig


def init_login_service():
    conn = PostgresConfig.create_connection()

    executor = PostgresExecutor()

    port_postgres = AdapterLogin(
        conn=conn,
        executor=executor
    )

    service = LoginService(
        login_port=port_postgres
    )

    controller = LoginController(
        login_service=service
    )

    return controller
