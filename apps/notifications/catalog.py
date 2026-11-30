"""Catálogo versionado de notificações obrigatórias (RGN-009/DOS-024).

O catálogo é a fonte de verdade para classificar um template como obrigatório.
Somente notificações de **decisão** e de **cobrança** são obrigatórias; as
demais são *best-effort*. A classificação é explícita: um código desconhecido é
tratado como não obrigatório, nunca inferido por prefixo ou heurística.
"""

from __future__ import annotations

CATALOG_VERSION = 1

# Teto de execuções do envio (tentativa inicial + retries) para obrigatórias.
MAX_ATTEMPTS = 5

# Backoff exponencial com teto, em segundos: 30, 60, 120, 240, ... até 1800.
BACKOFF_BASE_SECONDS = 30
BACKOFF_CAP_SECONDS = 1800

# Catálogo explícito de todos os templates conhecidos na versão 1.
# True = obrigatório (decisão/cobrança), False = informativo (best-effort).
TEMPLATE_CATALOG: dict[str, bool] = {
    # Informativos / operacionais (best-effort).
    "account_created": False,
    "application_submitted_candidate": False,
    "application_submitted_center": False,
    "audit_selection_invitation": False,
    "bank_slip_generation_failure": False,
    "consultation_canceled": False,
    "consultation_scheduled": False,
    "dataset_correction_requested": False,
    "dataset_rejected_secretariat": False,
    "email_verification": False,
    "legacy_claim_code": False,
    "screening_canceled": False,
    "screening_scheduled": False,
    # Decisões acadêmicas.
    "dataset_approved": True,
    "dataset_rejected": True,
    "final_decision_approved_consultation": True,
    "final_decision_approved_project": True,
    "final_decision_not_approved": True,
    "screening_decision": True,
    "consultation_decision": True,
    # Cobrança e efeitos financeiros.
    "payment_created": True,
    "payment_confirmed": True,
    "overdue_payment_reminder": True,
    "payment_failure_regenerated": True,
    "payment_slip_regenerated": True,
    "service_modality_changed": True,
}

MANDATORY_TEMPLATE_CODES = frozenset(
    code for code, mandatory in TEMPLATE_CATALOG.items() if mandatory
)


def is_mandatory(template_code: str | None) -> bool:
    """Classifica o template pelo catálogo explícito, sem inferência implícita."""
    if not template_code:
        return False
    return TEMPLATE_CATALOG.get(template_code, False)


def retry_backoff_seconds(attempts: int) -> int:
    """Backoff exponencial com teto para a tentativa que falhou (1-based)."""
    exponent = max(int(attempts), 1) - 1
    return min(BACKOFF_BASE_SECONDS * (2**exponent), BACKOFF_CAP_SECONDS)
