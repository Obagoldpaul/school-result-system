from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from .forms import StudentRegistrationForm, SchoolClassForm
from .models import Student, SchoolClass, Department
from accounts.decorators import staff_required, management_required
from accounts.permissions import school_permission_required
from django.db import models, transaction
from students.models import StudentClassHistory
from students.services import change_student_class
from subjects.models import Subject
from django.core.mail import EmailMessage, send_mail
from django.db.models.functions import Lower

from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from core.utils.image_optimizer import optimize_image
from django.core.paginator import Paginator

from django.views.decorators.http import require_POST

from django.template.loader import get_template
from django.http import HttpResponse, HttpResponseBadRequest
from weasyprint import HTML
from academics.models import SchoolSettings


from core.choices import (
    NIGERIAN_STATES,
    NIGERIAN_LGAS,
    NATIONALITY_CHOICES,
    RELIGION_CHOICES,
)

@school_permission_required("students.add")
@login_required
def register_student(request):
    if request.method == "POST":
        form = StudentRegistrationForm(
            request.POST,
            request.FILES,
            user=request.user,
        )

        if form.is_valid():
            student = form.save()
            
            # Apply the student's department default electives.
            if student.department_id:

                default_electives = student.department.default_electives.filter(
                    school=student.user.school,
                    is_elective=True,
                    is_active=True,
                    classsubject__school_class=student.school_class,
                ).distinct()

                student.elective_subjects.set(default_electives)

            # Send a secure password setup link if an email address was provided.
            if student.user.email:
                token = default_token_generator.make_token(
                    student.user
                )

                uid = urlsafe_base64_encode(
                    force_bytes(student.user.pk)
                )

                setup_url = request.build_absolute_uri(
                    reverse(
                        "set_password",
                        kwargs={
                            "uidb64": uid,
                            "token": token,
                        },
                    )
                )

                school = request.user.school

                email_message = EmailMessage(
                    subject=f"{school.name} - Set Up Your Password",
                    body=(
                        f"Hello {student.user.get_full_name()},\n\n"
                        f"Your student account has been created on "
                        f"Paul SchoolHub for {school.name}.\n\n"
                        f"Username: {student.user.username}\n\n"
                        f"Set your password using this link:\n\n"
                        f"{setup_url}\n\n"
                        f"This link is valid for 72 hours and can only be "
                        f"used once.\n\n"
                        f"For further enquiries, you can contact "
                        f"{school.name}:\n"
                        f"{'Email: ' + school.email + chr(10) if school.email else ''}"
                        f"{'Phone: ' + school.phone + chr(10) if school.phone else ''}\n"
                        f"If you did not expect this email, please contact "
                        f"{school.name}.\n\n"
                        f"Regards,\n"
                        f"{school.name}\n"
                        f"Powered by Paul SchoolHub"
                    ),
                    from_email=(
                        f"{school.name} via Paul SchoolHub "
                        f"<noreply@paulschoolhub.com.ng>"
                    ),
                    to=[student.user.email],
                    cc=["noreply@paulschoolhub.com.ng"],
                    headers=(
                        {"Reply-To": school.email}
                        if school.email
                        else {}
                    ),
                )

                email_message.send(fail_silently=True)

            return redirect("student_list")

    else:
        form = StudentRegistrationForm(
            user=request.user,
        )

    print(form)
    print(form["lin"])

    return render(
        request,
        "students/register_student.html",
        {
            "form": form,
            "student_list_url": "/students/",
            "nigerian_lgas": NIGERIAN_LGAS,
        },
    )

