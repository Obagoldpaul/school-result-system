from students.models import Student, SchoolClass
from teachers.models import Teacher
from subjects.models import Subject
from allocations.models import SubjectAllocation
from accounts.permissions import (
    can_manage_billing,
    can_record_payment,
    user_has_permission,
)
from billing.models import (
    Payment,
    PaymentAllocation,
    get_current_term_billing_summary,
    get_student_fee_breakdown,
    get_student_account_summary,
)
from registrations.models import RegistrationApplication

from django.db.models import Sum, Q, F
from decimal import Decimal

from accounts.utils import (
    get_teacher,
    get_student,
    get_current_term,
    is_management_user,
)

from students.birthday_utils import (
    get_today_birthdays,
    get_upcoming_birthdays,
)

from attendance.models import get_attendance_summary

import datetime


def get_greeting():
    hour = datetime.datetime.now().hour

    if hour < 12:
        return "Good Morning"

    elif hour < 17:
        return "Good Afternoon"

    else:
        return "Good Evening"
    

def get_registered_subjects_for_student(student, school):
    """
    Return the active subjects a student is eligible to take
    and has registered for, restricted to the student's school.

    Compulsory subjects are included automatically when their
    class-subject assignment permits the student's department.

    Electives are included only when the student has selected
    them and their class-subject assignment permits the student's
    department.
    """

    from subjects.models import ClassSubject
    
    # Do not return subjects when the student belongs to another school.
    if not school or student.user.school_id != school.id:
        return Subject.objects.none()

    # Find active subject assignments for this student's class.
    eligible_class_subjects = ClassSubject.objects.filter(
        school_class=student.school_class,
        school_class__school=school,
        subject__school=school,
        subject__is_active=True,
    )

    # Compulsory subjects are automatically registered.
    compulsory_subject_ids = (
        eligible_class_subjects
        .filter(
            subject__is_elective=False,
        )
        .values_list(
            "subject_id",
            flat=True,
        )
    )

    # Only electives assigned to this student's class and
    # department are eligible for selection.
    eligible_elective_subject_ids = (
        eligible_class_subjects
        .filter(
            subject__is_elective=True,
        )
        .values_list(
            "subject_id",
            flat=True,
        )
    )

    # A student must have selected an eligible elective.
    selected_elective_subject_ids = (
        student.elective_subjects
        .filter(
            school=school,
            is_active=True,
            is_elective=True,
            id__in=eligible_elective_subject_ids,
        )
        .values_list(
            "id",
            flat=True,
        )
    )

    # Combine IDs to prevent duplicate registration counts.
    registered_subject_ids = (
        set(compulsory_subject_ids)
        | set(selected_elective_subject_ids)
    )

    return (
        Subject.objects
        .filter(
            id__in=registered_subject_ids,
            school=school,
            is_active=True,
        )
        .order_by("name")
    )


