from application.use_cases_food.auth_account import AuthAccountService
from infra_food.persistence.adapters.auth_token_adapter import AuthTokenAdapter
from infra_food.persistence.adapters.postgres_adapter import AdapterSignupPostgres
from infra_food.persistence.adapters.arango_adapter import ArangoSaveAdmin
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.persistence.executors.arango_executor import ArangoExecutor
from connexion import PostgresConfig, ArangoConfig
from infra_food.controllers.auth_account_controller import AuthAccountController


def init_auth_account_controller():
    conn = PostgresConfig.create_connection()
    conn_no = ArangoConfig.create_connection()
    executor = PostgresExecutor()
    executor_no = ArangoExecutor()

    token_adapter = AuthTokenAdapter(conn=conn, executor=executor)
    signup_port_postgres = AdapterSignupPostgres(conn=conn, executor=executor)
    signup_port_arango = ArangoSaveAdmin(conn_no=conn_no, executor=executor_no)

    service = AuthAccountService(
        token_adapter=token_adapter,
        signup_port_postgres=signup_port_postgres,
        signup_port_arango=signup_port_arango,
    )
    return AuthAccountController(service=service)
