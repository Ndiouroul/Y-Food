import os


class AirflowConfig:
    """
    Central configuration for Airflow bootstrap.

    Responsibilities:
    - Load environment variables
    - Validate configuration
    - Expose runtime values

    Does NOT:
    - Create users
    - Create databases
    - Open connections
    - Run migrations
    """

    def __init__(self):


        # PostgreSQL server


        self.pg_host = os.getenv(
            "POSTGRES_HOST",
            "postgres"
        )

        self.pg_port = int(
            os.getenv(
                "POSTGRES_PORT",
                "5432"
            )
        )



        # PostgreSQL administrator
        #
        # Used only for bootstrap


        self.admin_user = os.getenv(
            "POSTGRES_USER"
        )

        self.admin_password = os.getenv(
            "POSTGRES_PASSWORD"
        )

        self.admin_database = os.getenv(
            "POSTGRES_ADMIN_DB",
            "postgres"
        )



        # Airflow database user
        #
        # Used by Airflow services


        self.user = os.getenv(
            "AIRFLOW_USER"
        )

        self.password = os.getenv(
            "AIRFLOW_PASSWORD"
        )

        self.database = os.getenv(
            "AIRFLOW_DB"
        )



        # Airflow runtime


        self.executor = os.getenv(
            "AIRFLOW__CORE__EXECUTOR",
            "LocalExecutor"
        )


        self.sql_alchemy_conn = os.getenv(
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN"
        )


        self.dags_folder = os.getenv(
            "AIRFLOW__CORE__DAGS_FOLDER",
            "/opt/airflow/dags"
        )


        self.load_examples = self._to_bool(
            os.getenv(
                "AIRFLOW__CORE__LOAD_EXAMPLES",
                "false"
            )
        )


        self.internal_api_url = os.getenv(
            "AIRFLOW__CORE__INTERNAL_API_URL"
        )


        self.dag_refresh_interval = int(
            os.getenv(
                "AIRFLOW__DAG_PROCESSOR__REFRESH_INTERVAL",
                "30"
            )
        )


        self.dagbag_import_timeout = int(
            os.getenv(
                "AIRFLOW__CORE__DAGBAG_IMPORT_TIMEOUT",
                "30"
            )
        )



        # Logging


        self.log_server_hostname = os.getenv(
            "AIRFLOW__LOGGING__LOG_SERVER_HOSTNAME"
        )



        # Security


        self.fernet_key = os.getenv(
            "AIRFLOW__CORE__FERNET_KEY"
        )

        self.api_secret_key = os.getenv(
            "AIRFLOW__API__SECRET_KEY"
        )

        self.core_secret_key = os.getenv(
            "AIRFLOW__CORE__SECRET_KEY"
        )

        self.jwt_secret = os.getenv(
            "AIRFLOW__API_AUTH__JWT_SECRET"
        )



        # Bootstrap admin


        self.bootstrap_admin_username = os.getenv(
            "AIRFLOW_BOOTSTRAP_ADMIN_USERNAME",
            "admin"
        )

        self.bootstrap_admin_password = os.getenv(
            "AIRFLOW_BOOTSTRAP_ADMIN_PASSWORD",
            "admin"
        )

        self.bootstrap_admin_email = os.getenv(
            "AIRFLOW_BOOTSTRAP_ADMIN_EMAIL",
            "admin@example.com"
        )

        self.bootstrap_admin_firstname = os.getenv(
            "AIRFLOW_BOOTSTRAP_ADMIN_FIRSTNAME",
            "admin"
        )

        self.bootstrap_admin_lastname = os.getenv(
            "AIRFLOW_BOOTSTRAP_ADMIN_LASTNAME",
            "admin"
        )


        self._validate()


    # Validation

    def _validate(self):

        required = {

            # PostgreSQL admin
            "POSTGRES_USER":
                self.admin_user,

            "POSTGRES_PASSWORD":
                self.admin_password,


            # Airflow database
            "AIRFLOW_USER":
                self.user,

            "AIRFLOW_PASSWORD":
                self.password,

            "AIRFLOW_DB":
                self.database,


            # Airflow metadata
            "AIRFLOW__DATABASE__SQL_ALCHEMY_CONN":
                self.sql_alchemy_conn,


            # Security
            "AIRFLOW__CORE__FERNET_KEY":
                self.fernet_key,
        }


        missing = [
            key
            for key, value in required.items()
            if not value
        ]


        if missing:
            raise ValueError(
                f"Missing Airflow configuration: {missing}"
            )


    # Helpers

    @staticmethod
    def _to_bool(value):

        return str(value).lower() in (
            "true",
            "1",
            "yes",
            "on"
        )


    # DSN builders

    def admin_dsn(self):

        return (
            f"host={self.pg_host} "
            f"port={self.pg_port} "
            f"dbname={self.admin_database} "
            f"user={self.admin_user} "
            f"password={self.admin_password}"
        )


    def airflow_dsn(self):

        return (
            f"host={self.pg_host} "
            f"port={self.pg_port} "
            f"dbname={self.database} "
            f"user={self.user} "
            f"password={self.password}"
        )