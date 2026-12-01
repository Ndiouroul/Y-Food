from application.use_cases_food.signup import SignupService
from infra_food.persistence.adapters.postgres_adapter import AdapterSignupPostgres
from infra_food.persistence.adapters.arango_adapter import ArangoSaveAdmin
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.persistence.executors.arango_executor import ArangoExecutor
from connexion import PostgresConfig, ArangoConfig
from domaine.ports_food.service_builder_port import PortsBuildDependencies
from infra_food.controllers.signup_controller import SignupController



class BuildSignupService(PortsBuildDependencies):
    def __init__(self):
        conn = PostgresConfig.create_connection()
        conn_no = ArangoConfig.create_connection()

        executor = PostgresExecutor()
        executor_no = ArangoExecutor()

        port_postgres = AdapterSignupPostgres(
            conn=conn,
            executor=executor
        )

        port_arango = ArangoSaveAdmin(
            conn_no = conn_no,
            executor=executor_no
        )

        service_signup = SignupService(
            signup_port_postgres=port_postgres,
            signup_port_arango=port_arango
        )

        self.signup_controller = SignupController(
            service_signup=service_signup
        )

    def init_signup_service(self):
        return self.signup_controller
