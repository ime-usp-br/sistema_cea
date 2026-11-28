from django.db import migrations

NEW_TEMPLATES = [
    {
        "code": "audit_selection_invitation",
        "name": "Convocação para auditoria",
        "description": "Convoca o candidato selecionado na leva de auditoria.",
        "audience": "candidate",
        "subject": "Convocação para auditoria — inscrição {{ protocol }}",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "Sua inscrição {{ protocol }} foi selecionada na leva {{ batch }} para "
            "o envio dos dados de auditoria.\n\n"
            "Acesse o sistema, envie os dados desidentificados e aguarde a análise.\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
    {
        "code": "final_decision_approved_project",
        "name": "Parecer final: aprovado como Projeto",
        "description": "Comunica a aprovação como Projeto e a Taxa de Projeto.",
        "audience": "candidate",
        "subject": "Parecer final — aprovado como Projeto ({{ protocol }})",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "Sua inscrição {{ protocol }} foi aprovada como Projeto.\n\n"
            "A Taxa de Projeto no valor de R$ {{ amount_due }} está disponível no "
            "sistema para pagamento.\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
    {
        "code": "final_decision_approved_consultation",
        "name": "Parecer final: aprovado como Consulta",
        "description": "Comunica a aprovação como Consulta e eventual complemento.",
        "audience": "candidate",
        "subject": "Parecer final — aprovado como Consulta ({{ protocol }})",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "Sua inscrição {{ protocol }} foi aprovada como Consulta.\n\n"
            "{% if amount_due != '0.00' %}O complemento de R$ {{ amount_due }} está "
            "disponível no sistema para pagamento.{% endif %}\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
    {
        "code": "final_decision_not_approved",
        "name": "Parecer final: não aprovado",
        "description": "Comunica o encerramento da inscrição como não aprovada.",
        "audience": "candidate",
        "subject": "Parecer final — inscrição {{ protocol }}",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "Sua inscrição {{ protocol }} foi encerrada com o resultado Não aprovado.\n\n"
            "{{ decision_note }}\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
    {
        "code": "screening_canceled",
        "name": "Triagem cancelada",
        "description": "Notifica o candidato sobre o cancelamento da triagem.",
        "audience": "candidate",
        "subject": "Triagem cancelada — inscrição {{ protocol }}",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "A triagem da inscrição {{ protocol }} agendada para {{ scheduled_date }} "
            "às {{ scheduled_time }} foi cancelada. A equipe CEA entrará em contato "
            "para um novo agendamento.\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
    {
        "code": "consultation_canceled",
        "name": "Reunião de consulta cancelada",
        "description": "Notifica o candidato sobre o cancelamento da reunião.",
        "audience": "candidate",
        "subject": "Reunião cancelada — inscrição {{ protocol }}",
        "body": (
            "Olá, {{ candidate_name }}!\n\n"
            "A reunião de consulta da inscrição {{ protocol }} agendada para "
            "{{ scheduled_date }} às {{ scheduled_time }} foi cancelada. A equipe CEA "
            "entrará em contato para um novo agendamento.\n\n"
            "Atenciosamente,\nEquipe CEA — IME/USP"
        ),
    },
]

DATASET_APPROVED_BODY = (
    "Olá, {{ candidate_name }}!\n\n"
    "A auditoria dos dados da sua inscrição {{ protocol }} foi aprovada. "
    "A inscrição segue para o Parecer Final da Secretaria; nenhuma taxa precisa "
    "ser paga nesta etapa.\n\n"
    "Atenciosamente,\nEquipe CEA — IME/USP"
)


def seed_templates(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    for item in NEW_TEMPLATES:
        NotificationTemplate.objects.update_or_create(
            code=item["code"],
            defaults={
                "name": item["name"],
                "description": item["description"],
                "audience": item["audience"],
                "subject": item["subject"],
                "body": item["body"],
                "is_active": True,
            },
        )
    NotificationTemplate.objects.filter(code="dataset_approved").update(
        body=DATASET_APPROVED_BODY
    )


def unseed_templates(apps, schema_editor):
    NotificationTemplate = apps.get_model("notifications", "NotificationTemplate")
    NotificationTemplate.objects.filter(
        code__in={item["code"] for item in NEW_TEMPLATES}
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("notifications", "0009_notificationdispatch_rendered_body_and_more"),
    ]

    operations = [
        migrations.RunPython(seed_templates, unseed_templates),
    ]
