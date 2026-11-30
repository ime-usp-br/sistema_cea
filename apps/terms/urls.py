from django.urls import path

from .views import (
    AcademicTermCreateView,
    AcademicTermExtendWindowView,
    AcademicTermListView,
    AcademicTermMigratePendingView,
    AcademicTermSetCurrentView,
    AcademicTermUpdateView,
)

app_name = "terms"

urlpatterns = [
    path("semestres/", AcademicTermListView.as_view(), name="list"),
    path("semestres/novo/", AcademicTermCreateView.as_view(), name="create"),
    path(
        "semestres/<int:pk>/editar/",
        AcademicTermUpdateView.as_view(),
        name="update",
    ),
    path(
        "semestres/<int:pk>/vigente/",
        AcademicTermSetCurrentView.as_view(),
        name="set_current",
    ),
    path(
        "semestres/<int:pk>/prorrogar/",
        AcademicTermExtendWindowView.as_view(),
        name="extend_window",
    ),
    path(
        "semestres/<int:pk>/migrar-pendentes/",
        AcademicTermMigratePendingView.as_view(),
        name="migrate_pending",
    ),
]
