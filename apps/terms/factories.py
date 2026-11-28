from datetime import date

import factory

from .models import AcademicTerm


class AcademicTermFactory(factory.django.DjangoModelFactory[AcademicTerm]):
    class Meta:
        model = AcademicTerm

    year = factory.Sequence(lambda n: 2025 + n)
    period = factory.Iterator([AcademicTerm.Period.FIRST, AcademicTerm.Period.SECOND])
    # Janela de inscrição ampla por padrão: testes que exercitam janelas
    # específicas sobrescrevem as datas explicitamente.
    submission_start_date = date(2020, 1, 1)
    submission_end_date = date(2099, 12, 31)