@school_permission_required("students.view")
@login_required
def student_list(request):

    status = request.GET.get("status", "ACTIVE")

    students = Student.objects.filter(
        user__school=request.user.school
    )

    if status != "ALL":
        students = students.filter(
            admission_status=status
        )

    students = students.select_related(
        "user",
        "school_class",
        "department"
    ).order_by(
        Lower("user__last_name"),
        Lower("user__first_name"),
        "id",
    )

    account_status = request.GET.get("account_status", "all")

    if account_status == "active":
        students = students.filter(is_active=True)
    elif account_status == "deactivated":
        students = students.filter(is_active=False)


    class_id = request.GET.get("class")

    if class_id:
        students = students.filter(
            school_class_id=class_id
        )

    search = request.GET.get("search", "")

    if search:
        students = students.filter(
            models.Q(user__first_name__icontains=search) |
            models.Q(user__last_name__icontains=search) |
            models.Q(admission_number__icontains=search) |
            models.Q(lin__icontains=search)
        )
    
    paginator = Paginator(students, 25)
    page_number = request.GET.get("page")
    students = paginator.get_page(page_number)

    classes = SchoolClass.objects.filter(
        school=request.user.school
    )

    section_order = [
        SchoolClass.Section.PRE_PRIMARY,
        SchoolClass.Section.PRIMARY,
        SchoolClass.Section.JUNIOR_SECONDARY,
        SchoolClass.Section.SENIOR_SECONDARY,
    ]

    section_labels = dict(
        SchoolClass.Section.choices
    )
    
    selected_class_obj = (
        classes.filter(pk=class_id).first()
        if class_id
        else None
    )

    if selected_class_obj and selected_class_obj.section in [
        SchoolClass.Section.PRE_PRIMARY,
        SchoolClass.Section.PRIMARY,
    ]:
        learner_label = "Pupil"
        learner_label_plural = "Pupils"
    elif selected_class_obj:
        learner_label = "Student"
        learner_label_plural = "Students"
    else:
        learner_label = "Learner"
        learner_label_plural = "Learners"

    grouped_classes = []

    for section in section_order:

        section_classes = classes.filter(
            section=section
        ).order_by("name")

        if section_classes.exists():

            grouped_classes.append({
                "label": section_labels[section],
                "classes": section_classes,
            })

    status_choices = Student._meta.get_field(
        "admission_status"
    ).choices

    return render(
        request,
        "students/student_list.html",
        {
            "students": students,
            "classes": classes,
            "grouped_classes": grouped_classes,
            "selected_class": int(class_id) if class_id else None,
            "search": search,
            "selected_status": status,
            "status_choices": status_choices,
            "selected_account_status": account_status,
            
            "learner_label": learner_label,
            "learner_label_plural": learner_label_plural,
        },
    )

