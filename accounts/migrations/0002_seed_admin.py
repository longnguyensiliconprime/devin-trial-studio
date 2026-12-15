from django.db import migrations


def seed_admin(apps, schema_editor):
    from accounts.seed import ensure_admin

    ensure_admin(apps.get_model("accounts", "User"))


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [migrations.RunPython(seed_admin, migrations.RunPython.noop)]
