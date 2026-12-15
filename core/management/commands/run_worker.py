import logging
import signal
import threading

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from core.jobs import run_due_jobs

logger = logging.getLogger("worker")


class Command(BaseCommand):
    help = "Run background jobs in a loop (every WORKER_INTERVAL_SECONDS, default 30)."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run due jobs once and exit.")
        parser.add_argument("--interval", type=int, default=settings.WORKER_INTERVAL_SECONDS)

    def handle(self, *args, once=False, interval=30, **options):
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        logger.info("Worker started (interval %ss)", interval)
        while not stop.is_set():
            close_old_connections()
            try:
                ran = run_due_jobs()
                if ran:
                    logger.info("%s job(s) did work", ran)
            except Exception:
                logger.exception("Worker iteration failed")
            if once:
                break
            stop.wait(interval)
        logger.info("Worker stopped")
