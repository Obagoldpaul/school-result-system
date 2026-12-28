from .permissions import (
    is_admin,
    is_principal,
    is_teacher,
    is_class_teacher,
    is_student,
    is_management,
    can_manage_billing,
     user_has_permission,
)


def user_roles(request):
    user = request.user

    if not user.is_authenticated:
        return {}

    return {
        "is_admin": is_admin(user),
        "is_principal": is_principal(user),
        "is_management": is_management(user),
        "is_teacher": is_teacher(user),
        "is_class_teacher": is_class_teacher(user),
        "is_student": is_student(user),
        "can_manage_billing": can_manage_billing(user),
        "can_contact_support": user_has_permission(user, "support.contact"),
        "can_view_registrations": user_has_permission(
            user,
            "registrations.view",
        ),
    }


def announcements_preview(request):
    if not request.user.is_authenticated:
        return {}

    from announcements.models import (
        get_announcements_for_user,
        ResultPublicationNotification,
    )

    recent = list(
        get_announcements_for_user(request.user, limit=5)
    )

    result_notifications = []
    result_notification_count = 0

    if is_student(request.user):
        result_notification_queryset = (
            ResultPublicationNotification.objects.filter(
                recipient=request.user,
                term__session__school=request.user.school,
                read_at__isnull=True,
            ).select_related(
                "term",
                "term__session",
            )
        )

        result_notification_count = (
            result_notification_queryset.count()
        )

        result_notifications = list(
            result_notification_queryset[:5]
        )

    return {
        "nav_announcements": recent,
        "nav_announcement_count": len(recent),
        "nav_result_notifications": result_notifications,
        "nav_result_notification_count": result_notification_count,
        "nav_notification_count": (
            len(recent) + result_notification_count
        ),
    }