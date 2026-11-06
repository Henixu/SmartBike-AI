"""is_staff now follows the role (see User.save): align existing accounts."""
from django.db import migrations


def sync_staff_with_role(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.filter(is_superuser=True).update(role="ADMIN")
    User.objects.filter(role="ADMIN").update(is_staff=True)
    User.objects.exclude(role="ADMIN").update(is_staff=False)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]
    operations = [migrations.RunPython(sync_staff_with_role, migrations.RunPython.noop)]
