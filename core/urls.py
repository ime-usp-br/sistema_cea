"""
URL configuration for core project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.shortcuts import redirect
from django.urls import include, path

from base.health import health_live, health_ready
from base.views import index, logout_view, privacy_notice
from users.senhaunica import safe_next_url
from users.views import UserLoginView


def _admin_login_redirect(request):
    """Em homolog/prod, o login do admin passa obrigatoriamente pela USP.

    Não existe formulário de senha local para o ``/admin/login/``: o usuário é
    redirecionado para a Senha Única preservando o destino ``next``.
    """
    nxt = safe_next_url(request, request.GET.get("next", ""))
    if nxt:
        request.session["post_login_redirect"] = nxt
    return redirect("users:senhaunica_login")


class AppUrlPasswordResetView(auth_views.PasswordResetView):
    """Injeta ``APP_URL`` no contexto do e-mail de redefinição (DTC-010).

    O link absoluto deve vir da URL canônica, nunca do Host header da
    requisição (anti Host Header Poisoning).
    """

    def form_valid(self, form):
        self.extra_email_context = {
            **(self.extra_email_context or {}),
            "app_url": settings.APP_URL,
        }
        return super().form_valid(form)


urlpatterns = [
    *(
        [path("admin/login/", _admin_login_redirect)]
        if settings.APP_ENV in {"homolog", "prod"}
        else []
    ),
    path('admin/', admin.site.urls),
    # Autenticação local (D8): login customizado (mensagem de e-mail não
    # confirmado) + fluxo de recuperação de senha do Django com templates
    # próprios em templates/registration/.
    path('auth/login/', UserLoginView.as_view(), name='login'),
    path(
        'auth/password_reset/',
        AppUrlPasswordResetView.as_view(
            template_name='registration/password_reset_form.html',
            email_template_name='registration/password_reset_email.html',
            subject_template_name='registration/password_reset_subject.txt',
        ),
        name='password_reset',
    ),
    path(
        'auth/password_reset/done/',
        auth_views.PasswordResetDoneView.as_view(
            template_name='registration/password_reset_done.html'
        ),
        name='password_reset_done',
    ),
    path(
        'auth/reset/<uidb64>/<token>/',
        auth_views.PasswordResetConfirmView.as_view(
            template_name='registration/password_reset_confirm.html'
        ),
        name='password_reset_confirm',
    ),
    path(
        'auth/reset/done/',
        auth_views.PasswordResetCompleteView.as_view(
            template_name='registration/password_reset_complete.html'
        ),
        name='password_reset_complete',
    ),
    path(
        'auth/password_change/',
        auth_views.PasswordChangeView.as_view(
            template_name='registration/password_change_form.html'
        ),
        name='password_change',
    ),
    path(
        'auth/password_change/done/',
        auth_views.PasswordChangeDoneView.as_view(
            template_name='registration/password_change_done.html'
        ),
        name='password_change_done',
    ),
    path('health/live/', health_live, name='health_live'),
    path('health/ready/', health_ready, name='health_ready'),
    path('privacidade/', privacy_notice, name='privacy'),
    path('', index, name='index'),
    path('', include('users.urls')),
    path('', include('terms.urls')),
    path('', include('applications.urls')),
    path('', include('audits.urls')),
    path('', include('payments.urls')),
    path('', include('pix.urls')),
    path('', include('bank_slips.urls')),
    path('', include('meetings.urls')),
    path('', include('documents.urls')),
    path('', include('reports.urls')),
    path('', include('imports.urls')),
    path('logout/', logout_view, name='logout'),
]