def build_dashboard(user):
    """
    Build the dashboard context based on the user's role.

    All dashboard data is restricted to the logged-in
    user's school to maintain multi-tenant data isolation.
    """

    school = user.school

    # ======================================================
    # CURRENT USER DATA
    # ======================================================

    teacher = get_teacher(user)
    student = get_student(user)
    current_term = get_current_term(user)

    # ======================================================
    # BASE DASHBOARD CONTEXT
    # ======================================================

    context = {

        "greeting": get_greeting(),

        # --------------------------------------------------
        # SCHOOL STATISTICS
        # --------------------------------------------------

        "student_count": Student.objects.filter(
            user__school=school,
            is_active=True,
        ).count(),

        "teacher_count": Teacher.objects.filter(
            user__school=school,
            is_active=True,
        ).count(),

        "subject_count": Subject.objects.filter(
            school=school,
            is_active=True,
        ).count(),

        "class_count": SchoolClass.objects.filter(
            school=school,
        ).count(),

        "allocation_count": SubjectAllocation.objects.filter(
            school_class__school=school,
        ).count(),

        # --------------------------------------------------
        # ACADEMIC INFORMATION
        # --------------------------------------------------

        "current_term": current_term,

        # --------------------------------------------------
        # PERMISSIONS
        # --------------------------------------------------

        "is_management": is_management_user(user),

        "can_manage_billing": can_manage_billing(user),
        
        "can_record_payment": can_record_payment(user),

        # --------------------------------------------------
        # BIRTHDAYS
        # Only management will receive school-wide
        # birthday information.
        # --------------------------------------------------

        "today_birthdays": [],

        "upcoming_birthdays": [],

    }

    # ======================================================
    # STUDENT ATTENDANCE
    # ======================================================

    student_attendance_present = 0
    student_attendance_marked = 0
    student_attendance_percentage = 0

    if student and current_term:

        (
            student_attendance_present,
            student_attendance_marked,
        ) = get_attendance_summary(
            student,
            current_term,
        )

        student_attendance_present = (
            student_attendance_present or 0
        )

        student_attendance_marked = (
            student_attendance_marked or 0
        )

        if student_attendance_marked > 0:

            student_attendance_percentage = round(
                (
                    student_attendance_present
                    / student_attendance_marked
                ) * 100,
                1,
            )

    context.update({

        "student_attendance_present":
            student_attendance_present,

        "student_attendance_marked":
            student_attendance_marked,

        "student_attendance_percentage":
            student_attendance_percentage,

    })

    # ======================================================
    # BIRTHDAYS
    # MANAGEMENT ONLY
    # ======================================================

    if context["is_management"] and school:

        context["today_birthdays"] = get_today_birthdays(
            school
        )

        context["upcoming_birthdays"] = get_upcoming_birthdays(
            school,
            days=30,
        )

    # ======================================================
    # BURSAR / BILLING DASHBOARD
    # ======================================================

    if can_manage_billing(user):

        billing_term = current_term
        
        current_term_collected = 0

        billing_context = {

            "billing_total_collected": 0,

            "billing_students_owing": 0,

            "billing_outstanding": 0,

            "billing_expected_revenue": 0,

            "billing_collection_rate": 0,

            "billing_recent_payments": [],

        }

        if billing_term and school:

            # --------------------------------------------------
            # SCHOOL STUDENTS
            # --------------------------------------------------

            students = Student.objects.filter(
                user__school=school,
                is_active=True,
            )

            # --------------------------------------------------
            # CURRENT-TERM BILLING SUMMARY
            # --------------------------------------------------

            billing_summary = get_current_term_billing_summary(
                students,
                billing_term,
            )

            total_collected = billing_summary[
                "total_collected"
            ]

            current_term_collected = total_collected

            students_owing = billing_summary[
                "students_owing"
            ]

            outstanding = billing_summary[
                "outstanding"
            ]

            expected_revenue = billing_summary[
                "expected_revenue"
            ]

            collection_rate = billing_summary[
                "collection_rate"
            ]

            # --------------------------------------------------
            # RECENT PAYMENTS
            # --------------------------------------------------

            recent_payments = (
                Payment.objects
                .select_related(
                    "student",
                    "student__user",
                    "term",
                )
                .filter(
                    student__user__school=school,
                    term=billing_term,
                )
                .order_by(
                    "-date_paid",
                    "-id",
                )[:5]
            )

            billing_context.update({

                "billing_total_collected":
                    total_collected,

                "billing_students_owing":
                    students_owing,

                "billing_outstanding":
                    outstanding,

                "billing_expected_revenue":
                    expected_revenue,

                "billing_collection_rate":
                    round(
                        collection_rate,
                        2
                    ),

                "billing_recent_payments":
                    recent_payments,
                
                "billing_current_term_collected":
                    current_term_collected,

            })

        context.update(
            billing_context
        )

    # ======================================================
    # TEACHER DASHBOARD
    # ======================================================

    if teacher:

        allocations = (
            SubjectAllocation.objects
            .filter(
                school_class__school=school,
                teacher=teacher,
                subject__school=school,
                term=current_term,
                school_class__classsubject__subject_id=F("subject_id"),
            )
        )

        context.update({

            "my_allocations":
                allocations,

            "my_draft_count":
                allocations.filter(
                    status=SubjectAllocation.Status.DRAFT
                ).count(),

            "my_submitted_count":
                allocations.filter(
                    status=SubjectAllocation.Status.SUBMITTED
                ).count(),

            "my_approved_count":
                allocations.filter(
                    status=SubjectAllocation.Status.APPROVED
                ).count(),

        })

        # --------------------------------------------------
        # CLASS TEACHER
        # --------------------------------------------------

        if (
            teacher.is_class_teacher
            and teacher.assigned_class
        ):

            class_allocations = (
                SubjectAllocation.objects
                .filter(
                    school_class=teacher.assigned_class,
                    school_class__school=school,
                    term=current_term,
                    school_class__classsubject__subject_id=F("subject_id"),
                )
            )

            my_class_students = (
                Student.objects
                .filter(
                    school_class=teacher.assigned_class,
                    user__school=school,
                    is_active=True,
                )
            )
            
            if teacher.assigned_class.section in [
                SchoolClass.Section.PRE_PRIMARY,
                SchoolClass.Section.PRIMARY,
            ]:
                my_class_learner_label_plural = "Pupils"
            else:
                my_class_learner_label_plural = "Students"

            context.update({

                "pending_review":
                    class_allocations.filter(
                        status=SubjectAllocation.Status.SUBMITTED,
                    ),

                "completed_review_count":
                    class_allocations.exclude(
                        status__in=[
                            SubjectAllocation.Status.DRAFT,
                            SubjectAllocation.Status.SUBMITTED,
                        ]
                    ).count(),

                "my_class_students":
                    my_class_students,

                "my_class_term":
                    current_term,
                    
                "my_class_learner_label_plural":
                    my_class_learner_label_plural,

            })

            # --------------------------------------------------
            # PENDING TEACHER REMARKS
            # --------------------------------------------------

            if current_term:

                from scores.models import ReportCardExtra

                pending_remarks = 0

                for s in my_class_students:

                    extra = (
                        ReportCardExtra.objects
                        .filter(
                            student=s,
                            term=current_term,
                        )
                        .first()
                    )

                    if (
                        not extra
                        or not extra.teacher_remark
                    ):

                        pending_remarks += 1

                context[
                    "pending_remarks_count"
                ] = pending_remarks

    # ======================================================
    # MANAGEMENT DASHBOARD
    # ======================================================

    if context["is_management"] and school:

        # --------------------------------------------------
        # PENDING REGISTRATION ALERT
        # --------------------------------------------------

        if user_has_permission(user, "registrations.view"):
            pending_registrations_count = (
                RegistrationApplication.objects.filter(
                    school=school,
                    status=RegistrationApplication.Status.PENDING,
                ).count()
            )
        else:
            pending_registrations_count = 0

        context["pending_registrations_count"] = (
            pending_registrations_count
        )

        context["pending_registrations_alert"] = (
            pending_registrations_count > 0
        )
        
        # --------------------------------------------------
        # TODAY'S ATTENDANCE
        # --------------------------------------------------

        from attendance.models import AttendanceRecord

        today = datetime.date.today()

        active_students = Student.objects.filter(
            user__school=school,
            is_active=True,
        )

        today_attendance = AttendanceRecord.objects.filter(
            student__user__school=school,
            student__is_active=True,
            date=today,
        )

        attendance_present = today_attendance.filter(
            is_present=True
        ).count()

        attendance_absent = today_attendance.filter(
            is_present=False
        ).count()

        attendance_marked = today_attendance.count()

        attendance_total = active_students.count()

        attendance_unmarked = (
            attendance_total - attendance_marked
        )

        attendance_percentage = (
            round(
                (attendance_present / attendance_marked) * 100,
                1,
            )
            if attendance_marked
            else 0
        )

        context.update({

            "management_attendance_present":
                attendance_present,

            "management_attendance_absent":
                attendance_absent,

            "management_attendance_marked":
                attendance_marked,

            "management_attendance_unmarked":
                attendance_unmarked,

            "management_attendance_percentage":
                attendance_percentage,

        })
        
        # --------------------------------------------------
        # ATTENDANCE ALERT
        # --------------------------------------------------

        context["attendance_alert"] = (
            attendance_unmarked > 0
        )

        context["attendance_unmarked_count"] = (
            attendance_unmarked
        )
        
        # --------------------------------------------------
        # SUBJECT ALLOCATION WORKFLOW
        # --------------------------------------------------

        management_allocations = (
            SubjectAllocation.objects
            .filter(
                school_class__school=school,
                term=current_term,
                school_class__classsubject__subject_id=F("subject_id"),
            )
            .select_related(
                "teacher",
                "subject",
                "school_class",
                "term",
            )
        )

        context.update({

            # All allocations available to management
            "my_allocations":
                management_allocations,

            "my_draft_count":
                management_allocations.filter(
                    status=SubjectAllocation.Status.DRAFT
                ).count(),

            "my_submitted_count":
                management_allocations.filter(
                    status=SubjectAllocation.Status.SUBMITTED
                ).count(),

            "my_approved_count":
                management_allocations.filter(
                    status=SubjectAllocation.Status.APPROVED
                ).count(),

            "pending_submission_count":
                management_allocations.filter(
                    status=SubjectAllocation.Status.DRAFT,
                ).count(),

            "pending_review":
                management_allocations.filter(
                    status=SubjectAllocation.Status.SUBMITTED,
                ),

            "pending_approval":
                management_allocations.filter(
                    status=SubjectAllocation.Status.REVIEWED,
                ),

            "pending_publish":
                management_allocations.filter(
                    status=SubjectAllocation.Status.APPROVED,
                ),

            "published_count":
                management_allocations.filter(
                    status=SubjectAllocation.Status.PUBLISHED,
                ).count(),

        })

        # --------------------------------------------------
        # RECENT ACTIVITIES
        # --------------------------------------------------

        from activitylog.models import ActivityLog

        context["recent_activities"] = (
            ActivityLog.objects
            .filter(
                user__school=school
            )
            .select_related(
                "user"
            )[:10]
        )

    # ======================================================
    # STUDENT DASHBOARD
    # ======================================================

    if student:

        # --------------------------------------------------
        # BASIC STUDENT INFORMATION
        # --------------------------------------------------

        context["my_student_id"] = student.id

        context["student_profile"] = student

        context["student_class"] = (
            student.school_class
        )

        context["student_admission_number"] = (
            student.admission_number
        )

        context["student_department"] = (
            student.department
        )

        # --------------------------------------------------
        # STUDENT BIRTHDAY
        #
        # IMPORTANT:
        # A student receives ONLY their own birthday.
        # They do NOT receive school-wide birthday data.
        # --------------------------------------------------

        context["my_birthday"] = (
            student.date_of_birth
        )

        # --------------------------------------------------
        # SCHOOL PAYMENT ACCOUNT
        # --------------------------------------------------

        context["school_bank_name"] = getattr(
            school.settings,
            "bank_name",
            ""
        )

        context["school_account_name"] = getattr(
            school.settings,
            "account_name",
            ""
        )

        context["school_account_number"] = getattr(
            school.settings,
            "account_number",
            ""
        )

        # --------------------------------------------------
        # STUDENT PAYMENT HISTORY
        # --------------------------------------------------

        student_payments = (
            Payment.objects
            .filter(
                student=student,
                student__user__school=school,
            )
            .select_related(
                "term",
                "recorded_by",
            )
            .order_by(
                "-date_paid",
                "-id",
            )
        )

        context["my_payment_history"] = (
            student_payments[:10]
        )

        context["my_payment_count"] = (
            student_payments.count()
        )

        # --------------------------------------------------
        # SUBJECT REGISTRATION
        # --------------------------------------------------

        registered_subjects = get_registered_subjects_for_student(
            student,
            school,
        )

        context["student_subjects"] = registered_subjects

        registered_count = registered_subjects.count()

        context["subjects_registered"] = registered_count

        context["student_subject_count"] = registered_count

        # --------------------------------------------------
        # BILLING
        # --------------------------------------------------

        if current_term:

            # Complete account position across all sessions.
            account_summary = get_student_account_summary(
                student
            )

            # --------------------------------------------------
            # CURRENT TERM
            # --------------------------------------------------

            current_term_breakdown = get_student_fee_breakdown(
                student,
                current_term,
            )

            current_term_amount = sum(
                (
                    item["amount"]
                    for item in current_term_breakdown
                ),
                Decimal("0.00"),
            )

            current_term_paid = sum(
                (
                    item["paid"]
                    for item in current_term_breakdown
                ),
                Decimal("0.00"),
            )

            current_term_balance = sum(
                (
                    item["balance"]
                    for item in current_term_breakdown
                ),
                Decimal("0.00"),
            )

            # --------------------------------------------------
            # CURRENT TERM
            # --------------------------------------------------

            context["my_fee_amount"] = (
                current_term_amount
            )

            context["my_total_paid"] = (
                current_term_paid
            )

            context["my_current_term_balance"] = (
                current_term_balance
            )

            context["my_term_charged"] = (
                current_term_amount
            )

            context["my_term_paid"] = (
                current_term_paid
            )

            # --------------------------------------------------
            # COMPLETE ACCOUNT
            # --------------------------------------------------

            context["my_balance"] = (
                account_summary["account_arrears"]
            )

            context["my_account_arrears"] = (
                account_summary["account_arrears"]
            )

            context["my_term_arrears"] = (
                account_summary["term_arrears"]
            )

            context["my_opening_arrears"] = (
                account_summary["opening_arrears"]
            )

            context["my_account_summary"] = (
                account_summary
            )

            context["my_fee_term"] = (
                current_term
            )

            # --------------------------------------------------
            # RESULT PUBLICATION
            # --------------------------------------------------

            context["latest_result_published"] = current_term.is_published

        else:

            context["my_fee_amount"] = None

            context["my_total_paid"] = 0

            context["my_balance"] = 0

            context["my_fee_term"] = None

            context[
                "latest_result_published"
            ] = False

    return context
