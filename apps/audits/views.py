from __future__ import annotations

import logging
from typing import cast

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from applications.access_log import record_read_access
from applications.models import ServiceApplication
from base.errors import public_domain_error, user_facing_error
from users.mixins import RoleRequiredMixin
from users.models import User

from .forms import DatasetReviewForm, DatasetSubmissionForm
from .models import DatasetAuditReview, DatasetAuditSubmission
from .services import DatasetAuditError, DatasetAuditService

logger = logging.getLogger(__name__)
_service = DatasetAuditService()


class DatasetSubmitView(LoginRequiredMixin, View):
    """Candidato envia/corrige os dados para auditoria."""

    template_name = "audits/submission_form.html"

    def get_application(self, request, protocol: str) -> ServiceApplication:
        user = cast(User, request.user)
        return get_object_or_404(
            ServiceApplication, protocol=protocol, owner=user
        )

    def get(self, request, protocol: str):
        application = self.get_application(request, protocol)
        form = DatasetSubmissionForm()
        return render(
            request,
            self.template_name,
            {"application": application, "form": form},
        )

    def post(self, request, protocol: str):
        application = self.get_application(request, protocol)
        form = DatasetSubmissionForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {"application": application, "form": form},
                status=400,
            )
        try:
            _service.submit_dataset(
                application=application,
                submitted_by=cast(User, request.user),
                channel=form.cleaned_data["channel"],
                uploaded_file=form.cleaned_data.get("file"),
                external_url=form.cleaned_data.get("external_url") or None,
                external_link_declaration=form.cleaned_data.get(
                    "external_link_declaration", False
                ),
                desidentification_declared=form.cleaned_data.get(
                    "desidentification_declared", False
                ),
                note=form.cleaned_data.get("note") or None,
            )
        except Exception as exc:  # noqa: BLE001 - erro exibido como mensagem
            form.add_error(
                None,
                public_domain_error(exc)
                if isinstance(exc, DatasetAuditError)
                else user_facing_error(exc),
            )
            return render(
                request,
                self.template_name,
                {"application": application, "form": form},
                status=400,
            )
        return redirect("applications:detail", protocol=application.protocol)


class AuditSelectionListView(RoleRequiredMixin, View):
    """Secretaria seleciona, em levas, inscrições elegíveis para auditoria."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "audits/selection_list.html"

    def get(self, request):
        eligible = (
            ServiceApplication.objects.select_related("term", "owner")
            .filter(
                lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION,
                modality=ServiceApplication.Modality.PROJECT,
            )
            .order_by("term__year", "term__period", "created_at")
        )
        already_selected = (
            ServiceApplication.objects.select_related("term", "owner")
            .filter(dataset_audit_state__isnull=False)
            .exclude(
                lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
            )
            .order_by("-audit_selection_batch", "-selected_for_audit_at")[:50]
        )
        return render(
            request,
            self.template_name,
            {"eligible": eligible, "already_selected": already_selected},
        )


class AuditSelectionActionView(RoleRequiredMixin, View):
    """Seleciona a leva submetida pela Secretaria (POST + CSRF)."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})

    def post(self, request):
        raw_ids = request.POST.getlist("application_ids")
        try:
            ids = [int(value) for value in raw_ids if str(value).isdigit()]
        except (TypeError, ValueError):
            ids = []
        if not ids:
            messages.error(request, "Selecione ao menos uma inscrição para auditoria.")
            return redirect("audits:selection")
        applications = ServiceApplication.objects.filter(pk__in=ids)
        try:
            selected = _service.select_for_audit(
                applications=applications, selected_by=cast(User, request.user)
            )
        except DatasetAuditError as exc:
            messages.error(request, public_domain_error(exc))
        except Exception as exc:  # noqa: BLE001 - erro exibido como mensagem
            messages.error(
                request,
                public_domain_error(exc)
                if isinstance(exc, DatasetAuditError)
                else user_facing_error(exc),
            )
        else:
            messages.success(
                request,
                f"{len(selected)} inscrição(ões) selecionada(s) para auditoria.",
            )
        return redirect("audits:selection")


