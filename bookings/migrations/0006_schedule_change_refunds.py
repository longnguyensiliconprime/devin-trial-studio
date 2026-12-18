from django.conf import settings
from django.db import migrations, models
from django.db.models import deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("bookings", "0005_waitlist_offers"),
        ("studio", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="refund_reason",
            field=models.CharField(
                blank=True, choices=[("SCHEDULE_CHANGED", "Schedule Changed")], max_length=20
            ),
        ),
        migrations.CreateModel(
            name="ScheduleChangeGrace",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("free_cancel_until", models.DateTimeField()),
                (
                    "studio_class",
                    models.ForeignKey(on_delete=deletion.CASCADE, to="studio.studioclass"),
                ),
                (
                    "user",
                    models.ForeignKey(on_delete=deletion.CASCADE, to=settings.AUTH_USER_MODEL),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("studio_class", "user"),
                        name="one_schedule_change_grace_per_member_class",
                    ),
                ],
            },
        ),
    ]
