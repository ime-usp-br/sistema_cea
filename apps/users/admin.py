from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (
    AdminCodpesApproval,
    IdentityProviderLink,
    SecurityAccessLog,
    User,
)


def _is_administrator(user: object) -> bool:
    return bool(
        getattr(user, "is_authenticated", False)
        and (
            getattr(user, "is_superuser", False)
            or getattr(user, "role", None) == User.Role.ADMINISTRATOR
        )
    )


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ("full_name", "codpes", "email", "role")
    list_filter = ("role", "is_staff", "is_superuser", "is_email_verified")
    search_fields = ("username", "full_name", "email", "codpes")
    radio_fields = {"role": admin.HORIZONTAL}
    fieldsets = tuple(UserAdmin.fieldsets or ()) + (
        (
            "Perfil",
            {"fields": ("role", "full_name", "tax_id", "codpes", "is_email_verified", "email_verified_at")},
        ),
    )
    add_fieldsets = tuple(UserAdmin.add_fieldsets or ()) + (
        ("Perfil", {"fields": ("role", "full_name", "tax_id", "codpes", "is_email_verified")}),
    )


@admin.register(IdentityProviderLink)
class IdentityProviderLinkAdmin(admin.ModelAdmin):
    list_display = ("user", "provider", "external_id", "external_email", "linked_at")
    list_filter = ("provider",)
    search_fields = ("user__username", "user__email", "external_id", "external_email")


@admin.register(AdminCodpesApproval)
class AdminCodpesApprovalAdmin(admin.ModelAdmin):
    list_display = (
        "codpes",
        "approver",
        "second_factor_kind",
        "approved_at",
        "expires_at",
    )
    list_filter = ("second_factor_kind",)
    search_fields = ("codpes",)
    readonly_fields = (
        "codpes",
        "approver",
        "second_factor_kind",
        "second_factor_hash",
        "payload_hash",
        "reason",
        "approved_at",
        "expires_at",
        "created_at",
    )

    def has_module_permission(self, request):
        return _is_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return _is_administrator(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SecurityAccessLog)
class SecurityAccessLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "event", "actor", "codpes", "path", "method")
    list_filter = ("event", "method")
    search_fields = ("codpes", "path")
    readonly_fields = (
        "actor",
        "event",
        "codpes",
        "path",
        "method",
        "ip_address",
        "detail",
        "created_at",
    )

    def has_module_permission(self, request):
        return _is_administrator(request.user)

    def has_view_permission(self, request, obj=None):
        return _is_administrator(request.user)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
