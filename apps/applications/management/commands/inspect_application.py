"""Inspeciona o estado completo de uma inscrição para asserções E2E.

Emite JSON com lifecycle, taxas, instrumentos, auditoria, agendamentos,
reembolsos e a trilha de eventos. É somente leitura e usado pelos testes de
navegador para verificar efeitos que não aparecem integralmente na tela.
"""

from __future__ import annotations

import json
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from base.env_guards import require_dev_or_test_env


class Command(BaseCommand):
    help = "Emite o estado completo de uma inscrição em JSON (E2E)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--protocol", required=True, help="Protocolo da inscrição.")
        parser.add_argument(
            "--json",
            action="store_true",
            help="Mantido por compatibilidade; a saída é sempre JSON.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        require_dev_or_test_env("inspect_application")
        from applications.models import ServiceApplication

        application = (
            ServiceApplication.all_objects.select_related(
                "term", "owner", "project_screening", "consultation_meeting"
            )
            .filter(protocol=options["protocol"])
            .first()
        )
        if application is None:
            raise CommandError(f"Inscrição {options['protocol']} não encontrada.")

        fees = []
        for fee in application.fee_requirements.all().order_by("created_at"):
            instruments = []
            for instrument in fee.payment_instruments.all():
                item: dict[str, Any] = {
                    "id": instrument.pk,
                    "method": instrument.method,
                    "state": instrument.state,
                    "amount": str(instrument.amount),
                    "paid_at": (
                        instrument.paid_at.isoformat() if instrument.paid_at else None
                    ),
                }
                pix = getattr(instrument, "pix_instrument", None)
                if pix is not None:
                    item["pix_reference"] = pix.pix_reference
                    item["pix_status"] = pix.external_status
                slip = getattr(instrument, "bank_slip_instrument", None)
                if slip is not None:
                    item["bank_slip_reference"] = slip.bank_slip_reference
                    item["bank_status"] = slip.bank_status
                    item["due_date"] = (
                        slip.due_date.isoformat() if slip.due_date else None
                    )
                instruments.append(item)
            fees.append(
                {
                    "id": fee.pk,
                    "type": fee.fee_type,
                    "amount": str(fee.amount),
                    "is_paid": fee.is_paid,
                    "is_waived": fee.is_waived,
                    "paid_amount": str(fee.paid_amount),
                    "instruments": instruments,
                }
            )

        attachments = [
            {
                "id": attachment.pk,
                "filename": attachment.file_asset.original_filename,
                "content_type": attachment.file_asset.content_type,
                "size": attachment.file_asset.size_bytes,
                "checksum": attachment.file_asset.sha256_checksum,
                "purpose": attachment.file_asset.purpose,
            }
            for attachment in application.attachments.select_related("file_asset")
        ]

        submissions = []
        for submission in application.audit_submissions.all().order_by("submitted_at"):
            submission_file = submission.file_asset
            submissions.append(
                {
                    "id": submission.pk,
                    "state": submission.state,
                    "channel": submission.submission_channel,
                    "has_file": submission_file is not None,
                    "file": (
                        {
                            "filename": submission_file.original_filename,
                            "content_type": submission_file.content_type,
                            "size": submission_file.size_bytes,
                            "checksum": submission_file.sha256_checksum,
                            "purpose": submission_file.purpose,
                        }
                        if submission_file is not None
                        else None
                    ),
                    "external_url": submission.external_url,
                    "reviews": [
                        {
                            "outcome": review.outcome,
                            "note": review.note,
                            "reviewer": review.reviewer_id,
                        }
                        for review in submission.reviews.all()
                    ],
                    "resolutions": [
                        {
                            "resolution": resolution.resolution,
                            "note": resolution.note,
                            "target_term": resolution.target_term_id,
                        }
                        for resolution in submission.resolutions.all()
                    ],
                }
            )

        screening = getattr(application, "project_screening", None)
        meeting = getattr(application, "consultation_meeting", None)
        events = [
            {
                "code": event.event_code,
                "actor": event.actor_id,
                "occurred_at": event.occurred_at.isoformat(),
            }
            for event in application.events.all().order_by("occurred_at")
        ]
        refunds = [
            {
                "id": refund.pk,
                "status": refund.status,
                "amount": str(refund.amount),
            }
            for refund in application.refund_requests.all()
        ]
        notifications = [
            {
                "template": dispatch.template.code,
                "recipient": dispatch.recipient_email,
                "bcc": dispatch.bcc_recipients,
                "status": dispatch.status,
                "error": dispatch.error_message,
            }
            for dispatch in application.notification_dispatches.select_related(
                "template"
            ).order_by("created_at")
        ]

        self.stdout.write(
            json.dumps(
                {
                    "protocol": application.protocol,
                    "lifecycle_status": application.lifecycle_status,
                    "payment_state": application.payment_state,
                    "modality": application.modality,
                    "origin": application.origin,
                    "final_decision": application.final_decision,
                    "final_decision_note": application.final_decision_note,
                    "final_decision_divergence_alert": (
                        application.final_decision_divergence_alert
                    ),
                    "modality_credit_amount": str(
                        application.modality_credit_amount
                    ),
                    "audit_selection_batch": application.audit_selection_batch,
                    "dataset_audit_required": application.dataset_audit_required,
                    "legacy_contact_email": application.legacy_contact_email,
                    "legacy_contact_tax_id": application.legacy_contact_tax_id,
                    "legacy_contact_email_norm": (
                        application.legacy_contact_email_norm
                    ),
                    "legacy_tax_id_norm": application.legacy_tax_id_norm,
                    "term": {
                        "id": application.term_id,
                        "year": application.term.year,
                        "period": application.term.period,
                    },
                    "owner": application.owner.username if application.owner else None,
                    "soft_deleted": application.soft_deleted_at is not None,
                    "transfer_pending": application.transfer_pending,
                    "dataset_audit_state": application.dataset_audit_state,
                    "fees": fees,
                    "audit_submissions": submissions,
                    "screening": (
                        {
                            "id": screening.pk,
                            "state": screening.state,
                            "decision": screening.decision,
                            "teacher_feedback": screening.teacher_feedback,
                        }
                        if screening is not None
                        else None
                    ),
                    "consultation": (
                        {
                            "id": meeting.pk,
                            "state": meeting.state,
                            "decision": meeting.decision,
                            "teacher_feedback": meeting.teacher_feedback,
                        }
                        if meeting is not None
                        else None
                    ),
                    "refunds": refunds,
                    "attachments": attachments,
                    "notifications": notifications,
                    "events": events,
                },
                ensure_ascii=False,
            )
        )
