from django.core.cache import cache
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import CURRENT_TERM_CACHE_KEY, TERMS_LIST_CACHE_KEY, AcademicTerm


@receiver(post_save, sender=AcademicTerm)
@receiver(post_delete, sender=AcademicTerm)
def invalidate_current_term_cache(sender, instance, **kwargs):
    """Invalida o cache do semestre vigente e da lista a cada alteração.

    A migração de inscrições ``transfer_pending`` deixou de ser automática
    (RN-006/DEC-018): é uma ação explícita da Secretaria em ``/semestres/``.
    """
    cache.delete(CURRENT_TERM_CACHE_KEY)
    cache.delete(TERMS_LIST_CACHE_KEY)
