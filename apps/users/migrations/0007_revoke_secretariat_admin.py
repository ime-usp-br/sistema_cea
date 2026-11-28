"""Remove a Secretaria do Django Admin (RN-002/RN-013).

A Secretaria opera pelas telas próprias do sistema. Esta migração revoga
``is_staff`` e remove o vínculo com o grupo restrito de admin para todos os
usuários com papel ``secretariat``. O grupo e suas permissões são preservados
para concessões pontuais via Administrador.
"""

from django.db import migrations

SECRETARIAT_ADMIN_GROUP = "Secretaria (admin restrito)"


def revoke_secretariat_admin(apps, schema_editor) -> None:
    User = apps.get_model("users", "User")
    Group = apps.get_model("auth", "Group")

    group = Group.objects.filter(name=SECRETARIAT_ADMIN_GROUP).first()
    secretariat = User.objects.filter(role="secretariat")
    secretariat.update(is_staff=False)
    if group is not None:
        group.user_set.remove(*secretariat)


def noop(apps, schema_editor) -> None:
    return None


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0006_emailverificationtoken"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(revoke_secretariat_admin, reverse_code=noop),
    ]