@school_permission_required("students.view")
@login_required
def student_list_pdf(request):

    school = request.user.school

    scope = request.GET.get("scope", "all")

    if scope not in ("all", "selected"):
        return HttpResponseBadRequest("Invalid export scope.")

    status = request.GET.get("status", "ACTIVE")

    valid_statuses = {
        value
        for value, label in Student._meta.get_field(
            "admission_status"
        ).choices
    }

    if status != "ALL" and status not in valid_statuses:
        return HttpResponseBadRequest("Invalid admission status.")

    students = Student.objects.filter(
        user__school=school
    ).select_related(
        "user",
        "school_class",
        "department",
    )

    if status != "ALL":
        students = students.filter(
            admission_status=status
        )

    account_status = request.GET.get("account_status", "all")

    if account_status == "active":
        students = students.filter(is_active=True)

    elif account_status == "deactivated":
        students = students.filter(is_active=False)

    search = request.GET.get("search", "").strip()

    if search:
        students = students.filter(
            models.Q(user__first_name__icontains=search) |
            models.Q(user__last_name__icontains=search) |
            models.Q(admission_number__icontains=search) |
            models.Q(lin__icontains=search)
        )

    selected_class = None

    if scope == "selected":

        class_id = request.GET.get("class")

        if not class_id:
            return HttpResponseBadRequest(
                "Please select a class."
            )

        selected_class = get_object_or_404(
            SchoolClass,
            id=class_id,
            school=school,
        )

        students = students.filter(
            school_class=selected_class
        )

    students = students.order_by(
        Lower("school_class__name"),
        Lower("user__last_name"),
        Lower("user__first_name"),
        "id",
    )

    grouped_students = {}

    for student in students:

        grouped_students.setdefault(
            student.school_class_id,
            {
                "school_class": student.school_class,
                "students": [],
            }
        )["students"].append({
            "student": student,
            "account_setup": (
                "Completed"
                if student.user.has_usable_password()
                else "Pending"
            ),
        })

    if scope == "selected":

        class_sections = [{
            "school_class": selected_class,
            "students": grouped_students.get(
                selected_class.id,
                {"students": []},
            )["students"],
        }]

    else:

        classes = SchoolClass.objects.filter(
            school=school
        )

        class_sections = []

        section_order = [
            SchoolClass.Section.PRE_PRIMARY,
            SchoolClass.Section.PRIMARY,
            SchoolClass.Section.JUNIOR_SECONDARY,
            SchoolClass.Section.SENIOR_SECONDARY,
        ]

        for section in section_order:

            section_classes = classes.filter(
                section=section
            ).order_by("name")

            for school_class in section_classes:

                if school_class.id in grouped_students:

                    class_sections.append(
                        grouped_students[school_class.id]
                    )

    try:
        school_settings = SchoolSettings.load(school)

    except SchoolSettings.DoesNotExist:
        school_settings = None

    primary_color = (
        school_settings.primary_color
        if school_settings
        else "#1F4E79"
    )

    try:
        red = int(primary_color[1:3], 16)
        green = int(primary_color[3:5], 16)
        blue = int(primary_color[5:7], 16)

        table_header_color = "#{:02X}{:02X}{:02X}".format(
            round(red * 0.12 + 255 * 0.88),
            round(green * 0.12 + 255 * 0.88),
            round(blue * 0.12 + 255 * 0.88),
        )

    except (ValueError, IndexError):
        table_header_color = "#F0F3F6"
    
    status_labels = dict(
        Student._meta.get_field(
            "admission_status"
        ).choices
    )

    status_label = (
        "All Statuses"
        if status == "ALL"
        else status_labels[status]
    )

    template = get_template(
        "students/student_list_pdf.html"
    )

    html_string = template.render(
        {
            "school_settings": school_settings,
            "class_sections": class_sections,
            "status_label": status_label,
            "table_header_color": table_header_color,
        },
        request=request,
    )

    response = HttpResponse(
        content_type="application/pdf"
    )

    filename = (
        f"{selected_class.name}_student_list.pdf"
        if selected_class
        else "all_classes_student_list.pdf"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri("/"),
    ).write_pdf(response)

    return response


@school_permission_required("classes.view")
@login_required
def class_management(request):

    classes = (
        SchoolClass.objects
        .filter(
            school=request.user.school
        )
        .annotate(
            student_count=models.Count(
                "student"
            )
        )
        .order_by(
            "section",
            "name",
        )
    )

    sections = [
        (
            SchoolClass.Section.PRE_PRIMARY,
            "Pre-Primary",
        ),
        (
            SchoolClass.Section.PRIMARY,
            "Primary",
        ),
        (
            SchoolClass.Section.JUNIOR_SECONDARY,
            "Junior Secondary",
        ),
        (
            SchoolClass.Section.SENIOR_SECONDARY,
            "Senior Secondary",
        ),
    ]

    section_classes = []

    for section_value, section_label in sections:

        section_class_list = [
            school_class
            for school_class in classes
            if school_class.section == section_value
        ]

        section_classes.append({
            "value": section_value,
            "label": section_label,
            "classes": section_class_list,
        })

    return render(
        request,
        "students/class_management.html",
        {
            "section_classes": section_classes,
            "class_count": classes.count(),
        },
    )
    
@school_permission_required("classes.manage")
@login_required
def add_class(request):
    if request.method == "POST":
        form = SchoolClassForm(
            request.POST,
            user=request.user
        )

        if form.is_valid():
            school_class = form.save(commit=False)
            school_class.school = request.user.school
            school_class.save()

            messages.success(
                request,
                f"{school_class.name} was created successfully."
            )

            return redirect("class_management")

    else:
        form = SchoolClassForm(user=request.user)

    return render(
        request,
        "students/class_form.html",
        {
            "form": form,
            "page_title": "Add Class",
        }
    )


