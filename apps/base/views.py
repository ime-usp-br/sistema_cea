from django.contrib.auth import logout
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST


def index(request):
    if request.user.is_authenticated:
        return redirect('applications:dashboard')
    return render(request, 'base/index.html')


def privacy_notice(request):
    """Aviso de Privacidade institucional CEA/IME-USP (RN-040)."""
    return render(request, 'base/privacy.html')

@require_POST
def logout_view(request):
    logout(request)
    return redirect('index')
