from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import User
from students.models import Student, StudentClassHistory, SchoolClass

from datetime import datetime, time

from django.db import connections
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

def get_student_class_at_term_end(student, term):
    """
    Determine the class a student belonged to at the end of a term.

    Returns the SchoolClass if the historical placement can be
    established reliably; otherwise returns None.

    Class history is only considered reliable from the calendar
    day after the StudentClassHistory migration was applied.
    """

    if not student.pk or not term.pk or not term.end_date:
        return None

    db_alias = student._state.db or "default"
    db_connection = connections[db_alias]

    locked_student = (
        Student.objects.using(db_alias)
        .select_related("user", "school_class")
        .filter(pk=student.pk)
        .first()
    )

    if not locked_student:
        return None

    school_id = locked_student.user.school_id

    if (
        not school_id
        or not locked_student.school_class_id
        or locked_student.school_class.school_id != school_id
        or term.session.school_id != school_id
    ):
        return None

    migration = (
        MigrationRecorder(db_connection)
        .migration_qs
        .filter(
            app="students",
            name="0015_studentclasshistory",
        )
        .first()
    )

    if not migration:
        return None

    current_timezone = timezone.get_current_timezone()
    tracking_start_date = timezone.localtime(
        migration.applied,
        current_timezone,
    ).date()

    # Exclude the migration application date because earlier
    # class changes on that date may not have been recorded.
    if term.end_date <= tracking_start_date:
        return None

    term_end = timezone.make_aware(
        datetime.combine(term.end_date, time.max),
        current_timezone,
    )

    historical_class = locked_student.school_class

    history_records = (
        StudentClassHistory.objects.using(db_alias)
        .filter(
            student_id=locked_student.pk,
            changed_at__gt=term_end,
        )
        .select_related("previous_class", "new_class")
        .order_by("-changed_at", "-pk")
    )

    for history in history_records:
        if (
            history.previous_class.school_id != school_id
            or history.new_class.school_id != school_id
            or history.new_class_id != historical_class.pk
        ):
            return None

        historical_class = history.previous_class

    return historical_class

def get_student_term_performance_eligibility(student, term):
    """
    Determine whether a student's result for a term can be
    included in performance tracking.

    Eligibility requires:
    1. A reliably established class at the term's end.
    2. All subject allocations for that class and term to be published.
    """

    historical_class = get_student_class_at_term_end(
        student,
        term,
    )

    if historical_class is None:
        return {
            "status": "UNVERIFIABLE",
            "school_class": None,
            "reason": (
                "The student's class at the end of this term "
                "cannot be established reliably."
            ),
        }

    # Import locally to avoid unnecessary model-import dependencies.
    from scores.models import is_class_term_fully_published

    if not is_class_term_fully_published(historical_class, term):
        return {
            "status": "UNPUBLISHED",
            "school_class": historical_class,
            "reason": (
                "The results for the student's class and term "
                "have not been fully published."
            ),
        }

    return {
        "status": "ELIGIBLE",
        "school_class": historical_class,
        "reason": "",
    }

def get_student_cumulative_performance(student, term):
    """
    Return a cumulative performance point only when every term
    contributing to the report-card calculation is eligible.
    """
    from scores.reports import get_cumulative_report_rows

    cumulative_rows, relevant_terms = get_cumulative_report_rows(
        student,
        term,
    )

    if not relevant_terms:
        return {
            "status": "UNVERIFIABLE",
            "term": term,
            "percentage": None,
            "relevant_terms": [],
            "reason": (
                "The contributing academic terms could not "
                "be established reliably."
            ),
            "ineligible_term": None,
        }

    for contributing_term in relevant_terms:
        eligibility = get_student_term_performance_eligibility(
            student,
            contributing_term,
        )

        if eligibility["status"] != "ELIGIBLE":
            return {
                "status": eligibility["status"],
                "term": term,
                "percentage": None,
                "relevant_terms": relevant_terms,
                "reason": (
                    f"{contributing_term.name}: "
                    f"{eligibility['reason']}"
                ),
                "ineligible_term": contributing_term,
            }

    if not cumulative_rows:
        return {
            "status": "INSUFFICIENT_DATA",
            "term": term,
            "percentage": None,
            "relevant_terms": relevant_terms,
            "reason": (
                "No recorded scores are available to calculate "
                "the student's cumulative performance."
            ),
            "ineligible_term": None,
        }

    overall_percentage = round(
        sum(row["average"] for row in cumulative_rows)
        / len(cumulative_rows),
        1,
    )

    return {
        "status": "ELIGIBLE",
        "term": term,
        "percentage": overall_percentage,
        "relevant_terms": relevant_terms,
        "reason": "",
        "ineligible_term": None,
    }

@transaction.atomic
def change_student_class(
    *,
    student,
    new_class,
    changed_by=None,
    change_type,
    reason="",
):
    """
    Change a student's class and record the change atomically.

    Returns the StudentClassHistory record, or None if
    the student is already in the requested class.
    """

    locked_student = (
        Student.objects
        .select_for_update()
        .select_related("user", "school_class")
        .get(pk=student.pk)
    )

    destination_class = SchoolClass.objects.get(pk=new_class.pk)

    student_school_id = locked_student.user.school_id
    previous_class = locked_student.school_class

    if not student_school_id:
        raise ValidationError(
            "The student must belong to a school before changing classes."
        )

    if previous_class.school_id != student_school_id:
        raise ValidationError(
            "The student's current class does not belong to their school."
        )

    if destination_class.school_id != student_school_id:
        raise ValidationError(
            "The destination class must belong to the student's school."
        )

    if changed_by is not None:
        if changed_by.role != User.Role.PLATFORM_ADMIN:
            if changed_by.school_id != student_school_id:
                raise ValidationError(
                    "You cannot change a student's class outside your school."
                )

    if previous_class.pk == destination_class.pk:
        return None

    history = StudentClassHistory(
        student=locked_student,
        previous_class=previous_class,
        new_class=destination_class,
        change_type=change_type,
        reason=reason.strip(),
        changed_by=changed_by,
    )

    history.full_clean()
    history.save()

    locked_student.school_class = destination_class
    locked_student.save(update_fields=["school_class"])

    return history
