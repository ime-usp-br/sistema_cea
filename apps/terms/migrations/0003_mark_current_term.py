from django.db import migrations


def mark_current(apps, schema_editor):
    AcademicTerm = apps.get_model("terms", "AcademicTerm")
    latest = AcademicTerm.objects.order_by("-year", "-period").first()
    if latest is None:
        return
    AcademicTerm.objects.exclude(pk=latest.pk).filter(is_current=True).update(
        is_current=False, current_unique_lock=None
    )
    AcademicTerm.objects.filter(pk=latest.pk).update(
        is_current=True, current_unique_lock=1
    )


def noop(apps, schema_editor):
    return None


class Migration(migrations.Migration):
    dependencies = [("terms", "0002_academicterm_current_unique_lock_and_more")]
    operations = [migrations.RunPython(mark_current, reverse_code=noop)]
