import hashlib
import tempfile
from datetime import date

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from applications.factories import build_valid_form_payload
from applications.forms import ApplicationForm
from applications.models import CatalogOption, ServiceApplication
from applications.services import ApplicationSubmissionService, ProtocolGenerator
from applications.validators import validate_br_tax_id
from files.models import FileAsset
from terms.models import AcademicTerm
from users.models import User


class FixedProtocolGenerator(ProtocolGenerator):
    def __init__(self, protocols: list[str]) -> None:
        self.protocols = list(protocols)

    def generate(self) -> str:
        return self.protocols.pop(0)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="cea-media-"))
class ApplicationScenarioTests(TestCase):
    def setUp(self) -> None:
        self.user = User.objects.create_user(
            username="candidate1",
            email="candidate1@example.com",
            password="pass",
        )
        self.other_user = User.objects.create_user(
            username="candidate2",
            email="candidate2@example.com",
            password="pass",
        )
        self.term = AcademicTerm.objects.create(
            year=2026,
            period="first",
            submission_start_date=date(2020, 1, 1),
            submission_end_date=date(2099, 12, 31),
        )

    def login(self) -> None:
        self.client.force_login(self.user)

    def post_application(self, *, modality: str = "project", data=None, files=None):
        # Base 100% válida (dados sintéticos Faker) conforme as regras de
        # validação vigentes; `data` sobrescreve campos pontualmente.
        payload = build_valid_form_payload(modality=modality, term_pk=self.term.pk)
        payload.update(data or {})
        if files:
            payload.update(files)
        return self.client.post(reverse("applications:create"), payload)

    def create_application(self, *, modality: str = "consultation", **kwargs) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.user,
            modality=modality,
            researcher_name="Maria Pesquisadora",
            contact_email="maria@example.com",
            **kwargs,
        )

    def test_TS_APP_001_painel_mostra_apenas_inscricoes_proprias(self) -> None:
        own = self.create_application(modality="project")
        other = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.other_user,
            modality="consultation",
            researcher_name="João Pesquisador",
            contact_email="joao@example.com",
        )
        imported = ServiceApplication.all_objects.create(
            term=self.term,
            owner=None,
            protocol="123456789",
            modality="project",
            lifecycle_status=ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
            origin=ServiceApplication.Origin.IMPORTED,
            researcher_name="Importado",
            contact_email="importado@example.com",
        )
        self.login()
        response = self.client.get(reverse("applications:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.protocol)
        self.assertNotContains(response, other.protocol)
        self.assertNotContains(response, imported.protocol)
        self.assertQuerySetEqual(ServiceApplication.objects.filter(owner=self.user), [own])

    def test_TS_APP_002_criacao_projeto_por_candidato(self) -> None:
        self.login()
        response = self.post_application(modality="project")
        application = ServiceApplication.objects.get()
        self.assertRedirects(
            response,
            reverse("applications:detail", args=[application.protocol]),
        )
        self.assertEqual(application.origin, ServiceApplication.Origin.CREATED_PORTAL)
        self.assertEqual(application.owner, self.user)
        self.assertEqual(application.modality, ServiceApplication.Modality.PROJECT)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )
        self.assertTrue(application.dataset_audit_required)

    def test_TS_APP_003_criacao_consulta_por_candidato(self) -> None:
        self.login()
        response = self.post_application(modality="consultation")
        application = ServiceApplication.objects.get()
        self.assertRedirects(
            response,
            reverse("applications:detail", args=[application.protocol]),
        )
        self.assertEqual(application.modality, ServiceApplication.Modality.CONSULTATION)
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        )
        self.assertFalse(application.dataset_audit_required)

    def test_TS_APP_004_protocolo_unico_com_9_digitos(self) -> None:
        first = self.create_application(modality="project")
        self.assertEqual(len(first.protocol), 9)
        self.assertRegex(first.protocol, r"^\d{9}$")

        colliding = FixedProtocolGenerator([first.protocol, "000000001"])
        service = ApplicationSubmissionService(protocol_generator=colliding)
        second = service.create_application(
            term=self.term,
            owner=self.user,
            modality="project",
            researcher_name="Maria Pesquisadora",
            contact_email="maria@example.com",
        )
        self.assertEqual(second.protocol, "000000001")
        self.assertNotEqual(second.protocol, first.protocol)
        self.assertEqual(ServiceApplication.objects.all_with_deleted().count(), 2)

    def test_TS_APP_005_campos_obrigatorios(self) -> None:
        form = ApplicationForm(data={})
        self.assertFalse(form.is_valid())
        self.assertIn("term", form.errors)
        self.assertIn("modality", form.errors)
        self.assertIn("researcher_name", form.errors)
        self.assertIn("contact_email", form.errors)

        self.login()
        response = self.post_application(data={"researcher_name": "", "contact_email": ""})
        self.assertEqual(response.status_code, 200)
        self.assertIn("researcher_name", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TS_APP_006_validacao_de_cpf_cnpj(self) -> None:
        self.assertEqual(validate_br_tax_id("529.982.247-25"), "52998224725")
        self.assertEqual(validate_br_tax_id("11.222.333/0001-81"), "11222333000181")
        with self.assertRaises(ValidationError):
            validate_br_tax_id("111.111.111-11")
        with self.assertRaises(ValidationError):
            validate_br_tax_id("11.222.333/0001-00")

        self.login()
        response = self.post_application(
            modality="consultation",
            data={"tax_id": "529.982.247-25"},
        )
        application = ServiceApplication.objects.get()
        self.assertEqual(application.tax_id, "52998224725")

        response = self.post_application(
            modality="consultation",
            data={"tax_id": "111.111.111-11"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("tax_id", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 1)

    def test_TS_APP_007_opcoes_de_catalogo_com_outro(self) -> None:
        self.assertEqual(CatalogOption.objects.filter(category="institutional_tie").count(), 4)
        self.assertEqual(CatalogOption.objects.filter(category="project_purpose").count(), 6)
        self.assertEqual(CatalogOption.objects.filter(category="knowledge_area").count(), 5)
        self.assertEqual(CatalogOption.objects.filter(category="funding_agency").count(), 4)

        student = CatalogOption.objects.get(category="institutional_tie", code="student")
        other = CatalogOption.objects.get(category="institutional_tie", code="other")

        self.login()

        # Regra de exclusividade por seção: Estudante + Outro são rejeitados.
        response = self.post_application(
            modality="project",
            data={"catalog_options": [str(student.pk), str(other.pk)]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("catalog_options", response.context["form"].errors)
        self.assertEqual(ServiceApplication.objects.count(), 0)

        # Selecionar apenas "Outro" sem texto complementar exige preenchimento.
        response = self.post_application(
            modality="project",
            data={
                "catalog_options": [str(other.pk)],
                "catalog_other_text": "",
                "catalog_other_text_institutional_tie": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            "catalog_other_text_institutional_tie",
            response.context["form"].errors,
        )
        self.assertEqual(ServiceApplication.objects.count(), 0)

        # Selecionar apenas "Outro" com texto é aceito e salva other_text.
        response = self.post_application(
            modality="project",
            data={
                "catalog_options": [str(other.pk)],
                "catalog_other_text": "",
                "catalog_other_text_institutional_tie": "Outro vínculo institucional",
            },
        )
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        selections = application.catalog_selections.all()
        self.assertEqual(selections.count(), 1)
        self.assertEqual(selections.get(option=other).other_text, "Outro vínculo institucional")

    def test_TS_APP_007_outro_em_duas_secoes_salva_textos_independentes(self) -> None:
        institutional = CatalogOption.objects.get(
            category="institutional_tie", code="other"
        )
        funding = CatalogOption.objects.get(category="funding_agency", code="other")
        self.login()

        response = self.post_application(
            modality="consultation",
            data={
                "catalog_options": [str(institutional.pk), str(funding.pk)],
                "catalog_other_text": "",
                "catalog_other_text_institutional_tie": "Vínculo externo",
                "catalog_other_text_funding_agency": "Financiamento próprio",
            },
        )
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        texts = {
            selection.option.category: selection.other_text
            for selection in application.catalog_selections.all()
        }
        self.assertEqual(texts["institutional_tie"], "Vínculo externo")
        self.assertEqual(texts["funding_agency"], "Financiamento próprio")

    def test_TS_APP_008_anexos_de_inscricao(self) -> None:
        self.login()
        files = [
            SimpleUploadedFile("anexo1.txt", b"conteudo 1", content_type="text/plain"),
            SimpleUploadedFile("anexo2.txt", b"conteudo 2", content_type="text/plain"),
        ]
        response = self.post_application(modality="project", files={"attachments": files})
        self.assertEqual(response.status_code, 302)
        application = ServiceApplication.objects.get()
        self.assertEqual(FileAsset.objects.count(), 2)
        self.assertEqual(application.attachments.count(), 2)
        asset = FileAsset.objects.get(original_filename="anexo1.txt")
        self.assertEqual(asset.purpose, FileAsset.Purpose.APPLICATION_ATTACHMENT)
        self.assertEqual(asset.application_id, application.pk)
        self.assertEqual(asset.uploaded_by_id, self.user.pk)
        self.assertEqual(asset.size_bytes, len(b"conteudo 1"))
        self.assertEqual(asset.sha256_checksum, hashlib.sha256(b"conteudo 1").hexdigest())

    def test_TS_APP_009_anexos_acima_do_limite(self) -> None:
        self.login()
        big = SimpleUploadedFile(
            "grande.bin",
            b"x" * (8 * 1024 * 1024 + 1),
            content_type="application/octet-stream",
        )
        response = self.post_application(modality="project", files={"attachments": [big]})
        self.assertEqual(response.status_code, 200)
        self.assertIn("attachments", response.context["form"].errors)
        self.assertEqual(FileAsset.objects.count(), 0)
        self.assertEqual(ServiceApplication.objects.count(), 0)

    def test_TS_APP_010_exclusao_logica(self) -> None:
        application = self.create_application(modality="consultation")
        application.soft_delete()
        self.assertIsNotNone(application.soft_deleted_at)
        self.assertNotIn(application, ServiceApplication.objects.all())
        self.assertIn(application, ServiceApplication.objects.all_with_deleted())
        application.restore()
        self.assertIsNone(application.soft_deleted_at)
        self.assertIn(application, ServiceApplication.objects.all())

    def test_TS_APP_011_lista_todas_inscricoes_requer_secretaria(self) -> None:
        self.client.force_login(self.user)
        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 403)

        own = self.create_application(modality="project")
        other = ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.other_user,
            modality="consultation",
            researcher_name="Outra Pesquisadora",
            contact_email="outra@example.com",
        )
        secretariat = User.objects.create_user(
            username="secretaria1",
            email="secretaria1@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.client.force_login(secretariat)
        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, own.protocol)
        self.assertContains(response, other.protocol)


class ApplicationAdminViewsTests(TestCase):
    """Testes das views administrativas novas: lista por semestre, mudança de
    modalidade e exclusão lógica (soft delete)."""

    def setUp(self) -> None:
        self.term1 = AcademicTerm.objects.create(year=2026, period="first")
        self.term2 = AcademicTerm.objects.create(year=2026, period="second")
        self.candidate = User.objects.create_user(
            username="candidate_admin",
            email="candidate_admin@example.com",
            password="pass",
        )
        self.secretariat = User.objects.create_user(
            username="secretaria_admin",
            email="secretaria_admin@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )

    def _create(self, term: AcademicTerm) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=term,
            owner=self.candidate,
            modality="project",
            researcher_name="Maria Pesquisadora",
            contact_email="maria@example.com",
        )

    # TST-APP-046
    def test_application_list_filtra_por_semestre(self) -> None:
        in_term1 = self._create(self.term1)
        in_term2 = self._create(self.term2)
        self.client.force_login(self.secretariat)

        # Sem parâmetro, o default é o semestre atual (segundo de 2026).
        default_response = self.client.get(reverse("applications:list"))
        self.assertEqual(default_response.status_code, 200)
        self.assertContains(default_response, in_term2.protocol)
        self.assertNotContains(default_response, in_term1.protocol)

        all_response = self.client.get(reverse("applications:list"), {"term": "all"})
        self.assertEqual(all_response.status_code, 200)
        self.assertContains(all_response, in_term1.protocol)
        self.assertContains(all_response, in_term2.protocol)

        filtered = self.client.get(
            reverse("applications:list"), {"term": self.term1.pk}
        )
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, in_term1.protocol)
        self.assertNotContains(filtered, in_term2.protocol)

    # TST-APP-047
    def test_application_list_exige_secretaria(self) -> None:
        self.client.force_login(self.candidate)
        response = self.client.get(reverse("applications:list"))
        self.assertEqual(response.status_code, 403)

    # TST-APP-048
    def test_application_modality_change_view(self) -> None:
        application = self._create(self.term1)
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("applications:modality_change", args=[application.protocol])
        )
        self.assertRedirects(
            response, reverse("applications:detail", args=[application.protocol])
        )
        application.refresh_from_db()
        self.assertEqual(
            application.modality, ServiceApplication.Modality.CONSULTATION
        )

    # TST-APP-049
    def test_application_delete_view_soft_delete(self) -> None:
        application = self._create(self.term1)
        self.client.force_login(self.secretariat)
        response = self.client.post(
            reverse("applications:delete", args=[application.protocol]),
            {"reason": "Limpeza administrativa de teste."},
        )
        self.assertRedirects(response, reverse("applications:list"))
        application.refresh_from_db()
        self.assertIsNotNone(application.soft_deleted_at)
        self.assertNotIn(application, ServiceApplication.objects.all())
        self.assertIn(application, ServiceApplication.objects.all_with_deleted())

    # TST-APP-050
    def test_application_delete_view_exige_secretaria(self) -> None:
        application = self._create(self.term1)
        self.client.force_login(self.candidate)
        response = self.client.post(
            reverse("applications:delete", args=[application.protocol])
        )
        self.assertEqual(response.status_code, 403)
        application.refresh_from_db()
        self.assertIsNone(application.soft_deleted_at)
