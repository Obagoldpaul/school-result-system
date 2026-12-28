from django.shortcuts import render
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.core.exceptions import ValidationError

from academics.models import AcademicSession, Term
from accounts.permissions import is_management
from accounts.permissions import school_permission_required
from subjects.models import ClassSubject, Subject
from django.core.paginator import Paginator

from .services import (
    build_dashboard,
    get_registered_subjects_for_student,
)
from django.db import IntegrityError
from students.models import Student, SchoolClass, Department
from schools.utils import school_has_feature
from academics.utils import sort_sessions_chronologically

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from django.urls import reverse
from django.views.decorators.http import require_POST

from academics.utils import (
    sort_sessions_chronologically,
    sort_terms_chronologically,
)

from students.services import (
    get_student_cumulative_performance,
    get_student_term_subject_performance,
    classify_performance_trend,
)

from django.db import transaction
from announcements.models import create_result_publication_notifications

@login_required
def home(request):

    # Students must have the Student Portal feature
    # in their school's subscription package.
    if hasattr(request.user, "student_profile"):

        school = getattr(request.user, "school", None)

        if not school or not school_has_feature(
            school,
            "STUDENT_PORTAL"
        ):
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied(
                "The Student Portal is not available "
                "on your school's current subscription package."
            )

    context = build_dashboard(request.user)

    return render(
        request,
        "dashboard/home.html",
        context
    )

@login_required
def student_subjects(request):
    student = getattr(
        request.user,
        "student_profile",
        None,
    )

    if not student:
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied(
            "You do not have access to the student subjects page."
        )

    school = getattr(
        request.user,
        "school",
        None,
    )

    subjects = get_registered_subjects_for_student(
        student,
        school,
    )

    compulsory_subjects = subjects.filter(
        is_elective=False,
    )

    elective_subjects = subjects.filter(
        is_elective=True,
    )

    return render(
        request,
        "dashboard/student_subjects.html",
        {
            "student_subjects": subjects,
            "compulsory_subjects": compulsory_subjects,
            "elective_subjects": elective_subjects,
            "total_subject_count": subjects.count(),
            "compulsory_subject_count": compulsory_subjects.count(),
            "elective_subject_count": elective_subjects.count(),
            "student_profile": student,
        },
    )



@login_required
@school_permission_required("academics.manage")
def academic_management(request):

    school = request.user.school

    current_session = AcademicSession.objects.filter(
        school=school,
        is_current=True
    ).first()

    sessions = sort_sessions_chronologically(
        AcademicSession.objects.filter(school=school)
    )

    # Which session are we viewing?
    selected_session_id = request.GET.get("session")

    if selected_session_id:
        selected_session = get_object_or_404(
            AcademicSession,
            id=selected_session_id,
            school=school,
        )
    else:
        selected_session = current_session

    terms = (
        Term.objects.filter(
            session=selected_session
        ).order_by("name")
        if selected_session
        else Term.objects.none()
    )

    # ---------------------------------------------------------
    # DEPARTMENTS
    # ---------------------------------------------------------

    departments = Department.objects.filter(
        school=school
    ).order_by("name")
    
    elective_subjects = Subject.objects.filter(
        school=school,
        is_elective=True,
        is_active=True,
    ).order_by("name")

    context = {
        "current_session": current_session,
        "selected_session": selected_session,
        "sessions": sessions,
        "terms": terms,
        "departments": departments,
        "elective_subjects": elective_subjects,
    }

    return render(
        request,
        "dashboard/academic_management.html",
        context,
    )
    

@login_required
@school_permission_required("academics.manage")
def create_academic_session(request):

    if request.method != "POST":
        return redirect("academic_management")

    name = request.POST.get("name", "").strip()
    

    if not name:
        messages.error(request, "Please enter an academic session.")
        return redirect("academic_management")

    try:
        AcademicSession.objects.create(
            school=request.user.school,
            name=name,
        )

        messages.success(
            request,
            f"Academic session {name} was created successfully."
        )

    except IntegrityError:
        messages.error(
            request,
            f"Academic session {name} already exists."
        )

    return redirect("academic_management")


