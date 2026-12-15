from django.db import models


class ClockOverride(models.Model):
    """Singleton row (pk=1) holding the frozen app time set through /__test/clock."""

    now = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"ClockOverride({self.now})"
