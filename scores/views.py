from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.template.loader import get_template
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from weasyprint import HTML

from django.contrib import messages
from .exceptions import ScoreValidationError
from accounts.decorators import staff_required, feature_required
from accounts.utils import get_teacher, get_student, get_current_term
from allocations.models import SubjectAllocation
from students.models import Student, SchoolClass
from academics.models import AcademicSession, Term
from .models import Score, ReportCardExtra
from .reports import get_class_results
from .forms import ReportCardExtraForm, TeacherRemarkForm
from . import services
from accounts.permissions import (
    school_permission_required,
    user_has_permission,
    can_edit_report_extra,
    can_approve_scores,
    can_publish_scores,
    is_management,
)
from django.core.exceptions import PermissionDenied
from django.db.models import F, Q

from academics.utils import (
    sort_terms_chronologically,
    sort_sessions_chronologically,
)

from django.views.decorators.http import require_POST
from django.db import transaction
from urllib.parse import urlencode


@staff_required
@login_required
@school_permission_required("scores.view")
def select_allocation(request):
    school = request.user.school

    teacher = get_teacher(request.user)

    allocation_filters = {
        "school_class__school": school,
        "subject__school": school,
        "school_class__classsubject__subject_id": F("subject_id"),
    }

    if teacher:
        # Teachers see their own subject allocations.
        teacher_scope = Q(teacher=teacher)

        # Class teachers also see every subject allocation
        # belonging to their assigned class.
        if teacher.is_class_teacher and teacher.assigned_class_id:
            teacher_scope |= Q(
                school_class_id=teacher.assigned_class_id,
            )

        allocations = SubjectAllocation.objects.filter(
            **allocation_filters,
        ).filter(
            teacher_scope,
        )
    else:
        # Management retains the school-wide allocation view.
        allocations = SubjectAllocation.objects.filter(
            **allocation_filters,
        )

    class_id = request.GET.get('class')
    session_id = request.GET.get('session')
    term_id = request.GET.get('term')
    subject_id = request.GET.get('subject')
    status = request.GET.get('status')

    # ---------------------------------------------------------
    # SESSION
    # ---------------------------------------------------------

    from academics.models import AcademicSession

    selected_session = None

    if session_id:
        selected_session = AcademicSession.objects.filter(
            id=session_id,
            school=school,
        ).first()

        if not selected_session:
            session_id = None

    # ---------------------------------------------------------
    # TERMS
    # ---------------------------------------------------------

    terms = Term.objects.filter(
        session__school=school
    ).select_related(
        'session'
    )

    if selected_session:
        terms = terms.filter(
            session=selected_session
        )

    

    # ---------------------------------------------------------
    # SELECTED TERM
    # ---------------------------------------------------------

    if term_id:
        selected_term_obj = terms.filter(
            id=term_id
        ).first()

        if selected_term_obj:
            term_id = str(selected_term_obj.id)
        else:
            selected_term_obj = None
            term_id = None
    else:
        selected_term_obj = None

        # Preserve the existing behaviour of using the
        # current term when no term is selected.
        current_term = get_current_term(request.user)

        if current_term:
            if selected_session:
                if current_term.session_id == selected_session.id:
                    selected_term_obj = current_term
                    term_id = str(current_term.id)
            else:
                selected_term_obj = current_term
                term_id = str(current_term.id)
                
    # ---------------------------------------------------------
    # CHRONOLOGICAL TERM ORDER
    # ---------------------------------------------------------

    terms = sort_terms_chronologically(terms)
    # ---------------------------------------------------------
    # FILTER ALLOCATIONS
    # ---------------------------------------------------------

    if class_id:
        allocations = allocations.filter(
            school_class_id=class_id,
            school_class__school=school,
            school_class__is_active=True,
        )

    if term_id:
        allocations = allocations.filter(
            term_id=term_id
        )

    if subject_id:
        allocations = allocations.filter(
            subject_id=subject_id
        )

    if status:
        allocations = allocations.filter(
            status=status
        )

    from subjects.models import Subject

    allocations = allocations.select_related(
        'teacher',
        'subject',
        'school_class',
        'term',
    )

    classes = SchoolClass.objects.filter(
        school=school,
        is_active=True,
    )

    # ---------------------------------------------------------
    # GROUP ALLOCATIONS BY CLASS
    # ---------------------------------------------------------

    grouped = []

    for c in classes:
        class_allocations = [
            a for a in allocations
            if a.school_class_id == c.id
        ]

        if class_allocations:
            grouped.append({
                'school_class': c,
                'allocations': class_allocations,
            })

    # ---------------------------------------------------------
    # SESSIONS
    # ---------------------------------------------------------

    sessions = sort_sessions_chronologically(
        AcademicSession.objects.filter(school=school)
    )

    # ---------------------------------------------------------
    # CONTEXT
    # ---------------------------------------------------------

    context = {
        'grouped': grouped,
        'classes': classes,

        'sessions': sessions,
        'selected_session': selected_session,

        'terms': terms,

        'subjects': Subject.objects.filter(
            school=school,
            is_active=True,
        ),

        'status_choices': SubjectAllocation.Status.choices,

        'selected_class': class_id,
        'selected_term': term_id,
        'has_explicit_term_selection': bool(
            request.GET.get('term') and selected_term_obj
        ),
        'selected_subject': subject_id,
        'selected_status': status,
        
        'can_approve_results': can_approve_scores(request.user),
        'can_publish_results': can_publish_scores(request.user),

        'current_query': request.GET.urlencode(),
    }

    return render(
        request,
        'scores/select_allocation.html',
        context
    )


