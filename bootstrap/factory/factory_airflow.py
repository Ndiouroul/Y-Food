import psycopg2

from config.airflow import AirflowConfig


class AirflowFactory:
    """
    Factory responsible for creating PostgreSQL connections.

    Responsibilities:
    - Create admin PostgreSQL connections
    - Create Airflow database connections

    Does NOT:
    - Create users
    - Create databases
    - Grant permissions
    - Run migrations
    """


    @staticmethod
    def create_admin_connection(
        config: AirflowConfig,
        database=None
    ):
        """
        Create PostgreSQL administrator connection.

        Used during bootstrap for:
        - checking databases
        - creating roles
        - creating databases
        - granting privileges
        """

        target_database = (
            database
            if database
            else config.admin_database
        )


        connection = psycopg2.connect(
            host=config.pg_host,
            port=config.pg_port,
            dbname=target_database,
            user=config.admin_user,
            password=config.admin_password
        )


        connection.autocommit = True


        return connection



    @staticmethod
    def create_connection(
        config: AirflowConfig
    ):
        """
        Create Airflow metadata database connection.

        Used after bootstrap:
        - airflow migrations
        - airflow runtime
        """

        connection = psycopg2.connect(
            host=config.pg_host,
            port=config.pg_port,
            dbname=config.database,
            user=config.user,
            password=config.password
        )


        connection.autocommit = True


        return connection