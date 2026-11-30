import logging
from typing import Any

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from applications.models import ServiceApplication
from meetings.models import ProjectScreening
from payments.models import PaymentInstrument

from . import catalog
from .tasks import send_notification_task


def _serialize_attachments(
    attachments: list[dict[str, Any]] | None,
) -> list[dict[str, Any]] | None:
    """Codifica o conteúdo binário dos anexos em base64 para a fila.

    O broker Celery usa serialização JSON, que não aceita ``bytes``. Sem isso,
    o ``.delay`` de um e-mail com PDF anexo (ficha, boleto) falharia na
    serialização em produção/desenvolvimento.
    """
    import base64

    if not attachments:
        return attachments
    serialized: list[dict[str, Any]] = []
    for attachment in attachments:
        item = dict(attachment)
        content = item.get("content")
        if isinstance(content, (bytes, bytearray)):
            item["content"] = base64.b64encode(bytes(content)).decode("ascii")
            item["encoding"] = "base64"
        serialized.append(item)
    return serialized


def _run_after_commit(callback: Any) -> None:
    """Agenda o enfileiramento somente depois do commit da transação.

    Isolado em uma função para que a infraestrutura de testes possa executar o
    callback de forma determinística sem alterar o ``transaction`` global.
    """
    transaction.on_commit(callback)


