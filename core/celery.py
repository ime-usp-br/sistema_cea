import os

from celery import Celery
from celery.signals import setup_logging

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'core.settings')

app = Celery('core')

app.config_from_object('django.conf:settings', namespace='CELERY')

app.autodiscover_tasks()


@setup_logging.connect
def keep_django_logging(**_: object) -> bool:
    """Mantém o LOGGING do Django (console + arquivo rotativo) no Celery.

    Ao responder ao sinal, o Celery deixa de substituir o root logger, o que
    preserva a persistência dos logs do worker/beat no volume da stack.
    """
    return True