@staff_required
@login_required
@school_permission_required("scores.enter")
def enter_scores(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation,
        id=allocation_id,
        school_class__school=request.user.school,
        school_class__is_active=True,
        )
    teacher = get_teacher(request.user)

    is_assigned_class_teacher = (
        teacher is not None
        and teacher.is_class_teacher
        and teacher.assigned_class_id == allocation.school_class_id
    )

    if not is_assigned_class_teacher:
        services.check_allocation_ownership(request.user, allocation)

    can_edit = services.can_edit_allocation(request.user, allocation)

    students = services.get_students_for_allocation(allocation)

    if request.method == 'POST':
        if not can_edit:
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied("Scores can only be edited while status is Draft.")

        try:
            services.save_scores(
                allocation,
                students,
                request.POST,
                request.user,
            )

            messages.success(
                request,
                "Scores saved successfully."
            )

            return redirect("select_allocation")

        except ScoreValidationError as e:
            messages.error(request, str(e))

    student_score_pairs = services.get_student_score_pairs(
        allocation,
        students,
    )

    return render(request, 'scores/enter_scores.html', {
        'allocation': allocation,
        'student_score_pairs': student_score_pairs,
        'can_edit': can_edit,
    })


def _redirect_with_query(request):
    from django.urls import reverse
    url = reverse('select_allocation')
    query = request.GET.urlencode()
    if query:
        url += f'?{query}'
    return redirect(url)


@staff_required
@login_required
@school_permission_required("scores.submit")
def submit_allocation(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation, 
        id=allocation_id,
        school_class__school=request.user.school,
    )

    services.ensure_can_submit(
        request.user,
        allocation,
    )

    services.submit_allocation_for_review(
        allocation,
        user=request.user,
    )

    messages.success(
        request,
        f"{allocation.subject} scores successfully submitted for review.",
    )

    return _redirect_with_query(request)



@staff_required
@login_required
@school_permission_required("scores.review")
def review_allocation(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation, 
        id=allocation_id,
        school_class__school=request.user.school,)

    services.ensure_can_review(
        request.user,
        allocation,
    )

    if request.method == 'POST':
        services.mark_allocation_reviewed(
            allocation,
            request.POST.get('comment', ''),
            user=request.user,
        )
        return _redirect_with_query(request)

    students = services.get_students_for_allocation(allocation)

    student_score_pairs = services.get_student_score_pairs(
        allocation,
        students,
    )

    return render(
        request,
        'scores/review_allocation.html',
        {
            'allocation': allocation,
            'student_score_pairs': student_score_pairs,
            'current_query': request.GET.urlencode(),
            'can_return_for_correction': (
                is_management(request.user)
                and user_has_permission(request.user, "scores.review")
            ),
        }
    )