@school_permission_required("classes.manage")
@login_required
def edit_class(request, class_id):
    school_class = get_object_or_404(
        SchoolClass,
        id=class_id,
        school=request.user.school
    )

    if request.method == "POST":
        form = SchoolClassForm(
            request.POST,
            instance=school_class,
            user=request.user
        )

        if form.is_valid():
            school_class = form.save()

            messages.success(
                request,
                f"{school_class.name} was updated successfully."
            )

            return redirect("class_management")

    else:
        form = SchoolClassForm(
            instance=school_class,
            user=request.user
        )

    return render(
        request,
        "students/class_form.html",
        {
            "form": form,
            "page_title": "Edit Class",
            "school_class": school_class,
        }
    )

@require_POST
@school_permission_required("classes.manage")
@login_required
def toggle_class_status(request, class_id):
    school_class = get_object_or_404(
        SchoolClass,
        id=class_id,
        school=request.user.school
    )

    school_class.is_active = not school_class.is_active
    school_class.save(update_fields=["is_active"])

    status = "activated" if school_class.is_active else "deactivated"

    messages.success(
        request,
        f"{school_class.name} was {status} successfully."
    )

    return redirect("class_management")

@school_permission_required("students.change")
@login_required
@transaction.atomic
def edit_student(request, student_id):
    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    if request.method == 'POST':

        # -------------------------
        # USER INFORMATION
        # -------------------------

        student.user.first_name = request.POST.get('first_name', '').strip()
        student.user.other_name = request.POST.get('other_name', '').strip()
        student.user.last_name = request.POST.get('last_name', '').strip()
        student.user.email = request.POST.get('email', '').strip()
        student.user.phone_number = request.POST.get('phone_number', '').strip()

        student.user.save()

        # -------------------------
        # ACADEMIC INFORMATION
        # -------------------------

        school_class_id = request.POST.get('school_class')

        school_class = get_object_or_404(
            SchoolClass,
            id=school_class_id,
            school=request.user.school,
        )

        

        department_id = request.POST.get('department')

        if department_id:
            department = get_object_or_404(
                Department,
                id=department_id,
                school=request.user.school,
            )
            student.department = department
        else:
            student.department = None

        student.lin = request.POST.get('lin', '').strip() or None

        # -------------------------
        # PERSONAL INFORMATION
        # -------------------------

        student.date_of_birth = (
            request.POST.get('date_of_birth')
            or None
        )

        student.gender = request.POST.get('gender', '')

        student.state_of_origin = request.POST.get(
            'state_of_origin', ''
        ).strip()

        student.local_government = request.POST.get(
            'local_government', ''
        ).strip()

        student.nationality = request.POST.get(
            'nationality', 'Nigerian'
        ).strip()

        student.religion = request.POST.get(
            'religion', ''
        ).strip()

        student.home_address = request.POST.get(
            'home_address', ''
        ).strip()

        # -------------------------
        # HEALTH INFORMATION
        # -------------------------

        student.blood_group = request.POST.get(
            'blood_group', ''
        )

        student.genotype = request.POST.get(
            'genotype', ''
        ).strip()

        student.medical_condition = request.POST.get(
            'medical_condition', ''
        ).strip()

        # -------------------------
        # GUARDIAN INFORMATION
        # -------------------------

        student.guardian_name = request.POST.get(
            'guardian_name', ''
        ).strip()

        student.guardian_relationship = request.POST.get(
            'guardian_relationship', ''
        ).strip()

        student.guardian_phone = request.POST.get(
            'guardian_phone', ''
        ).strip()

        student.guardian_email = request.POST.get(
            'guardian_email', ''
        ).strip()

        # -------------------------
        # EMERGENCY CONTACT
        # -------------------------

        student.emergency_contact_name = request.POST.get(
            'emergency_contact_name', ''
        ).strip()

        student.emergency_contact_phone = request.POST.get(
            'emergency_contact_phone', ''
        ).strip()

        # -------------------------
        # ADMISSION INFORMATION
        # -------------------------

        student.admission_date = (
            request.POST.get('admission_date')
            or None
        )

        student.previous_school = request.POST.get(
            'previous_school', ''
        ).strip()

        student.admission_status = request.POST.get(
            'admission_status',
            'ACTIVE'
        )

        student.is_active = (
            request.POST.get('is_active') == 'on'
        )

        # -------------------------
        # PASSPORT
        # -------------------------

        if request.FILES.get('passport'):
            student.passport = optimize_image(request.FILES['passport'])
            
        student.save()
        
        change_student_class(
            student=student,
            new_class=school_class,
            changed_by=request.user,
            change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
            reason=request.POST.get("class_change_reason", ""),
        )

        # -------------------------
        # ELECTIVE SUBJECTS
        # -------------------------

        elective_ids = request.POST.getlist('electives')

        valid_electives = Subject.objects.filter(
            id__in=elective_ids,
            school=request.user.school,
            is_elective=True,
            is_active=True,
        )

        student.elective_subjects.set(valid_electives)

        return redirect('student_list')


    classes = SchoolClass.objects.filter(
        school=request.user.school
    )

    departments = Department.objects.filter(
        school=request.user.school
    )
    electives = Subject.objects.filter(
        school=request.user.school,
        is_elective=True,
        is_active=True,
    )

    return render(
        request,
        'students/edit_student.html',
        {
            'student': student,
            'classes': classes,
            'departments': departments,
            'electives': electives,
            'blood_groups': Student.BLOOD_GROUPS,
            'nigerian_states': NIGERIAN_STATES,
            'nigerian_lgas': NIGERIAN_LGAS,
            'nationality_choices': NATIONALITY_CHOICES,
            'religion_choices': RELIGION_CHOICES,
        }
    )
    
