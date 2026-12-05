from connexion import PostgresConfig
from infra_food.persistence.executors.postgres_executor import PostgresExecutor
from infra_food.persistence.adapters.yfood_adapter import YFoodAdapter
from infra_food.controllers.yfood_controller import YFoodController


def init_yfood_controller():
    conn = PostgresConfig.create_connection()
    executor = PostgresExecutor()
    adapter = YFoodAdapter(conn=conn, executor=executor)
    return YFoodController(adapter=adapter)