@staff_required
@login_required
@school_permission_required("scores.approve")
def approve_allocation(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation,
        id=allocation_id,
        school_class__school=request.user.school,
    )

    services.ensure_can_approve(
        request.user,
        allocation,
    )

    if request.method == 'POST':
        services.approve_allocation_results(
            allocation,
            user=request.user,
        )
        return _redirect_with_query(request)

    students = services.get_students_for_allocation(allocation)

    student_score_pairs = services.get_student_score_pairs(
        allocation,
        students,
    )

    return render(
        request,
        'scores/approve_allocation.html',
        {
            'allocation': allocation,
            'student_score_pairs': student_score_pairs,
            'current_query': request.GET.urlencode(),
            'can_return_for_correction': (
                is_management(request.user)
                and user_has_permission(request.user, "scores.approve")
            ),
        }
    )

@staff_required
@login_required
@require_POST
def return_allocation(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation,
        id=allocation_id,
        school_class__school=request.user.school,
    )

    services.return_allocation_for_correction(
        allocation,
        user=request.user,
    )

    return _redirect_with_query(request)

@staff_required
@login_required
@school_permission_required("scores.publish")
def publish_allocation(request, allocation_id):
    allocation = get_object_or_404(
        SubjectAllocation,
        id=allocation_id,
        school_class__school=request.user.school,
    )

    services.ensure_can_publish(
        request.user,
        allocation,
    )

    services.publish_allocation_results(
        allocation,
        user=request.user,
    )

    return _redirect_with_query(request)


@staff_required
@login_required
@school_permission_required("scores.publish")
@require_POST
def publish_all_approved_allocations(request):
    school = request.user.school

    term_id = request.POST.get("term")
    class_id = request.POST.get("class")

    if not term_id:
        messages.error(request, "Please select an academic term.")
        return redirect("select_allocation")

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=school,
    )

    selected_class = None

    if class_id:
        selected_class = get_object_or_404(
            SchoolClass,
            id=class_id,
            school=school,
        )

    allocations = SubjectAllocation.objects.filter(
        school_class__school=school,
        term=term,
        status=SubjectAllocation.Status.APPROVED,
    ).select_related(
        "school_class",
        "subject",
        "teacher",
    )

    if selected_class:
        allocations = allocations.filter(
            school_class=selected_class,
        )

    published_count = 0

    with transaction.atomic():
        for allocation in allocations:
            services.ensure_can_publish(
                request.user,
                allocation,
            )

            services.publish_allocation_results(
                allocation,
                user=request.user,
            )

            published_count += 1

    if published_count:
        messages.success(
            request,
            f"Successfully published {published_count} approved allocation(s).",
        )
    else:
        messages.info(
            request,
            "There are no approved results available to publish for this selection.",
        )

    from django.urls import reverse

    query_params = {
        "session": term.session_id,
        "term": term.id,
    }

    if selected_class:
        query_params["class"] = selected_class.id

    url = reverse("select_allocation")
    return redirect(f"{url}?{urlencode(query_params)}")

