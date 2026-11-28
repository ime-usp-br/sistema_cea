from django.contrib import admin

from base.admin import ImmutableBusinessAdmin, NoDeleteAdminMixin

from .models import (
    ApplicationAttachment,
    ApplicationCatalogSelection,
    ApplicationEvent,
    CatalogOption,
    ServiceApplication,
)


class ApplicationCatalogSelectionInline(admin.TabularInline):
    model = ApplicationCatalogSelection
    extra = 0
    autocomplete_fields = ("option",)
    can_delete = False

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class ApplicationAttachmentInline(admin.TabularInline):
    model = ApplicationAttachment
    extra = 0
    can_delete = False
    readonly_fields = ("file_asset", "created_at")

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(CatalogOption)
class CatalogOptionAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ("code", "label", "category", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("code", "label")


@admin.register(ServiceApplication)
class ServiceApplicationAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "protocol",
        "term",
        "owner",
        "modality",
        "lifecycle_status",
        "payment_state",
        "dataset_audit_required",
        "origin",
        "created_at",
    )
    list_filter = ("modality", "lifecycle_status", "origin", "dataset_audit_required")
    search_fields = ("protocol", "researcher_name", "contact_email", "tax_id")
    readonly_fields = (
        "protocol",
        "modality",
        "lifecycle_status",
        "payment_state",
        "dataset_audit_required",
        "dataset_audit_state",
        "origin",
        "created_at",
        "updated_at",
    )
    inlines = [ApplicationCatalogSelectionInline, ApplicationAttachmentInline]


@admin.register(ApplicationCatalogSelection)
class ApplicationCatalogSelectionAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ("application", "option", "other_text")
    list_filter = ("option__category",)
    autocomplete_fields = ("application", "option")


@admin.register(ApplicationAttachment)
class ApplicationAttachmentAdmin(NoDeleteAdminMixin, admin.ModelAdmin):
    list_display = ("application", "file_asset", "description", "created_at")
    autocomplete_fields = ("application", "file_asset")


@admin.register(ApplicationEvent)
class ApplicationEventAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = ("application", "event_code", "occurred_at", "actor")
    list_filter = ("event_code", "occurred_at")
    search_fields = ("application__protocol", "event_code")
    readonly_fields = (
        "application",
        "event_code",
        "actor",
        "occurred_at",
        "metadata",
    )