@school_permission_required("classes.promote")
@login_required
@transaction.atomic
def promote_class(request):

    classes = SchoolClass.objects.filter(
        school=request.user.school
    )

    if request.method == 'POST':

        from_class_id = request.POST.get('from_class')
        to_class_id = request.POST.get('to_class')
        action = request.POST.get('action')

        from_class = get_object_or_404(
            SchoolClass,
            id=from_class_id,
            school=request.user.school,
        )

        to_class = None

        if to_class_id:
            to_class = get_object_or_404(
                SchoolClass,
                id=to_class_id,
                school=request.user.school,
            )

        students = Student.objects.filter(
            school_class_id=from_class_id,
            user__school=request.user.school,
            is_active=True
        )

        if action == "promote":

            if from_class_id and to_class_id and from_class_id != to_class_id:

                count = 0

                for student in students.select_for_update().select_related(
                    "user",
                    "school_class",
                ):

                    change_student_class(
                        student=student,
                        new_class=to_class,
                        changed_by=request.user,
                        change_type=StudentClassHistory.ChangeType.PROMOTION,
                        reason=request.POST.get(
                            "class_change_reason",
                            "",
                        ),
                    )

                    student.admission_status = "ACTIVE"
                    student.is_active = True
                    student.save(
                        update_fields=[
                            "admission_status",
                            "is_active",
                        ]
                    )

                    count += 1

                return render(
                    request,
                    'students/promote_result.html',
                    {
                        'count': count,
                        'action': 'Promoted',
                        'from_class': from_class,
                        'to_class': to_class,
                    }
                )


        elif action == "graduate":

            count = students.update(
                admission_status="GRADUATED",
                is_active=False
            )

            return render(
                request,
                'students/promote_result.html',
                {
                    'count': count,
                    'action': 'Graduated',
                    'from_class': from_class,
                }
            )


    return render(
        request,
        'students/promote_class.html',
        {
            'classes': classes
        }
    )

@school_permission_required("students.view")
@login_required
def student_profile(request, student_id):

    student = get_object_or_404(
        Student.objects.select_related(
            "user",
            "school_class",
            "department",
        ),
        id=student_id,
        user__school=request.user.school,
    )

    class_history = student.class_history.select_related(
        "previous_class",
        "new_class",
        "changed_by",
    )

    return render(
        request,
        "students/student_profile.html",
        {
            "student": student,
            "class_history": class_history,
        },
    )
    
@management_required
@school_permission_required("students.change")
@login_required
@require_POST
def deactivate_student(request, student_id):

    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    student.is_active = False
    student.save(update_fields=["is_active"])

    return redirect("student_list")


@management_required
@school_permission_required("students.change")
@login_required
@require_POST
def activate_student(request, student_id):

    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school,
    )

    student.is_active = True
    student.save(update_fields=["is_active"])

    return redirect("student_list")
    