class TeacherReviewQueueView(RoleRequiredMixin, View):
    """Fila de submissões pendentes de análise docente."""

    allowed_roles = frozenset(
        {User.Role.TEACHER, User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
    )
    template_name = "audits/teacher_queue.html"

    def get(self, request):
        submissions = (
            DatasetAuditSubmission.objects.select_related("application", "submitted_by")
            .filter(
                is_current=True,
                application__soft_deleted_at__isnull=True,
                application__lifecycle_status=(
                    ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW
                ),
            )
            .order_by("-submitted_at")
        )
        record_read_access(
            actor=request.user,
            request=request,
            object_type="dataset_audit_queue",
            object_id="list",
            path=request.path,
        )
        return render(request, self.template_name, {"submissions": submissions})


class SubmissionFileDownloadView(RoleRequiredMixin, View):
    """Docente/secretaria baixa o arquivo enviado na submissão."""

    allowed_roles = frozenset(
        {User.Role.TEACHER, User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
    )

    def get(self, request, submission_id: int):
        submission = get_object_or_404(
            DatasetAuditSubmission.objects.select_related(
                "file_asset", "application"
            ).filter(application__soft_deleted_at__isnull=True),
            pk=submission_id,
        )
        asset = submission.file_asset
        if asset is None:
            raise Http404("Esta submissão não possui arquivo para download.")
        try:
            handle = default_storage.open(asset.storage_key, "rb")
        except FileNotFoundError as exc:
            logger.warning(
                "Arquivo de auditoria ausente: submission=%s asset=%s key=%s",
                submission.pk,
                asset.pk,
                asset.storage_key,
            )
            raise Http404("Arquivo não encontrado.") from exc
        record_read_access(
            actor=request.user,
            request=request,
            object_type="dataset_audit_submission",
            object_id=submission.pk,
            path=request.path,
        )
        return FileResponse(
            handle,
            content_type=asset.content_type or "application/octet-stream",
            as_attachment=True,
            filename=asset.original_filename,
        )


class SubmissionReviewView(RoleRequiredMixin, View):
    """Docente revisa uma submissão específica."""

    allowed_roles = frozenset(
        {User.Role.TEACHER, User.Role.SECRETARIAT, User.Role.ADMINISTRATOR}
    )
    template_name = "audits/review_form.html"

    def get_submission(self, submission_id: int) -> DatasetAuditSubmission:
        submission = get_object_or_404(
            DatasetAuditSubmission.objects.select_related(
                "application", "submitted_by", "file_asset"
            ).filter(application__soft_deleted_at__isnull=True),
            pk=submission_id,
        )
        if not submission.is_current:
            raise Http404("Submissão não é a vigente.")
        if submission.application.lifecycle_status != (
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_REVIEW
        ):
            raise Http404("Submissão não está pendente de análise.")
        return submission

    def get(self, request, submission_id: int):
        submission = self.get_submission(submission_id)
        form = DatasetReviewForm()
        return render(
            request, self.template_name, {"submission": submission, "form": form}
        )

    def post(self, request, submission_id: int):
        submission = self.get_submission(submission_id)
        form = DatasetReviewForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {"submission": submission, "form": form},
                status=400,
            )
        try:
            _service.review_submission(
                submission=submission,
                reviewer=cast(User, request.user),
                outcome=form.cleaned_data["outcome"],
                note=form.cleaned_data.get("note") or None,
            )
        except Exception as exc:  # noqa: BLE001 - erro exibido como mensagem
            form.add_error(
                None,
                public_domain_error(exc)
                if isinstance(exc, DatasetAuditError)
                else user_facing_error(exc),
            )
            return render(
                request,
                self.template_name,
                {"submission": submission, "form": form},
                status=400,
            )
        return redirect("audits:teacher_queue")


class CorrectiveReviewView(RoleRequiredMixin, View):
    """Secretaria/Administração corrige a revisão vigente, preservando-a."""

    allowed_roles = frozenset({User.Role.SECRETARIAT, User.Role.ADMINISTRATOR})
    template_name = "audits/corrective_review_form.html"

    def get_submission(self, submission_id: int) -> DatasetAuditSubmission:
        return get_object_or_404(
            DatasetAuditSubmission.objects.select_related(
                "application", "submitted_by", "file_asset"
            ).filter(application__soft_deleted_at__isnull=True),
            pk=submission_id,
        )

    @staticmethod
    def _current_review(
        submission: DatasetAuditSubmission,
    ) -> DatasetAuditReview | None:
        return (
            submission.reviews.filter(is_current=True)
            .order_by("-revision_number", "-reviewed_at", "-pk")
            .first()
        )

    def get(self, request, submission_id: int):
        submission = self.get_submission(submission_id)
        form = DatasetReviewForm()
        return render(
            request,
            self.template_name,
            {
                "submission": submission,
                "previous_review": self._current_review(submission),
                "form": form,
            },
        )

    def post(self, request, submission_id: int):
        submission = self.get_submission(submission_id)
        form = DatasetReviewForm(request.POST)
        if not form.is_valid():
            return render(
                request,
                self.template_name,
                {
                    "submission": submission,
                    "previous_review": self._current_review(submission),
                    "form": form,
                },
                status=400,
            )
        try:
            _service.correct_review(
                submission=submission,
                reviewer=cast(User, request.user),
                outcome=form.cleaned_data["outcome"],
                note=form.cleaned_data.get("note") or None,
            )
        except Exception as exc:  # noqa: BLE001 - erro exibido como mensagem
            form.add_error(
                None,
                public_domain_error(exc)
                if isinstance(exc, DatasetAuditError)
                else user_facing_error(exc),
            )
            return render(
                request,
                self.template_name,
                {
                    "submission": submission,
                    "previous_review": self._current_review(submission),
                    "form": form,
                },
                status=400,
            )
        messages.success(
            request,
            "Revisão corrigida. A inscrição foi reaberta para nova análise.",
        )
        return redirect("audits:teacher_queue")
