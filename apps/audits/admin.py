from django.contrib import admin

from base.admin import ImmutableBusinessAdmin

from .models import (
    DatasetAuditResolution,
    DatasetAuditReview,
    DatasetAuditSubmission,
)


class DatasetAuditReviewInline(admin.StackedInline):
    model = DatasetAuditReview
    extra = 0
    readonly_fields = ("reviewed_at", "created_at")


class DatasetAuditResolutionInline(admin.StackedInline):
    model = DatasetAuditResolution
    extra = 0
    readonly_fields = ("decided_at", "created_at")


@admin.register(DatasetAuditSubmission)
class DatasetAuditSubmissionAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "application",
        "submitted_by",
        "submission_channel",
        "state",
        "submitted_at",
    )
    list_filter = ("submission_channel", "state", "submitted_at")
    search_fields = ("application__protocol", "external_url", "note")
    readonly_fields = ("state", "submitted_at", "created_at", "updated_at")
    inlines = [DatasetAuditReviewInline, DatasetAuditResolutionInline]


@admin.register(DatasetAuditReview)
class DatasetAuditReviewAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = ("id", "submission", "reviewer", "outcome", "reviewed_at")
    list_filter = ("outcome", "reviewed_at")
    readonly_fields = ("outcome", "created_at")


@admin.register(DatasetAuditResolution)
class DatasetAuditResolutionAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "submission",
        "application",
        "resolution",
        "target_term",
        "decided_by",
        "decided_at",
    )
    list_filter = ("resolution", "decided_at")
    readonly_fields = ("resolution", "created_at")