@login_required
@school_permission_required("academics.manage")
def set_current_session(request, session_id):

    if request.method != "POST":
        return redirect("academic_management")

    session = get_object_or_404(
        AcademicSession,
        id=session_id,
        school=request.user.school,
    )

    # Find the first term belonging to this session.
    first_term = session.terms.filter(
        name=Term.TermName.FIRST
    ).first()

    if not first_term:
        messages.error(
            request,
            f"{session.name} does not have a First Term yet. "
            "Create the terms before making this session current."
        )
        return redirect("academic_management")

    # Making the term current automatically makes
    # its session current because of Term.save().
    first_term.is_current = True
    first_term.save()

    messages.success(
        request,
        f"{session.name} is now the current academic session "
        f"and First Term is now current."
    )

    return redirect("academic_management")

@login_required
@school_permission_required("academics.manage")
def create_term(request):

    if request.method != "POST":
        return redirect("academic_management")

    session = get_object_or_404(
        AcademicSession,
        id=request.POST.get("session_id"),
        school=request.user.school,
    )

    name = request.POST.get("name")
    start_date = request.POST.get("start_date") or None
    end_date = request.POST.get("end_date") or None

    if not name:
        messages.error(request, "Please select a term.")
        return redirect("academic_management")

    if Term.objects.filter(
        session=session,
        name=name
    ).exists():
        messages.error(
            request,
            f"{dict(Term.TermName.choices).get(name, name)} already exists "
            f"for {session.name}."
        )
        return redirect("academic_management")

    term = Term(
        session=session,
        name=name,
        start_date=start_date,
        end_date=end_date,
    )

    try:
        term.full_clean()
        term.save()
    except ValidationError as error:
        for field_errors in error.error_dict.values():
            for error_message in field_errors:
                messages.error(request, error_message.message)

        return redirect("academic_management")

    messages.success(
        request,
        f"{dict(Term.TermName.choices).get(name, name)} "
        f"created successfully for {session.name}."
    )

    return redirect("academic_management")

@login_required
@school_permission_required("academics.manage")
def set_current_term(request, term_id):

    if request.method != "POST":
        return redirect("academic_management")

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school,
    )

    term.is_current = True
    term.save()

    messages.success(
        request,
        f"{term.get_name_display()} is now the current term."
    )

    return redirect("academic_management")

@login_required
@school_permission_required("academics.manage")
@require_POST
def toggle_term_publication(request, term_id):
    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school,
    )

    with transaction.atomic():
        term.is_published = not term.is_published
        term.save(update_fields=["is_published"])

        if term.is_published:
            create_result_publication_notifications(term)

    if term.is_published:
        messages.success(
            request,
            f"{term.get_name_display()} results have been published.",
        )
    else:
        messages.success(
            request,
            f"{term.get_name_display()} results have been unpublished.",
        )

    return redirect(
        f"{reverse('academic_management')}?session={term.session_id}"
    )
    

@login_required
@school_permission_required("academics.manage")
def create_department(request):

    if request.method == "POST":

        name = request.POST.get("name", "").strip()

        if not name:
            messages.error(
                request,
                "Department name is required."
            )
            return redirect("academic_management")

        school = request.user.school

        if Department.objects.filter(
            school=school,
            name__iexact=name,
        ).exists():

            messages.error(
                request,
                f"The department '{name}' already exists."
            )
            return redirect("academic_management")

        Department.objects.create(
            school=school,
            name=name,
        )

        messages.success(
            request,
            f"Department '{name}' was created successfully."
        )

    return redirect("academic_management")

@login_required
@school_permission_required("academics.manage")
def edit_department(request, department_id):

    department = get_object_or_404(
        Department,
        id=department_id,
        school=request.user.school,
    )

    if request.method != "POST":
        return redirect("academic_management")

    name = request.POST.get("name", "").strip()

    if not name:
        messages.error(
            request,
            "Department name is required."
        )
        return redirect("academic_management")

    # Prevent duplicate department names within this school.
    if Department.objects.filter(
        school=request.user.school,
        name__iexact=name,
    ).exclude(
        id=department.id
    ).exists():

        messages.error(
            request,
            f"The department '{name}' already exists."
        )
        return redirect("academic_management")

    elective_ids = request.POST.getlist("default_electives")

    valid_electives = Subject.objects.filter(
        id__in=elective_ids,
        school=request.user.school,
        is_elective=True,
        is_active=True,
    )

    old_name = department.name

    department.name = name
    department.save()

    department.default_electives.set(valid_electives)

    messages.success(
        request,
        f"Department '{old_name}' was updated successfully."
    )

    return redirect("academic_management")


