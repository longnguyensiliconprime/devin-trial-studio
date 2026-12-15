import logging

from django.conf import settings
from django.utils.module_loading import import_string

logger = logging.getLogger(__name__)


def run_due_jobs() -> int:
    """Run every registered job once; return how many jobs did work."""
    ran = 0
    for path in settings.BACKGROUND_JOBS:
        try:
            processed = import_string(path)()
        except Exception:
            logger.exception("Background job %s failed", path)
            continue
        if processed:
            logger.info("Job %s processed %s item(s)", path, processed)
            ran += 1
    return ran