@login_required
@staff_required
@school_permission_required("scores.view")
def class_results(request):
    school = request.user.school

    teacher = get_teacher(request.user)

    if teacher and teacher.is_class_teacher:
        classes = SchoolClass.objects.filter(
            id=teacher.assigned_class_id,
            school=school,
        )
    else:
        classes = SchoolClass.objects.filter(
            school=school
        )

    # -------------------------------------------------
    # ACADEMIC SESSIONS
    # -------------------------------------------------

    sessions = sort_sessions_chronologically(
        AcademicSession.objects.filter(school=school)
    )

    results = None
    selected_class = None
    selected_session = None
    selected_term = None

    class_id = request.GET.get('class')
    session_id = request.GET.get('session')
    term_id = request.GET.get('term')

    # -------------------------------------------------
    # SELECT SESSION
    # -------------------------------------------------

    if session_id:
        selected_session = get_object_or_404(
            AcademicSession,
            id=session_id,
            school=school,
        )

    # -------------------------------------------------
    # TERMS
    #
    # Only show terms belonging to the selected
    # academic session.
    # -------------------------------------------------

    if selected_session:
        terms = Term.objects.filter(
            session=selected_session,
            session__school=school,
        ).order_by(
            'name'
        )
    else:
        terms = Term.objects.none()

    # -------------------------------------------------
    # SELECT CLASS + TERM
    # -------------------------------------------------
    active_student_count = 0
    if class_id and session_id and term_id:

        if teacher and teacher.is_class_teacher:
            if teacher.assigned_class_id != int(class_id):
                raise PermissionDenied(
                    "You can only view results for your assigned class."
                )

        selected_class = get_object_or_404(
            SchoolClass,
            id=class_id,
            school=school,
        )

        # The term MUST belong to the selected session
        # and the current school.
        selected_term = get_object_or_404(
            Term,
            id=term_id,
            session=selected_session,
            session__school=school,
        )

        # -------------------------------------------------
        # EXISTING RESULT CALCULATION
        #
        # Leave this completely unchanged.
        # -------------------------------------------------

        results = get_class_results(
            selected_class,
            selected_term,
        )
        
        active_student_count = Student.objects.filter(
            school_class=selected_class,
            user__school=school,
            is_active=True,
        ).count()

    return render(
        request,
        'scores/class_results.html',
        {
            'classes': classes,
            'sessions': sessions,
            'terms': terms,
            'results': results,
            'selected_class': selected_class,
            'selected_session': selected_session,
            'selected_term': selected_term,
            'active_student_count': active_student_count,
        }
    )

def _get_report_return_url(request, student):
    next_url = request.POST.get("next") or request.GET.get("next")

    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url

    if get_student(request.user):
        return reverse(
            "select_report_term",
            kwargs={"student_id": student.id},
        )

    return reverse("class_results")

@staff_required
@login_required
def edit_report_extra(request, student_id, term_id):
    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school,
    )
    
    
    if not  can_edit_report_extra(
        request.user,
        student,
    ):
        raise PermissionDenied(
            "You do not have permission to edit this student's report details."
        )
        
    has_teacher_remark_permission = user_has_permission(
        request.user,
        "reports.teacher_remark",
    )
    
    has_principal_remark_permission = user_has_permission(
            request.user,
            "reports.principal_remark",
    )
    
    if not (
        has_teacher_remark_permission
        or has_principal_remark_permission
    ):
        raise PermissionDenied(
            "You do not have permission to edit report-card details."
        )
    
    return_url = _get_report_return_url(request, student)
    
    extra, created = ReportCardExtra.objects.get_or_create(
        student=student,
        term=term,
    )
    
    report_context = services.build_report_card_context(
        student,
        term,
    )

    generated_principal_remark = services.get_principal_remark(
        report_context["overall_percentage"],
        extra.principal_remark,
    )

    generated_remarks = set(services.PRINCIPAL_REMARKS.values())

    if request.method == 'POST':
        post_data = request.POST.copy()

        posted_remark = post_data.get("principal_remark", "")

        if (
            has_principal_remark_permission
            and posted_remark in ("", *generated_remarks)
            and extra.principal_remark in ("", *generated_remarks)
        ):
            post_data["principal_remark"] = generated_principal_remark

        form = ReportCardExtraForm(
            post_data,
            instance=extra,
            user=request.user,
        )

        if form.is_valid():
            form.save()
            return redirect(
                f"{reverse('report_card', kwargs={
                    'student_id': student.id,
                    'term_id': term.id,
                })}?{urlencode({'next': return_url})}"
            )
    else:
        form = ReportCardExtraForm(
            instance=extra,
            user=request.user,
        )

        if "principal_remark" in form.fields:
            form.initial["principal_remark"] = generated_principal_remark

    return render(
        request,
        'scores/edit_report_extra.html',
        {
            'form': form,
            'student': student,
            'term': term,
            'return_url': return_url,
        }
    )

