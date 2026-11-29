from django.contrib import admin

from base.admin import ImmutableBusinessAdmin

from .models import (
    FeeRequirement,
    FeeWaiver,
    ManualPaymentConfirmation,
    PaymentInstrument,
    RefundRequest,
)


class PaymentInstrumentInline(admin.TabularInline):
    model = PaymentInstrument
    extra = 0
    can_delete = False
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class FeeWaiverInline(admin.StackedInline):
    """Trilha de isenção somente leitura na ficha da taxa."""

    model = FeeWaiver
    extra = 0
    can_delete = False
    readonly_fields = (
        "authority",
        "percentage",
        "amount",
        "justification",
        "granted_by",
        "granted_at",
        "updated_at",
    )

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(FeeRequirement)
class FeeRequirementAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "application",
        "fee_type",
        "base_amount",
        "adjustment_amount",
        "amount",
        "is_waived",
        "created_at",
    )
    list_filter = ("fee_type", "is_waived")
    search_fields = ("application__protocol",)
    readonly_fields = (
        "base_amount",
        "adjustment_amount",
        "amount",
        "is_waived",
        "waiver_reason",
        "created_at",
        "updated_at",
    )
    inlines = [PaymentInstrumentInline, FeeWaiverInline]


@admin.register(PaymentInstrument)
class PaymentInstrumentAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "fee_requirement",
        "method",
        "state",
        "amount",
        "active_unique_fee_token",
        "paid_at",
        "created_at",
    )
    list_filter = ("method", "state")
    search_fields = ("fee_requirement__application__protocol",)
    readonly_fields = (
        "state",
        "amount",
        "active_unique_fee_token",
        "paid_at",
        "created_at",
        "updated_at",
    )


@admin.register(ManualPaymentConfirmation)
class ManualPaymentConfirmationAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = ("id", "payment_instrument", "confirmed_by", "confirmed_at")
    list_filter = ("confirmed_at",)
    readonly_fields = ("created_at",)


@admin.register(RefundRequest)
class RefundRequestAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "application",
        "status",
        "amount",
        "requested_by",
        "approved_by",
        "executed_by",
        "created_at",
    )
    list_filter = ("status",)
    search_fields = ("application__protocol",)
    readonly_fields = ("status", "amount", "created_at", "updated_at")