def _build_student_performance_context(student):
    terms = Term.objects.filter(
        session__school_id=student.user.school_id,
        start_date__isnull=False,
        end_date__lt=timezone.localdate(),
    ).select_related("session")

    terms = sort_terms_chronologically(terms)

    performance_sessions = []
    session_groups = {}

    for term in terms:
        session_id = term.session_id

        if session_id not in session_groups:
            group = {
                "session": term.session,
                "points": [],
                "subject_terms": [],
            }
            session_groups[session_id] = group
            performance_sessions.append(group)

        session_groups[session_id]["points"].append(
            get_student_cumulative_performance(
                student,
                term,
            )
        )

        session_groups[session_id]["subject_terms"].append(
            get_student_term_subject_performance(
                student,
                term,
            )
        )

    for group in performance_sessions:
        chart_labels = []
        chart_points = []
        chart_segments = []
        current_segment = []

        total_terms = len(group["points"])

        for index, point in enumerate(group["points"]):
            x = (
                320
                if total_terms == 1
                else 70 + index * 500 / (total_terms - 1)
            )

            chart_labels.append({
                "x": round(x, 1),
                "label": point["term"].get_name_display(),
            })

            if point["status"] != "ELIGIBLE":
                if len(current_segment) >= 2:
                    chart_segments.append(" ".join(current_segment))

                current_segment = []
                continue

            y = 220 - float(point["percentage"]) * 2

            chart_points.append({
                "x": round(x, 1),
                "y": round(y, 1),
                "percentage": point["percentage"],
                "label": point["term"].get_name_display(),
            })

            current_segment.append(
                f"{round(x, 1)},{round(y, 1)}"
            )

        if len(current_segment) >= 2:
            chart_segments.append(" ".join(current_segment))

        group["chart"] = {
            "labels": chart_labels,
            "points": chart_points,
            "segments": chart_segments,
            "has_data": bool(chart_points),
        }

        subject_series = {}

        for term_index, subject_term in enumerate(
            group["subject_terms"]
        ):
            if subject_term["status"] != "ELIGIBLE":
                continue

            for subject in subject_term["subjects"]:
                subject_name = subject["subject_name"]

                if subject_name not in subject_series:
                    subject_series[subject_name] = {
                        "name": subject_name,
                        "scores": [None] * total_terms,
                    }

                subject_series[subject_name]["scores"][term_index] = (
                    subject["percentage"]
                )

        subject_charts = []

        for subject_data in subject_series.values():
            points = []
            segments = []
            current_segment = []

            for index, percentage in enumerate(
                subject_data["scores"]
            ):
                x = (
                    320
                    if total_terms == 1
                    else 70 + index * 500 / (total_terms - 1)
                )

                if percentage is None:
                    if len(current_segment) >= 2:
                        segments.append(" ".join(current_segment))

                    current_segment = []
                    continue

                y = 185 - float(percentage) * 1.7

                points.append({
                    "x": round(x, 1),
                    "y": round(y, 1),
                    "percentage": percentage,
                    "label": group["points"][index]["term"].get_name_display(),
                })

                current_segment.append(
                    f"{round(x, 1)},{round(y, 1)}"
                )

            if len(current_segment) >= 2:
                segments.append(" ".join(current_segment))

            subject_charts.append({
                "name": subject_data["name"],
                "points": points,
                "segments": segments,
                "has_data": bool(points),
                "trend": classify_performance_trend(
                    subject_data["scores"]
                ),
            })

        group["subject_charts"] = subject_charts

        group["trend"] = classify_performance_trend([
            point["percentage"]
            for point in group["points"]
            if point["status"] == "ELIGIBLE"
        ])

    return {
        "student": student,
        "performance_sessions": performance_sessions,
    }

def _apply_performance_session_filter(context, request):
    performance_sessions = context["performance_sessions"]

    available_sessions = [
        group["session"]
        for group in performance_sessions
    ]

    selected_session_id = request.GET.get("session_id", "")

    if selected_session_id:
        matching_sessions = [
            group
            for group in performance_sessions
            if str(group["session"].id) == selected_session_id
        ]

        if matching_sessions:
            context["performance_sessions"] = matching_sessions
        else:
            selected_session_id = ""

    context["available_sessions"] = available_sessions
    context["selected_session_id"] = selected_session_id

    return context

def _get_learner_labels(school_class=None):
    if (
        school_class
        and school_class.section in [
            SchoolClass.Section.PRE_PRIMARY,
            SchoolClass.Section.PRIMARY,
        ]
    ):
        return "Pupil", "Pupils"

    if school_class:
        return "Student", "Students"

    return "Learner", "Learners"

