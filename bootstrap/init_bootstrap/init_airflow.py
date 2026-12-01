import os
import subprocess
from pathlib import Path

from config.airflow import AirflowConfig
from factory.factory_airflow import AirflowFactory


class AirflowInitializer:
    """
    Bootstrap manager responsible for initializing Airflow.

    Responsibilities:
    - Prepare environment
    - Create database if needed
    - Run migrations
    - Create admin user
    - Validate installation

    Does NOT:
    - Store configuration
    - Create connections directly
    """

    def __init__(self):

        self.config = AirflowConfig()

        self.admin_connection = None
        self.admin_cursor = None

        self.connection = None
        self.cursor = None


    # CONNECTION MANAGEMENT

    def connect(self):

        self.admin_connection = (
            AirflowFactory.create_admin_connection(
                self.config
            )
        )

        self.admin_cursor = (
            self.admin_connection.cursor()
        )


    def connect_airflow_database(self):

        self.connection = (
            AirflowFactory.create_connection(
                self.config
            )
        )

        self.cursor = (
            self.connection.cursor()
        )


    # DATABASE INITIALIZATION

    def ensure_database_exists(self):

        print("Checking Airflow database...")

        self.admin_cursor.execute(
            """
            SELECT 1
            FROM pg_database
            WHERE datname = %s;
            """,
            (
                self.config.database,
            )
        )

        exists = self.admin_cursor.fetchone()


        if exists:

            print(
                f"Database {self.config.database} already exists"
            )

        else:

            print(
                f"Creating database {self.config.database}"
            )

            self.admin_cursor.execute(
                f"""
                CREATE DATABASE {self.config.database};
                """
            )

            print("Database created")

    def ensure_user_exists(self):

        print("Checking Airflow PostgreSQL user...")

        self.admin_cursor.execute(
            """
            SELECT 1
            FROM pg_roles
            WHERE rolname = %s;
            """,
            (
                self.config.user,
            )
        )

        exists = self.admin_cursor.fetchone()

        if not exists:

            print(
                f"Creating PostgreSQL user {self.config.user}"
            )

            self.admin_cursor.execute(
                f"""
                CREATE ROLE {self.config.user}
                LOGIN
                PASSWORD %s;
                """,
                (
                    self.config.password,
                )
            )

            print(
                "PostgreSQL user created"
            )

        else:

            print(
                f"Updating password for {self.config.user}"
            )

            self.admin_cursor.execute(
                f"""
                ALTER ROLE {self.config.user}
                WITH PASSWORD %s;
                """,
                (
                    self.config.password,
                )
            )

            print(
                "Password updated"
            )

    def ensure_database_permissions(self):

        print(
            "Configuring Airflow database permissions..."
        )

        self.admin_cursor.execute(
            f"""
            GRANT ALL PRIVILEGES
            ON DATABASE {self.config.database}
            TO {self.config.user};
            """
        )

        connection = AirflowFactory.create_admin_connection(
            self.config,
            database=self.config.database
        )

        connection.autocommit = True

        cursor = connection.cursor()

        cursor.execute(
            f"""
            ALTER SCHEMA public
            OWNER TO {self.config.user};
            """
        )

        cursor.execute(
            f"""
            GRANT ALL
            ON SCHEMA public
            TO {self.config.user};
            """
        )

        cursor.execute(
            f"""
            ALTER DEFAULT PRIVILEGES
            IN SCHEMA public
            GRANT ALL
            ON TABLES
            TO {self.config.user};
            """
        )

        cursor.execute(
            f"""
            ALTER DEFAULT PRIVILEGES
            IN SCHEMA public
            GRANT ALL
            ON SEQUENCES
            TO {self.config.user};
            """
        )

        cursor.execute(
            f"""
            ALTER DEFAULT PRIVILEGES
            IN SCHEMA public
            GRANT ALL
            ON FUNCTIONS
            TO {self.config.user};
            """
        )

        cursor.close()
        connection.close()

        print(
            "Database permissions configured"
        )


    # FILESYSTEM PREPARATION

    def prepare_environment(self):

        print("Preparing Airflow directories...")


        directories = [
            "/opt/airflow/logs",
            self.config.dags_folder
        ]


        for directory in directories:
            path = Path(directory)
            path.mkdir(
                parents=True,
                exist_ok=True
            )


    # AIRFLOW MIGRATION

    def run_migrations(self):

        print(
            "Running Airflow database migrations..."
        )


        subprocess.run(
            [
                "airflow",
                "db",
                "migrate"
            ],
            check=True
        )


        print(
            "Migration completed"
        )


    # ADMIN USER

    def create_admin_user(self):

        print(
            "Checking Airflow admin user..."
        )


        command = [

            "airflow",
            "users",
            "create",

            "--username",
            self.config.bootstrap_admin_username,

            "--password",
            self.config.bootstrap_admin_password,

            "--firstname",
            self.config.bootstrap_admin_firstname,

            "--lastname",
            self.config.bootstrap_admin_lastname,

            "--role",
            "Admin",

            "--email",
            self.config.bootstrap_admin_email
        ]


        try:

            subprocess.run(
                command,
                check=True
            )

            print(
                "Admin user created"
            )


        except subprocess.CalledProcessError:

            print(
                "Admin user already exists"
            )


    # VALIDATION

    def validate(self):

        print(
            "Validating Airflow installation..."
        )


        if not self.connection:

            raise RuntimeError(
                "Airflow database connection missing"
            )


        print(
            "Airflow validation successful"
        )


    # CLEANUP

    def close(self):

        if self.cursor:
            self.cursor.close()


        if self.connection:
            self.connection.close()


        if self.admin_cursor:
            self.admin_cursor.close()


        if self.admin_connection:
            self.admin_connection.close()



    # MAIN BOOTSTRAP

    def run(self):

        print(
            "Starting Airflow bootstrap..."
        )

        try:

            # 1 - PostgreSQL admin connection
            self.connect()

            # 2 - Create airflow PostgreSQL user
            self.ensure_user_exists()

            # 3 - Create airflow database
            self.ensure_database_exists()

            # 4 - Give ownership and privileges
            self.ensure_database_permissions()

            # 5 - Connect using airflow user
            self.connect_airflow_database()

            # 6 - Prepare folders
            self.prepare_environment()

            # 7 - Airflow metadata migration
            # self.run_migrations()

            # 8 - Create Airflow UI admin
            # self.create_admin_user()

            # 9 - Validate
            self.validate()

            print(
                "Airflow initialized successfully"
            )


        except Exception as error:

            print(
                "Airflow initialization failed"
            )

            raise error


        finally:

            self.close()