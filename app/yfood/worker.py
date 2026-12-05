"""Worker de traitement : tâches planifiées en boucle (conteneur yfood-worker)."""
import logging
import os
import signal
import time

from . import create_app
from .db import Session

log = logging.getLogger("yfood.worker")
_running = True


def _stop(*_):
    global _running
    _running = False


def main():
    app = create_app(SEED_DEMO=False, AUTO_MIGRATE=False)
    interval = int(os.getenv("WORKER_INTERVAL_SECONDS", "10"))
    signal.signal(signal.SIGTERM, _stop)
    log.info("Worker Y-Food démarré (intervalle %ss)", interval)
    while _running:
        with app.app_context():
            try:
                from .services.jobs import tick
                report = tick()
                if any(v for v in report.values() if v not in (0, {}, None)):
                    log.info("Tick : %s", report)
            except Exception:
                Session.rollback()
                log.exception("Échec du tick")
            finally:
                Session.remove()
        for _ in range(interval):
            if not _running:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()
