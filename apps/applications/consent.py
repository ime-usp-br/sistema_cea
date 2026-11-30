"""Autorização de uso didático: texto, versão, hash e base legal (RGN-012).

A autorização é condição para concluir a inscrição (risco aceito ``RRS-003``),
mas o tratamento correspondente não se apoia em consentimento: usa a base
legal do art. 7º, § 3º, da LGPD (estudos por órgão de pesquisa). O texto aceito
é versionado e o SHA-256 do conteúdo é persistido junto da inscrição para
provar qual redação foi aceita.

TODO(AI-Assumption): o artigo da LGPD e o texto jurídico devem ser validados
pelo DPO/Encarregado antes do uso em produção.
"""

from __future__ import annotations

import hashlib

DATA_USE_AUTHORIZATION_VERSION = "2.0"

DATA_USE_LEGAL_BASIS = (
    "Art. 7º, § 3º, da Lei nº 13.709/2018 (LGPD) — tratamento para fins de "
    "estudo por órgão de pesquisa, com anonimização sempre que possível."
)

DATA_USE_AUTHORIZATION_TEXT = (
    "Autorizo a utilização dos dados para fins didáticos e/ou ilustração de "
    "métodos estatísticos em artigos científicos, desde que sejam apresentados "
    "em simpósios ou publicações com maior concentração na área de Estatística. "
    "Em qualquer circunstância, a fonte será citada explicitamente."
)


def authorization_hash(text: str = DATA_USE_AUTHORIZATION_TEXT) -> str:
    """Retorna o SHA-256 (hex) do texto normativo da autorização."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


DATA_USE_AUTHORIZATION_HASH = authorization_hash()
