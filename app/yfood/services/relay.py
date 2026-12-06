"""Relais facultatif de l'outbox vers Redpanda / Kafka (README 3 : bus d'événements).

L'outbox reste la source de vérité ; le relais publie dans l'ordre (seq) et mémorise sa position dans un compteur.
Publication « au moins une fois » : chaque message porte l'identifiant unique de l'événement (clé de déduplication
des consommateurs). Sans KAFKA_BROKERS, rien n'est publié.
"""
import json
import logging

from flask import current_app
from sqlalchemy import select

from ..db import Session, lock_row
from ..models import Counter, OutboxEvent
from ..socle import events

log = logging.getLogger("yfood.relay")
CURSOR = "relay:outbox"
# Version du schéma de chaque type d'événement (readme_cons §22) : à incrémenter sur un changement incompatible.
SCHEMA_VERSIONS = {}
_producer = {}


def _get_producer(brokers):
    if brokers not in _producer:
        from confluent_kafka import Producer
        _producer[brokers] = Producer({"bootstrap.servers": brokers, "enable.idempotence": True, "acks": "all",
                                       "client.id": "yfood-relay"})
    return _producer[brokers]


def publish_pending(batch=500):
    brokers = current_app.config.get("KAFKA_BROKERS")
    if not brokers:
        return "disabled"
    try:
        producer = _get_producer(brokers)
    except ImportError:
        return "confluent-kafka absent"
    cursor = Session.scalar(lock_row(select(Counter).where(Counter.name == CURSOR), skip_locked=True))
    if cursor is None:
        if Session.scalar(select(Counter.name).where(Counter.name == CURSOR)):
            return "busy"  # un autre worker publie
        cursor = Counter(name=CURSOR, value=0)
        Session.add(cursor)
        Session.flush()
    events = Session.scalars(select(OutboxEvent).where(OutboxEvent.seq > cursor.value)
                             .order_by(OutboxEvent.seq).limit(batch)).all()
    if not events:
        return 0
    errors = []
    topic = current_app.config.get("KAFKA_TOPIC") or "yfood.events"
    for ev in events:
        env = events.envelope(ev, "y-food", SCHEMA_VERSIONS)
        env["payload"] = env["data"]  # compatibilité des consommateurs existants
        value = json.dumps(env, ensure_ascii=False, default=str).encode()
        producer.produce(topic, key=ev.entity_id.encode() or None, value=value,
                         headers={"event_type": ev.event_type, "event_id": ev.id,
                                  "schema_version": str(env["schema_version"]), "source": "y-food"},
                         on_delivery=lambda err, msg: errors.append(err) if err else None)
    remaining = producer.flush(10)
    if remaining or errors:
        log.warning("Relais Redpanda incomplet (%s en attente, %s erreurs) : nouvel essai au prochain tick.",
                    remaining, len(errors))
        return "retry"
    cursor.value = events[-1].seq
    return len(events)