class NotificationService:
    """Enfileira despachos assíncronos de notificações por e-mail."""

    def __init__(self) -> None:
        self.center_email = settings.NOTIFICATION_CENTER_EMAIL

    @staticmethod
    def _enqueue(
        template_code: str,
        recipient_email: str,
        context_data: dict[str, Any],
        application_id: int | None = None,
        attachments: list[dict[str, Any]] | None = None,
        context_overrides: dict[str, Any] | None = None,
        bcc: list[str] | None = None,
        file_asset_ids: list[str] | None = None,
        render_ficha_pdf: bool = False,
    ) -> None:
        from .models import NotificationDispatch, NotificationTemplate

        template = NotificationTemplate.objects.filter(
            code=template_code, is_active=True
        ).first()
        if template is None:
            logging.getLogger(__name__).error(
                "Template de notificação ausente/inativo: %s", template_code
            )
            return
        merged_context = {**context_data, **(context_overrides or {})}
        asset_ids = list(file_asset_ids or [])
        legacy_attachments: list[dict[str, Any]] = []
        for attachment in attachments or []:
            if attachment.get("file_asset_id"):
                asset_ids.append(str(attachment["file_asset_id"]))
            else:
                legacy_attachments.append(attachment)
        payload = {
            "schema_version": 1,
            "context": merged_context,
            "application_id": application_id,
            "bcc": bcc or [],
            "file_asset_ids": asset_ids,
            "render_ficha_pdf": bool(render_ficha_pdf),
            "attachments": _serialize_attachments(legacy_attachments or None),
        }
        dispatch = NotificationDispatch.objects.create(
            template=template,
            application_id=application_id,
            recipient_email=recipient_email,
            bcc_recipients=bcc or [],
            status=NotificationDispatch.Status.PENDING,
            payload=payload,
        )

        def _dispatch() -> None:
            try:
                send_notification_task.delay(
                    dispatch_id=dispatch.pk, schema_version=1
                )
            except Exception as exc:
                # Broker indisponível: o dispatch vira FAILED para a varredura
                # de segurança. Obrigatórias ficam elegíveis imediatamente;
                # informativas permanecem apenas registradas.
                NotificationDispatch.objects.filter(pk=dispatch.pk).update(
                    status=NotificationDispatch.Status.FAILED,
                    error_message=str(exc),
                    next_retry_at=(
                        timezone.now()
                        if catalog.is_mandatory(template.code)
                        else None
                    ),
                    updated_at=timezone.now(),
                )
                logging.getLogger(__name__).exception(
                    "Fila indisponível; dispatch %s marcado FAILED.", dispatch.pk
                )

        # O enfileiramento só ocorre depois do commit real da transação, para
        # que o worker nunca leia um dispatch que ainda não foi persistido.
        _run_after_commit(_dispatch)

    def notify_application_submitted(
        self,
        application: ServiceApplication,
        boleto_failed: bool = False,
    ) -> None:
        """Notifica o candidato (e a equipe CEA) sobre a submissão (TS-NOT-001).

        ``boleto_failed`` ativa o aviso de instabilidade no e-mail do candidato
        (paridade com o ``NotifyInscribedAboutApplication`` do legado): quando a
        integração SOAP de boletos falha durante a emissão, o candidato recebe a
        confirmação de submissão acompanhada de um alerta de que o boleto ainda
        será enviado, evitando pânico e chamados de suporte. Nesse caso apenas o
        candidato é notificado (a equipe CEA já foi alertada via
        ``notify_bank_slip_failure``).
        """
        context = self._base_context(application)
        self._enqueue(
            "application_submitted_candidate",
            application.contact_email,
            context,
            application.pk,
            context_overrides={"boleto_failed": bool(boleto_failed)},
        )
        if boleto_failed:
            return
        self._enqueue(
            "application_submitted_center",
            self.center_email,
            context,
            application.pk,
            file_asset_ids=[
                str(pk)
                for pk in application.file_assets.filter(
                    purpose="application_attachment"
                ).values_list("pk", flat=True)
            ],
            render_ficha_pdf=True,
        )

    def notify_correction_requested(
        self, application: ServiceApplication, note: str | None = None
    ) -> None:
        """Notifica o candidato sobre correção solicitada (TS-NOT-002)."""
        context = self._base_context(application)
        context["note"] = note or ""
        self._enqueue(
            "dataset_correction_requested",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_dataset_approved(self, application: ServiceApplication) -> None:
        """Notifica o candidato sobre aprovação da auditoria (TS-NOT-003)."""
        context = self._base_context(application)
        self._enqueue(
            "dataset_approved",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_dataset_rejected(
        self, application: ServiceApplication, note: str | None = None
    ) -> None:
        """Notifica o candidato sobre rejeição da auditoria (TS-NOT-004)."""
        context = self._base_context(application)
        context["note"] = note or ""
        self._enqueue(
            "dataset_rejected",
            application.contact_email,
            context,
            application.pk,
        )
        self._enqueue(
            "dataset_rejected_secretariat",
            self.center_email,
            context,
            application.pk,
        )

    def notify_audit_selection_invitation(
        self, application: ServiceApplication
    ) -> None:
        """Convoca o candidato para enviar os dados de auditoria (RN-028)."""
        context = self._base_context(application)
        context["batch"] = application.audit_selection_batch or ""
        self._enqueue(
            "audit_selection_invitation",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_final_decision(self, application: ServiceApplication) -> None:
        """Comunica o Parecer Final soberano (RN-030/RN-034)."""
        decision = application.final_decision
        from applications.models import ServiceApplication as ApplicationModel

        if decision == ApplicationModel.FinalDecision.APPROVED_AS_PROJECT.value:
            template_code = "final_decision_approved_project"
        elif (
            decision
            == ApplicationModel.FinalDecision.APPROVED_AS_CONSULTATION.value
        ):
            template_code = "final_decision_approved_consultation"
        else:
            template_code = "final_decision_not_approved"
        context = self._base_context(application)
        fee = (
            application.fee_requirements.filter(
                fee_type__in=["project_fee", "supplement_fee"],
                is_canceled=False,
            )
            .order_by("-created_at")
            .first()
        )
        context["amount_due"] = str(fee.amount) if fee is not None else "0.00"
        context["decision"] = application.get_final_decision_display() or ""
        context["decision_note"] = application.final_decision_note or ""
        self._enqueue(
            template_code,
            application.contact_email,
            context,
            application.pk,
        )

    def notify_screening_canceled(
        self, application: ServiceApplication, screening: ProjectScreening
    ) -> None:
        """Notifica o candidato sobre o cancelamento da triagem agendada."""
        context = self._base_context(application)
        context["screening_id"] = screening.pk
        context["scheduled_date"] = str(screening.scheduled_date)
        context["scheduled_time"] = str(screening.scheduled_time)
        self._enqueue(
            "screening_canceled",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_consultation_canceled(
        self, application: ServiceApplication, meeting: Any
    ) -> None:
        """Notifica o candidato sobre o cancelamento da reunião de consulta."""
        context = self._base_context(application)
        context["meeting_id"] = meeting.pk
        context["scheduled_date"] = str(meeting.scheduled_date)
        context["scheduled_time"] = str(meeting.scheduled_time)
        self._enqueue(
            "consultation_canceled",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_payment_created(
        self, application: ServiceApplication, instrument: PaymentInstrument
    ) -> None:
        """Notifica o candidato sobre a cobrança criada (TS-NOT-005)."""
        context = self._base_context(application)
        context["instrument_id"] = instrument.pk
        context["method"] = instrument.method
        context["amount"] = str(instrument.amount)
        self._enqueue(
            "payment_created",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_payment_confirmed(
        self, application: ServiceApplication, instrument: PaymentInstrument
    ) -> None:
        """Notifica o candidato sobre pagamento confirmado (TS-NOT-006/007)."""
        context = self._base_context(application)
        context["instrument_id"] = instrument.pk
        context["method"] = instrument.method
        context["amount"] = str(instrument.amount)
        self._enqueue(
            "payment_confirmed",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_screening_scheduled(
        self, application: ServiceApplication, screening: ProjectScreening
    ) -> None:
        """Notifica o candidato sobre o agendamento da triagem."""
        context = self._base_context(application)
        context["screening_id"] = screening.pk
        context["scheduled_date"] = str(screening.scheduled_date)
        context["scheduled_time"] = str(screening.scheduled_time)
        context["meeting_mode"] = screening.meeting_mode
        context["virtual_link"] = screening.virtual_link or ""
        context["place"] = screening.place or ""
        self._enqueue(
            "screening_scheduled",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_screening_decided(
        self, application: ServiceApplication, screening: ProjectScreening
    ) -> None:
        """Notifica o candidato sobre a decisão da triagem (TS-NOT-012)."""
        from meetings.models import ProjectScreening as ScreeningModel

        context = self._base_context(application)
        context["screening_id"] = screening.pk
        context["decision"] = screening.get_decision_display() or ""
        context["decision_note"] = screening.decision_note or ""
        context["next_step"] = (
            "Aguarde o contato da equipe CEA."
            if screening.decision == ScreeningModel.Decision.NOT_APPROVED
            else "Acesse o sistema para acompanhar as próximas etapas."
        )
        self._enqueue(
            "screening_decision",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_consultation_scheduled(
        self, application: ServiceApplication, meeting: Any
    ) -> None:
        """Notifica o candidato sobre o agendamento da reunião de consulta."""
        context = self._base_context(application)
        context["meeting_id"] = meeting.pk
        context["scheduled_date"] = str(meeting.scheduled_date)
        context["scheduled_time"] = str(meeting.scheduled_time)
        context["meeting_mode"] = meeting.meeting_mode
        context["virtual_link"] = meeting.virtual_link or ""
        context["place"] = meeting.place or ""
        self._enqueue(
            "consultation_scheduled",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_consultation_decided(
        self, application: ServiceApplication, meeting: Any
    ) -> None:
        """Notifica o candidato sobre a decisão da reunião de consulta (TS-NOT-013)."""
        from meetings.models import ConsultationMeeting as MeetingModel

        context = self._base_context(application)
        context["meeting_id"] = meeting.pk
        context["decision"] = meeting.get_decision_display() or ""
        context["decision_note"] = meeting.decision_note or ""
        context["next_step"] = (
            "Aguarde o contato da equipe CEA."
            if meeting.decision == MeetingModel.Decision.NOT_APPROVED
            else "Acesse o sistema para acompanhar as próximas etapas."
        )
        self._enqueue(
            "consultation_decision",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_modality_changed(
        self,
        application: ServiceApplication,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """Notifica o candidato sobre mudança de modalidade pela secretaria.

        Equivale ao Mailable ``NotifyServiceChange`` do sistema legado (TS-NOT-011):
        quando a secretaria altera a modalidade, o candidato deve ser informado da
        nova dívida/condição via e-mail. ``attachments`` carrega o PDF do novo
        boleto (paridade com o ``attachData()`` do legado, Gap B).
        """
        context = self._base_context(application)
        context["new_modality"] = application.get_modality_display()
        self._enqueue(
            "service_modality_changed",
            application.contact_email,
            context,
            application.pk,
            attachments=attachments,
        )

    def notify_bank_slip_regenerated(
        self,
        application: ServiceApplication,
        template_code: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """Notifica o candidato sobre um boleto reemitido.

        ``template_code`` diferencia a regeneração automática (cron/Worker,
        ``payment_failure_regenerated``) da regeneração manual pela secretaria
        (``payment_slip_regenerated``), em paridade com o legado.

        ``attachments`` carrega o PDF do boleto (paridade com o Mailable
        ``NotifyUserNewBoleto`` que usava ``attachData()``).
        """
        context = self._base_context(application)
        # Paridade com o ``RegenerateAndNotifyPaymentFailure`` do legado: ao
        # reemitir o boleto automaticamente, a equipe CEA recebe a cópia oculta
        # (``$mail->bcc(env('MAIL_CEA'))``) para manter visibilidade das
        # reemissões automáticas.
        self._enqueue(
            template_code,
            application.contact_email,
            context,
            application.pk,
            attachments=attachments,
            bcc=[self.center_email],
        )

    def notify_overdue_reminder(self, application: ServiceApplication) -> None:
        """Envia cobrança de boleto vencido ao candidato.

        Equivale ao Mailable ``NotifyOverdueBankSlip`` do sistema legado
        (``ApplicationController@sendOverdueReminders``).
        """
        context = self._base_context(application)
        self._enqueue(
            "overdue_payment_reminder",
            application.contact_email,
            context,
            application.pk,
        )

    def notify_bank_slip_failure(
        self, application: ServiceApplication, error_message: str
    ) -> None:
        """Alerta a equipe CEA sobre falha na integração SOAP de boletos.

        Equivale ao Mailable ``NotifyCEABoletoFailure`` do sistema legado: quando
        o serviço de boletos está indisponível, o candidato fica sem o boleto e a
        secretaria precisa ser notificada proativamente (paridade com o Laravel).
        """
        context = self._base_context(application)
        context["error_message"] = error_message
        self._enqueue(
            "bank_slip_generation_failure",
            self.center_email,
            context,
            application.pk,
        )

    def notify_legacy_claim_code(self, *, claim: Any, code: str) -> None:
        """Envia o código de resgate de inscrição legada (RN-037)."""
        application = claim.application
        context = {
            "protocol": claim.protocol or "",
            "candidate_name": (
                application.researcher_name if application is not None else ""
            ),
            "code": code,
            "expires_minutes": 10,
        }
        self._enqueue(
            "legacy_claim_code",
            claim.contact_email,
            context,
            claim.application_id,
        )

    def notify_email_verification(self, user: Any, verification_url: str) -> None:
        """Envia o link de confirmação de e-mail do cadastro externo (D8)."""
        context = {
            "candidate_name": user.full_name or user.email,
            "email": user.email,
            "verification_url": verification_url,
        }
        self._enqueue("email_verification", user.email, context)

    @staticmethod
    def _base_context(application: ServiceApplication) -> dict[str, Any]:
        return {
            "protocol": application.protocol,
            "candidate_name": application.researcher_name,
            "modality": application.get_modality_display(),
            "term": str(application.term),
        }
