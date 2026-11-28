from django.contrib import admin

from base.admin import ImmutableBusinessAdmin

from .models import ConsultationMeeting, ProjectScreening


@admin.register(ProjectScreening)
class ProjectScreeningAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "application",
        "scheduled_date",
        "scheduled_time",
        "meeting_mode",
        "state",
        "decision",
        "teacher_feedback",
    )
    list_filter = ("meeting_mode", "state", "decision", "teacher_feedback", "scheduled_date")
    search_fields = ("application__protocol", "virtual_link", "place")
    readonly_fields = ("state", "decision", "teacher_feedback", "created_at", "updated_at")


@admin.register(ConsultationMeeting)
class ConsultationMeetingAdmin(ImmutableBusinessAdmin, admin.ModelAdmin):
    list_display = (
        "id",
        "application",
        "scheduled_date",
        "scheduled_time",
        "meeting_mode",
        "state",
        "decision",
        "teacher_feedback",
    )
    list_filter = ("meeting_mode", "state", "decision", "teacher_feedback", "scheduled_date")
    search_fields = ("application__protocol", "virtual_link", "place")
    readonly_fields = ("state", "decision", "teacher_feedback", "created_at", "updated_at")
