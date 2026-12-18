from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.db import models


def class_ends_at(starts_at: datetime, duration_minutes: int) -> datetime:
    return starts_at.astimezone(UTC) + timedelta(minutes=duration_minutes)


class ClassSeries(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="taught_series"
    )
    weekdays = models.JSONField()
    local_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField()
    capacity = models.PositiveIntegerField()
    credit_cost = models.PositiveIntegerField()
    start_date = models.DateField()
    end_date = models.DateField()
    next_date = models.DateField(null=True, db_index=True)
    day_offset = models.IntegerField(default=0)

    def __str__(self):
        return self.title


class StudioClass(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled"
        CANCELLED = "cancelled"

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    instructor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="taught_classes"
    )
    starts_at = models.DateTimeField(db_index=True)
    duration_minutes = models.PositiveIntegerField()
    capacity = models.PositiveIntegerField()
    credit_cost = models.PositiveIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SCHEDULED)
    cancelled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    series = models.ForeignKey(
        ClassSeries, on_delete=models.PROTECT, null=True, blank=True, related_name="classes"
    )
    series_date = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["starts_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["series", "series_date"], name="unique_series_slot")
        ]

    def __str__(self):
        return f"{self.title} @ {self.starts_at:%Y-%m-%d %H:%M}"

    @property
    def ends_at(self):
        return class_ends_at(self.starts_at, self.duration_minutes)
