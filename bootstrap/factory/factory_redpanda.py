from confluent_kafka import Producer, Consumer


class RedpandaFactory:
    """
    Factory for Redpanda (Kafka-compatible) producer_flask/consumer.
    """

    @staticmethod
    def create_producer(config):
        """
        Create Kafka producer_flask.
        """

        producer = Producer({
            "bootstrap.servers": config.bootstrap_servers,
            "acks": "all",
            "retries": 3,
            "linger.ms": 5
        })

        return producer

    @staticmethod
    def create_consumer(config, group_id="food-group"):
        """
        Create Kafka consumer.
        """

        consumer = Consumer({
            "bootstrap.servers": config.bootstrap_servers,
            "group.id": group_id,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": True
        })

        return consumer
