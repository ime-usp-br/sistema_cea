from django.contrib import admin

from base.admin import ImmutableBusinessAdmin

from .models import PixPaymentInstrument, PixWebhookEvent


@admin.register(PixPaymentInstrument)
class PixPaymentInstrumentAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "pix_reference",
        "payment_instrument",
        "external_status",
        "generated_at",
        "expires_at",
        "paid_at",
    )
    list_filter = ("external_status", "generated_at")
    search_fields = ("pix_reference", "payer_name", "payer_tax_id")
    readonly_fields = ("external_status", "paid_at", "created_at", "updated_at")


@admin.register(PixWebhookEvent)
class PixWebhookEventAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = ("id", "pix_reference", "token_valid", "processed", "received_at")
    list_filter = ("token_valid", "processed", "received_at")
    search_fields = ("pix_reference",)
    readonly_fields = ("received_at",)
