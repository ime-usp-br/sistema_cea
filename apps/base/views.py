from django.contrib.auth import logout
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST


def index(request):
    if request.user.is_authenticated:
        return redirect('applications:dashboard')
    return render(request, 'base/index.html')

@require_POST
def logout_view(request):
    logout(request)
    return redirect('index')
