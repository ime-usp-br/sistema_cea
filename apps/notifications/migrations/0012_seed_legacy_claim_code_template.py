from django.db import migrations

TEMPLATE = {
    "code": "legacy_claim_code",
    "name": "Código de resgate de inscrição legada",
    "description": "Código de confirmação em 2 fatores para resgate de inscrição importada.",
    "audience": "candidate",
    "subject": "Código de resgate — inscrição {{ protocol }}",
    "body": (
        "Olá, {{ candidate_name }}!\n\n"
        "Seu código de resgate é: {{ code }}\n\n"
        "Inscrição: {{ protocol }}\n"
        "Ele é válido por {{ expires_minutes }} minutos e deve ser usado para "
        "vincular sua inscrição à sua conta.\n\n"
        "Se você não solicitou este código, ignore esta mensagem.\n\n"
        "Atenciosamente,\nEquipe CEA — IME/USP"
    ),
}


def seed_template(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    NotificationTemplate.objects.update_or_create(
        code=TEMPLATE["code"],
        defaults={
            "name": TEMPLATE["name"],
            "description": TEMPLATE["description"],
            "audience": TEMPLATE["audience"],
            "subject": TEMPLATE["subject"],
            "body": TEMPLATE["body"],
            "is_active": True,
        },
    )


def unseed_template(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    NotificationTemplate.objects.filter(code=TEMPLATE["code"]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0011_notificationdispatch_outbox_payload"),
    ]

    operations = [
        migrations.RunPython(seed_template, unseed_template),
    ]