@login_required
@staff_required
def edit_teacher_remark(request, student_id, term_id):
    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school,
    )

    if not can_edit_report_extra(request.user, student):
        raise PermissionDenied(
            "You do not have permission to edit this student's report details."
        )

    if not user_has_permission(
        request.user,
        "reports.teacher_remark",
    ):
        raise PermissionDenied(
            "You do not have permission to edit teacher remarks."
        )
    
    return_url = _get_report_return_url(request, student)

    extra, created = ReportCardExtra.objects.get_or_create(
        student=student,
        term=term,
    )

    if request.method == "POST":
        form = TeacherRemarkForm(
            request.POST,
            instance=extra,
        )

        if form.is_valid():
            form.save()

            return redirect(
                f"{reverse('report_card', kwargs={
                    'student_id': student.id,
                    'term_id': term.id,
                })}?{urlencode({'next': return_url})}"
            )
    else:
        form = TeacherRemarkForm(
            instance=extra,
        )

    return render(
        request,
        "scores/edit_teacher_remark.html",
        {
            "form": form,
            "student": student,
            "term": term,
            'return_url': return_url,
        },
    )

@login_required
def report_card(request, student_id, term_id):
    student = get_object_or_404(Student, id=student_id)
    term = get_object_or_404(Term, id=term_id)
    services.check_report_card_access(request.user, student, term)

    extra = ReportCardExtra.objects.filter(student=student, term=term).first()
    context = services.build_report_card_context(student, term)
    context.update({'student': student, 'term': term, 'extra': extra})
    context['return_url'] = _get_report_return_url(
        request,
        student,
    )
    context["principal_remark"] = services.get_principal_remark(
        context["overall_percentage"],
        extra.principal_remark if extra else "",
    )

    return render(request, 'scores/report_card.html', context)


@login_required
@feature_required("ADVANCED_REPORTING")
def report_card_pdf(request, student_id, term_id):
    student = get_object_or_404(Student, id=student_id)
    term = get_object_or_404(Term, id=term_id)
    services.check_report_card_access(request.user, student, term)

    extra = ReportCardExtra.objects.filter(student=student, term=term).first()
    context = services.build_report_card_context(student, term)
    context.update({'student': student, 'term': term, 'extra': extra})
    context["principal_remark"] = services.get_principal_remark(
        context["overall_percentage"],
        extra.principal_remark if extra else "",
    )

    template = get_template('scores/report_card.html')
    html_string = template.render(context, request=request)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{student.admission_number}_report_card.pdf"'
    HTML(string=html_string, base_url=request.build_absolute_uri('/')).write_pdf(response)
    return response

@login_required
@staff_required
@school_permission_required("scores.view")
@feature_required("ADVANCED_REPORTING")
def class_report_cards_pdf(request, class_id, term_id):
    school = request.user.school
    teacher = get_teacher(request.user)

    if teacher and teacher.is_class_teacher:
        if teacher.assigned_class_id != class_id:
            raise PermissionDenied(
                "You can only download reports for your assigned class."
            )

    selected_class = get_object_or_404(
        SchoolClass,
        id=class_id,
        school=school,
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=school,
    )

    students = Student.objects.filter(
        school_class=selected_class,
        user__school=school,
        is_active=True,
    ).select_related(
        "user",
        "school_class",
    ).order_by(
        "user__last_name",
        "user__first_name",
        "admission_number",
    )

    if not students.exists():
        messages.warning(
            request,
            "There are no active students in this class."
        )
        return redirect(
            f"{reverse('class_results')}?"
            f"class={class_id}&session={term.session_id}&term={term.id}"
        )

    reports = []

    for student in students:
        services.check_report_card_access(
            request.user,
            student,
            term,
        )

        context = services.build_report_card_context(student, term)

        extra = ReportCardExtra.objects.filter(
            student=student,
            term=term,
        ).first()

        reports.append({
            **context,
            "student": student,
            "term": term,
            "extra": extra,
            "principal_remark": services.get_principal_remark(
                context["overall_percentage"],
                extra.principal_remark if extra else "",
            ),
        })

    template = get_template("scores/class_report_cards_pdf.html")

    html_string = template.render(
        {
            "reports": reports,
            "bulk_mode": True,
        },
        request=request,
    )

    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="class_{selected_class.id}_'
        f'term_{term.id}_report_cards.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri("/"),
    ).write_pdf(response)

    return response

@login_required
def select_report_term(request, student_id):
    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    student_profile = get_student(request.user)
    if student_profile and student_profile.id != student.id:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You can only view your own report cards.")

    terms = sort_terms_chronologically(
        Term.objects.filter(
            session__school=student.school
        )
    )
    return render(request, 'scores/select_report_term.html', {
        'student': student,
        'terms': terms,
    })