@login_required
def student_performance(request):
    user = request.user
    school = getattr(user, "school", None)

    if not school:
        raise PermissionDenied(
            "Your school information is not available."
        )

    # Students can only view their own performance.
    if user.role == user.Role.STUDENT:
        student = getattr(user, "student_profile", None)

        if (
            not student
            or student.user_id != user.id
            or student.user.school_id != school.id
            or not student.school_class_id
            or student.school_class.school_id != school.id
        ):
            raise PermissionDenied(
                "Your student profile is not available."
            )

        if not school_has_feature(school, "STUDENT_PORTAL"):
            raise PermissionDenied(
                "The Student Portal is not available "
                "on your school's current subscription package."
            )

        context = _build_student_performance_context(student)
        context = _apply_performance_session_filter(
            context,
            request,
        )

        return render(
            request,
            "dashboard/student_performance.html",
            context,
        )

    # Management can access all students in their school.
    if is_management(user):
        classes = SchoolClass.objects.filter(
            school_id=school.id,
        ).order_by(
            "name",
            "section",
        )

        selected_class_id = request.GET.get("class_id", "")
        
        selected_class = (
            classes.filter(pk=selected_class_id).first()
            if selected_class_id
            else None
        )

        learner_label, learner_label_plural = _get_learner_labels(
            selected_class
        )

        students = Student.objects.filter(
            user__school_id=school.id,
            school_class__school_id=school.id,
        )

        if selected_class_id:
            students = students.filter(
                school_class_id=selected_class_id,
            )

        students = students.select_related(
            "user",
            "school_class",
        ).order_by(
            "user__last_name",
            "user__first_name",
        )
        
        students = Paginator(students, 25).get_page(
            request.GET.get("page")
        )

        return render(
            request,
            "dashboard/student_performance_list.html",
            {
                "students": students,
                "classes": classes,
                "selected_class_id": selected_class_id,
                "show_class_filter": True,
                "learner_label": learner_label,
                "learner_label_plural": learner_label_plural,
            },
        )

    # Class teachers can access students in their assigned class.
    teacher = getattr(user, "teacher_profile", None)

    if (
        teacher
        and teacher.is_active
        and teacher.is_class_teacher
        and teacher.assigned_class_id
        and teacher.user.school_id == school.id
        and teacher.assigned_class.school_id == school.id
    ):
        students = Student.objects.filter(
            user__school_id=school.id,
            school_class_id=teacher.assigned_class_id,
        ).select_related(
            "user",
            "school_class",
        ).order_by(
            "user__last_name",
            "user__first_name",
        )
        
        students = Paginator(students, 25).get_page(
            request.GET.get("page")
        )
        
        learner_label, learner_label_plural = _get_learner_labels(
            teacher.assigned_class
        )

        return render(
            request,
            "dashboard/student_performance_list.html",
            {
                "students": students,
                "learner_label": learner_label,
                "learner_label_plural": learner_label_plural,
            },
        )

    raise PermissionDenied(
        "You do not have permission to view student performance."
    )
    
@login_required
def student_performance_detail(request, student_id):
    user = request.user
    school = getattr(user, "school", None)

    if not school:
        raise PermissionDenied(
            "Your school information is not available."
        )

    student = get_object_or_404(
        Student.objects.select_related(
            "user",
            "school_class",
        ),
        pk=student_id,
        user__school_id=school.id,
        school_class__school_id=school.id,
    )

    # Management can view any student in their school.
    if is_management(user):
        pass

    # Students can only view their own performance.
    elif user.role == user.Role.STUDENT:
        student_profile = getattr(
            user,
            "student_profile",
            None,
        )

        if not student_profile or student_profile.id != student.id:
            raise PermissionDenied(
                "You can only view your own performance."
            )

        if not school_has_feature(school, "STUDENT_PORTAL"):
            raise PermissionDenied(
                "The Student Portal is not available "
                "on your school's current subscription package."
            )

    # Active class teachers can view students in their assigned class.
    else:
        teacher = getattr(user, "teacher_profile", None)

        if not (
            teacher
            and teacher.is_active
            and teacher.is_class_teacher
            and teacher.assigned_class_id
            and teacher.user.school_id == school.id
            and teacher.assigned_class.school_id == school.id
            and student.school_class_id == teacher.assigned_class_id
        ):
            raise PermissionDenied(
                "You do not have permission to view this student's performance."
            )

    context = _build_student_performance_context(student)
    context = _apply_performance_session_filter(
        context,
        request,
    )

    return render(
        request,
        "dashboard/student_performance.html",
        context,
    )