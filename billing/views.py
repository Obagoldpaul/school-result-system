from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.template.loader import get_template
from django.http import HttpResponse, JsonResponse
from weasyprint import HTML
from accounts.decorators import management_required
from accounts.permissions import (
    feature_required,
    can_manage_billing,
    is_student,
    user_has_permission,
)
from accounts.permissions import school_permission_required
from accounts.utils import get_current_term
from students.models import Student, SchoolClass
from academics.models import (
    AcademicSession,
    Term,
    SchoolSettings,
)
from .forms import (
    FeeCategoryForm,
    FeeAssignmentForm,
    BulkOptionalFeeAssignmentForm,
    PaymentForm,
    OpeningBalanceForm,
    PaymentAllocationFormSet,
    StudentBillForm,
    OpeningBalancePaymentForm,
)
from .models import (
    FeeCategory,
    FeeAssignment,
    Payment,
    OpeningBalance,
    OpeningBalancePayment,
    PaymentAllocation,
    OptionalFeeEnrollment,
    get_fee_assignments_for_student,
    get_student_fee_breakdown,
    get_student_account_summary,
    get_current_term_billing_summary,
)
from django.db.models import Sum, Count
from django.db.models import Q
from django.db import models
from django.contrib import messages
from accounts.decorators import billing_required, feature_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django import forms
from decimal import Decimal
from academics.utils import (
    get_term_order,
    sort_terms_chronologically,
    sort_sessions_chronologically,
)


@login_required
@school_permission_required("billing.view")
@billing_required
@feature_required("BILLING")
def billing_dashboard(request):

    school = request.user.school
    current_term = get_current_term(request.user)

    total_students = Student.objects.filter(
        school_class__school=school,
        is_active=True
    ).count()

    total_fee_assignments = FeeAssignment.objects.filter(
        fee_category__school=school,
        is_active=True,
    ).count()
    
    total_fee_categories = FeeCategory.objects.filter(
        school=school,
        is_active=True,
    ).count()

    compulsory_assignments = FeeAssignment.objects.filter(
        fee_category__school=school,
        fee_category__category_type="COMPULSORY",
        is_active=True,
    ).count()

    optional_assignments = FeeAssignment.objects.filter(
        fee_category__school=school,
        fee_category__category_type="OPTIONAL",
        is_active=True,
    ).count()

    total_opening_balances = OpeningBalance.objects.filter(
        student__user__school=school
    ).count()

    total_payments = Payment.objects.filter(
        student__user__school=school
    ).count()

    recent_payments = Payment.objects.select_related(
        "student",
        "student__user",
        "term",
        "recorded_by"
    ).filter(
        student__user__school=school
    ).order_by(
        "-date_paid"
    )[:5]

    total_collected = Payment.objects.filter(
        student__user__school=school
    ).aggregate(
        total=Sum("amount")
    )["total"] or 0

    current_term_collected = 0
    expected_revenue = 0
    collection_rate = 0
    students_owing = 0
    outstanding = 0

    if current_term:

        students = Student.objects.filter(
            user__school=school,
            is_active=True
        )

        # ---------------------------------------------------------
        # CURRENT TERM PAYMENTS
        # ---------------------------------------------------------

        current_term_collected = Payment.objects.filter(
            student__user__school=school,
            term=current_term,
        ).aggregate(
            total=Sum("amount")
        )["total"] or 0

        # ---------------------------------------------------------
        # CURRENT TERM BILLING SUMMARY
        #
        # Uses bulk queries to calculate expected revenue,
        # outstanding balances and students owing.
        # ---------------------------------------------------------

        billing_summary = get_current_term_billing_summary(
            students,
            current_term,
            count_owing_by_recorded_payments=True,
        )

        expected_revenue = billing_summary["expected_revenue"]
        outstanding = billing_summary["outstanding"]
        students_owing = billing_summary["students_owing"]

        # ---------------------------------------------------------
        # COLLECTION RATE
        #
        # Keep the school-wide collection total, including
        # payments from inactive students.
        # ---------------------------------------------------------

        if expected_revenue > 0:
            collection_rate = (
                current_term_collected / expected_revenue
            ) * 100

    context = {

        "current_term": current_term,

        "total_students": total_students,

        "total_fee_assignments": total_fee_assignments,
        
        "total_fee_categories": total_fee_categories,

        "compulsory_assignments": compulsory_assignments,

        "optional_assignments": optional_assignments,

        "total_opening_balances": total_opening_balances,

        "total_payments": total_payments,

        "total_collected": total_collected,
        
        "current_term_collected": current_term_collected,

        "students_owing": students_owing,

        "outstanding": outstanding,

        "expected_revenue": expected_revenue,

        "collection_rate": round(collection_rate, 2),

        "recent_payments": recent_payments,

    }

    return render(
        request,
        "billing/dashboard.html",
        context,
    )
    
@login_required
@school_permission_required("billing.view")
@billing_required
def term_financial_report(request):

    school = request.user.school

    session_id = request.GET.get("session")
    term_id = request.GET.get("term")

    current_term = get_current_term(request.user)

    # ---------------------------------------------------------
    # DEFAULT SESSION / TERM
    # ---------------------------------------------------------

    if not session_id and current_term:
        session_id = str(current_term.session_id)

    if not term_id and current_term:
        if (
            not session_id
            or str(current_term.session_id) == str(session_id)
        ):
            term_id = str(current_term.id)

    session = None
    term = None

    # ---------------------------------------------------------
    # SELECT SESSION
    # ---------------------------------------------------------

    if session_id:

        session = get_object_or_404(
            AcademicSession,
            id=session_id,
            school=school,
        )

    # ---------------------------------------------------------
    # SELECT TERM
    # ---------------------------------------------------------

    if term_id:

        if session:

            term = get_object_or_404(
                Term,
                id=term_id,
                session=session,
                session__school=school,
            )

        else:

            term = get_object_or_404(
                Term,
                id=term_id,
                session__school=school,
            )

            session = term.session
            session_id = str(term.session_id)

    # ---------------------------------------------------------
    # STUDENTS
    # ---------------------------------------------------------

    students = (
        Student.objects
        .filter(
            user__school=school,
            is_active=True,
        )
        .select_related(
            "user",
            "school_class",
            "department",
        )
        .order_by(
            "school_class__name",
            "user__last_name",
            "user__first_name",
        )
    )

    # ---------------------------------------------------------
    # REPORT TOTALS
    # ---------------------------------------------------------

    expected_revenue = Decimal("0.00")
    collected = Decimal("0.00")
    outstanding = Decimal("0.00")

    students_owing = 0
    students_fully_paid = 0

    student_rows = []

    category_totals = {}

    if term:

        # -----------------------------------------------------
        # TOTAL PAYMENTS
        # -----------------------------------------------------

        payment_queryset = Payment.objects.filter(
            student__user__school=school,
            term=term,
        )

        collected = (
            payment_queryset.aggregate(
                total=Sum("amount")
            )["total"]
            or Decimal("0.00")
        )

        payment_count = payment_queryset.count()

        # -----------------------------------------------------
        # PAYMENT METHOD TOTALS
        # -----------------------------------------------------

        payment_method_totals = {}

        for method_code, method_label in Payment.PAYMENT_METHODS:

            method_total = (
                payment_queryset
                .filter(
                    payment_method=method_code,
                )
                .aggregate(
                    total=Sum("amount")
                )["total"]
                or Decimal("0.00")
            )

            method_count = payment_queryset.filter(
                payment_method=method_code,
            ).count()

            payment_method_totals[method_code] = {
                "label": method_label,
                "count": method_count,
                "amount": method_total,
            }

        # -----------------------------------------------------
        # STUDENT FINANCIAL DETAILS
        # -----------------------------------------------------

        for student in students:

            breakdown = get_student_fee_breakdown(
                student,
                term,
            )
            
            student_expected = sum(
                (
                    item["amount"]
                    for item in breakdown
                    if (
                        item["category_type"] != "OPTIONAL"
                        or item["paid"] > Decimal("0.00")
                    )
                ),
                Decimal("0.00"),
            )

            student_paid = sum(
                (
                    item["paid"]
                    for item in breakdown
                ),
                Decimal("0.00"),
            )

            student_balance = sum(
                (
                    item["balance"]
                    for item in breakdown
                ),
                Decimal("0.00"),
            )

            expected_revenue += student_expected
            outstanding += student_balance

            # -------------------------------------------------
            # STUDENT STATUS
            # -------------------------------------------------

            if student_expected <= Decimal("0.00"):

                status = "No Charges"

            elif student_balance <= Decimal("0.00"):

                status = "Paid"
                students_fully_paid += 1

            elif student_paid > Decimal("0.00"):

                status = "Part Payment"
                students_owing += 1

            else:

                status = "Owing"
                students_owing += 1

            student_rows.append({
                "student": student,
                "admission_number": student.admission_number,
                "school_class": student.school_class,
                "expected": student_expected,
                "paid": student_paid,
                "balance": student_balance,
                "status": status,
            })

            # -------------------------------------------------
            # FEE CATEGORY TOTALS
            # -------------------------------------------------

            for item in breakdown:

                category = item["fee_category"]

                if category.id not in category_totals:

                    category_totals[category.id] = {
                        "category": category,
                        "category_type": (
                            item["category_type"]
                        ),
                        "expected": Decimal("0.00"),
                        "paid": Decimal("0.00"),
                        "balance": Decimal("0.00"),
                    }

                if (
                    item["category_type"] != "OPTIONAL"
                    or item["paid"] > Decimal("0.00")
                ):
                    category_totals[category.id]["expected"] += item["amount"]

                category_totals[category.id]["paid"] += (
                    item["paid"]
                )

                category_totals[category.id]["balance"] += (
                    item["balance"]
                )

        # -----------------------------------------------------
        # CATEGORY REPORT ROWS
        # -----------------------------------------------------

        category_rows = sorted(
            category_totals.values(),
            key=lambda row: row["category"].name.lower(),
        )

        # -----------------------------------------------------
        # UNALLOCATED PAYMENTS
        # -----------------------------------------------------

        allocated_total = (
            PaymentAllocation.objects
            .filter(
                payment__student__user__school=school,
                payment__term=term,
                fee_category__isnull=False,
            )
            .aggregate(
                total=Sum("amount")
            )["total"]
            or Decimal("0.00")
        )

        unallocated_payments = (
            collected - allocated_total
        )

        if unallocated_payments < Decimal("0.00"):
            unallocated_payments = Decimal("0.00")

    else:

        payment_count = 0
        payment_method_totals = {}
        category_rows = []
        unallocated_payments = Decimal("0.00")

    # ---------------------------------------------------------
    # COLLECTION RATE
    # ---------------------------------------------------------

    collection_rate = Decimal("0.00")

    if expected_revenue > Decimal("0.00"):

        collection_rate = (
            collected
            / expected_revenue
        ) * Decimal("100")

    # ---------------------------------------------------------
    # FILTER DATA
    # ---------------------------------------------------------

    sessions = AcademicSession.objects.filter(
        school=school,
    ).order_by(
        "-name"
    )

    terms = (
        Term.objects
        .filter(
            session__school=school,
        )
        .select_related(
            "session",
        )
        .order_by(
            "session__name",
            "name",
        )
    )

    if session:

        terms = terms.filter(
            session=session,
        )

    # ---------------------------------------------------------
    # RENDER
    # ---------------------------------------------------------

    return render(
        request,
        "billing/term_financial_report.html",
        {
            "sessions": sessions,
            "terms": terms,

            "selected_session": session_id,
            "selected_term": term_id,

            "session": session,
            "term": term,

            # Summary
            "total_students": students.count(),
            "expected_revenue": expected_revenue,
            "collected": collected,
            "outstanding": outstanding,
            "collection_rate": round(
                collection_rate,
                2,
            ),
            "students_owing": students_owing,
            "students_fully_paid": students_fully_paid,

            # Detailed report
            "category_rows": category_rows,
            "student_rows": student_rows,

            # Payment information
            "payment_count": payment_count,
            "payment_method_totals": payment_method_totals,
            "unallocated_payments": unallocated_payments,
        },
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def session_financial_report(request):
    school = request.user.school

    session_id = request.GET.get("session")
    current_term = get_current_term(request.user)

    if not session_id and current_term:
        session_id = str(current_term.session_id)

    session = None

    if session_id:
        session = get_object_or_404(
            AcademicSession,
            id=session_id,
            school=school,
        )

    students = (
        Student.objects
        .filter(
            user__school=school,
            is_active=True,
        )
        .select_related(
            "user",
            "school_class",
            "department",
        )
        .order_by(
            "school_class__name",
            "user__last_name",
            "user__first_name",
        )
    )

    expected_revenue = Decimal("0.00")
    collected = Decimal("0.00")
    outstanding = Decimal("0.00")
    students_owing = 0
    students_fully_paid = 0

    term_rows = []
    student_totals = {}
    category_totals = {}

    if session:
        terms = sorted(
            session.terms.all(),
            key=get_term_order,
        )

        session_payments = Payment.objects.filter(
            student__user__school=school,
            term__session=session,
        )

        collected = (
            session_payments.aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )
        payment_count = session_payments.count()

        payment_method_totals = {}

        for method_code, method_label in Payment.PAYMENT_METHODS:
            method_queryset = session_payments.filter(
                payment_method=method_code,
            )

            method_total = (
                method_queryset.aggregate(total=Sum("amount"))["total"]
                or Decimal("0.00")
            )

            payment_method_totals[method_code] = {
                "label": method_label,
                "count": method_queryset.count(),
                "amount": method_total,
            }

        for student in students:
            student_totals[student.id] = {
                "student": student,
                "admission_number": student.admission_number,
                "school_class": student.school_class,
                "expected": Decimal("0.00"),
                "paid": Decimal("0.00"),
                "balance": Decimal("0.00"),
            }

        for term in terms:
            payment_queryset = session_payments.filter(
                term=term,
            )

            term_collected = (
                payment_queryset.aggregate(total=Sum("amount"))["total"]
                or Decimal("0.00")
            )
            term_payment_count = payment_queryset.count()

            term_expected = Decimal("0.00")
            term_outstanding = Decimal("0.00")

            for student in students:
                

                breakdown = get_student_fee_breakdown(
                    student,
                    term,
                )
                
                student_expected = sum(
                    (
                        item["amount"]
                        for item in breakdown
                        if (
                            item["category_type"] != "OPTIONAL"
                            or item["paid"] > Decimal("0.00")
                        )
                    ),
                    Decimal("0.00"),
                )

                student_paid = sum(
                    (item["paid"] for item in breakdown),
                    Decimal("0.00"),
                )

                student_balance = sum(
                    (item["balance"] for item in breakdown),
                    Decimal("0.00"),
                )

                term_expected += student_expected
                term_outstanding += student_balance

                row = student_totals[student.id]
                row["expected"] += student_expected
                row["paid"] += student_paid
                row["balance"] += student_balance

                for item in breakdown:
                    category = item["fee_category"]

                    if category.id not in category_totals:
                        category_totals[category.id] = {
                            "category": category,
                            "category_type": item["category_type"],
                            "expected": Decimal("0.00"),
                            "paid": Decimal("0.00"),
                            "balance": Decimal("0.00"),
                        }

                    if (
                        item["category_type"] != "OPTIONAL"
                        or item["paid"] > Decimal("0.00")
                    ):
                        category_totals[category.id]["expected"] += item["amount"]
                    category_totals[category.id]["paid"] += item["paid"]
                    category_totals[category.id]["balance"] += item["balance"]

            expected_revenue += term_expected
            outstanding += term_outstanding

            term_collection_rate = Decimal("0.00")

            if term_expected > Decimal("0.00"):
                term_collection_rate = (
                    term_collected / term_expected
                ) * Decimal("100")

            term_rows.append({
                "term": term,
                "expected": term_expected,
                "collected": term_collected,
                "outstanding": term_outstanding,
                "collection_rate": round(term_collection_rate, 2),
                "payment_count": term_payment_count,
            })

        student_rows = []

        for row in student_totals.values():
            if row["expected"] <= Decimal("0.00"):
                row["status"] = "No Charges"

            elif row["balance"] <= Decimal("0.00"):
                row["status"] = "Paid"
                students_fully_paid += 1

            elif row["paid"] > Decimal("0.00"):
                row["status"] = "Part Payment"
                students_owing += 1

            else:
                row["status"] = "Owing"
                students_owing += 1

            student_rows.append(row)

        allocated_total = (
            PaymentAllocation.objects
            .filter(
                payment__student__user__school=school,
                payment__term__session=session,
                fee_category__isnull=False,
            )
            .aggregate(total=Sum("amount"))["total"]
            or Decimal("0.00")
        )

        unallocated_payments = collected - allocated_total

        if unallocated_payments < Decimal("0.00"):
            unallocated_payments = Decimal("0.00")

        category_rows = sorted(
            category_totals.values(),
            key=lambda row: row["category"].name.lower(),
        )

    else:
        payment_count = 0
        payment_method_totals = {}
        student_rows = []
        category_rows = []
        unallocated_payments = Decimal("0.00")

    collection_rate = Decimal("0.00")

    if expected_revenue > Decimal("0.00"):
        collection_rate = (
            collected / expected_revenue
        ) * Decimal("100")

    sessions = sort_sessions_chronologically(
        AcademicSession.objects.filter(school=school)
    )

    return render(
        request,
        "billing/session_financial_report.html",
        {
            "sessions": sessions,
            "selected_session": session_id,
            "session": session,
            "total_students": students.count(),
            "expected_revenue": expected_revenue,
            "collected": collected,
            "outstanding": outstanding,
            "collection_rate": round(collection_rate, 2),
            "students_owing": students_owing,
            "students_fully_paid": students_fully_paid,
            "term_rows": term_rows,
            "category_rows": category_rows,
            "student_rows": student_rows,
            "payment_count": payment_count,
            "payment_method_totals": payment_method_totals,
            "unallocated_payments": unallocated_payments,
        },
    )

@login_required
@school_permission_required("billing.view")
@feature_required("BILLING")
def fee_category_list(request):

    categories = FeeCategory.objects.annotate(
        assignment_count=Count(
            "assignments"
        )
    ).order_by(
        "name"
    )

    if not request.user.is_superuser:

        categories = categories.filter(
            school_id=request.user.school_id
        )

    return render(
        request,
        "billing/fee_category_list.html",
        {
            "categories": categories,
        },
    )


@login_required
@school_permission_required("billing.manage")
@feature_required("BILLING")
def add_fee_category(request):

    if request.method == "POST":

        form = FeeCategoryForm(
            request.POST,
            user=request.user,
        )

        if form.is_valid():

            form.save()

            messages.success(
                request,
                "Fee category created successfully."
            )

            return redirect(
                "fee_category_list"
            )

    else:

        form = FeeCategoryForm(
            user=request.user,
        )

    return render(
        request,
        "billing/add_fee_category.html",
        {
            "form": form,
            "page_title": "Add Fee Category",
        },
    )


@login_required
@school_permission_required("billing.manage")
@feature_required("BILLING")
def edit_fee_category(request, category_id):

    category_queryset = FeeCategory.objects.all()

    if not request.user.is_superuser:

        category_queryset = category_queryset.filter(
            school_id=request.user.school_id
        )

    category = get_object_or_404(
        category_queryset,
        id=category_id,
    )

    if request.method == "POST":

        form = FeeCategoryForm(
            request.POST,
            instance=category,
            user=request.user,
        )

        if form.is_valid():

            form.save()

            messages.success(
                request,
                "Fee category updated successfully."
            )

            return redirect(
                "fee_category_list"
            )

    else:

        form = FeeCategoryForm(
            instance=category,
            user=request.user,
        )

    return render(
        request,
        "billing/edit_fee_category.html",
        {
            "form": form,
            "category": category,
            "page_title": "Edit Fee Category",
        },
    )


@login_required
@school_permission_required("billing.manage")
@feature_required("BILLING")
def toggle_fee_category(request, category_id):

    category_queryset = FeeCategory.objects.all()

    if not request.user.is_superuser:

        category_queryset = category_queryset.filter(
            school=request.user.school
        )

    category = get_object_or_404(
        category_queryset,
        id=category_id,
    )

    category.is_active = not category.is_active

    category.save(
        update_fields=["is_active"]
    )

    if category.is_active:

        messages.success(
            request,
            f"{category.name} has been activated."
        )

    else:

        messages.success(
            request,
            f"{category.name} has been deactivated."
        )

    return redirect(
        "fee_category_list"
    )

@login_required
@school_permission_required("billing.manage")
@billing_required
def add_fee_assignment(request):

    if request.method == "POST":

        form = FeeAssignmentForm(
            request.POST,
            user=request.user,
        )

        if form.is_valid():

            assignment = form.save(
                commit=False
            )

            # -------------------------------------------------
            # SECURITY CHECKS
            # -------------------------------------------------

            if not request.user.is_superuser:

                if (
                    assignment.fee_category.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a fee category "
                        "from another school."
                    )

                if (
                    assignment.term.session.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a term "
                        "from another school."
                    )

                if (
                    assignment.school_class
                    and assignment.school_class.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot assign a fee "
                        "to another school."
                    )

                if (
                    assignment.department
                    and assignment.department.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a department "
                        "from another school."
                    )

                if (
                    assignment.student
                    and assignment.student.user.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot assign a fee "
                        "to a student from another school."
                    )

            assignment.save()

            messages.success(
                request,
                "Fee assignment created successfully."
            )

            return redirect(
                "fee_assignment_list"
            )

    else:

        form = FeeAssignmentForm(
            user=request.user,
        )

    return render(
        request,
        "billing/add_fee_assignment.html",
        {
            "form": form,
            "page_title": "Add Fee Assignment",
        },
    )

@login_required
@school_permission_required("billing.manage")
@billing_required
def add_bulk_fee_assignment(request):
    if request.method == "POST":
        form = BulkOptionalFeeAssignmentForm(
            request.POST,
            user=request.user,
        )

        if form.is_valid():
            fee_category = form.cleaned_data["fee_category"]
            term = form.cleaned_data["term"]
            selected_classes = list(
                form.cleaned_data["school_classes"]
            )
            amount = form.cleaned_data["amount"]
            is_active = form.cleaned_data["is_active"]

            # Additional tenant security checks.
            if not request.user.is_superuser:
                school_id = request.user.school_id

                if fee_category.school_id != school_id:
                    raise PermissionDenied(
                        "You cannot use a fee category from another school."
                    )

                if term.session.school_id != school_id:
                    raise PermissionDenied(
                        "You cannot use a term from another school."
                    )

                if any(
                    school_class.school_id != school_id
                    for school_class in selected_classes
                ):
                    raise PermissionDenied(
                        "You cannot assign fees to classes from another school."
                    )

            duplicate_classes = []

            with transaction.atomic():
                # Lock the selected class records to reduce the possibility
                # of simultaneous bulk requests creating duplicate entries.
                list(
                    SchoolClass.objects.select_for_update()
                    .filter(
                        pk__in=[
                            school_class.pk
                            for school_class in selected_classes
                        ]
                    )
                )

                existing_assignments = FeeAssignment.objects.filter(
                    fee_category=fee_category,
                    term=term,
                    school_class__in=selected_classes,
                    department__isnull=True,
                    student__isnull=True,
                ).select_related("school_class")

                duplicate_classes = list(
                    existing_assignments.values_list(
                        "school_class__name",
                        flat=True,
                    ).distinct()
                )

                if duplicate_classes:
                    form.add_error(
                        None,
                        "An assignment already exists for these classes: "
                        + ", ".join(duplicate_classes)
                        + ". No assignments were created.",
                    )
                else:
                    FeeAssignment.objects.bulk_create([
                        FeeAssignment(
                            fee_category=fee_category,
                            term=term,
                            school_class=school_class,
                            amount=amount,
                            is_active=is_active,
                        )
                        for school_class in selected_classes
                    ])

            if not duplicate_classes:
                messages.success(
                    request,
                    f"Optional fee assigned successfully to "
                    f"{len(selected_classes)} classes.",
                )

                return redirect("fee_assignment_list")

    else:
        form = BulkOptionalFeeAssignmentForm(
            user=request.user,
        )

    return render(
        request,
        "billing/add_bulk_fee_assignment.html",
        {
            "form": form,
        },
    )

@login_required
@school_permission_required("billing.manage")
@billing_required
def fee_assignment_student_search(request):
    """
    Search active students for Fee Assignment.

    Results are restricted to the logged-in user's school.
    A class can optionally be supplied to narrow the search.
    """

    query = request.GET.get("q", "").strip()
    class_id = request.GET.get("class_id", "").strip()

    # ---------------------------------------------------------
    # SCHOOL-SCOPED STUDENTS
    # ---------------------------------------------------------

    if request.user.is_superuser:

        students = Student.objects.filter(
            is_active=True
        ).select_related(
            "user",
            "school_class",
        )

    else:

        students = Student.objects.filter(
            user__school=request.user.school,
            is_active=True,
        ).select_related(
            "user",
            "school_class",
        )

    # ---------------------------------------------------------
    # FILTER BY CLASS
    # ---------------------------------------------------------

    if class_id:

        students = students.filter(
            school_class_id=class_id
        )

    # ---------------------------------------------------------
    # SEARCH BY NAME OR ADMISSION NUMBER
    # ---------------------------------------------------------

    if query:

        students = students.filter(
            Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(user__username__icontains=query)
            | Q(admission_number__icontains=query)
        )

    # ---------------------------------------------------------
    # LIMIT RESULTS
    #
    # Never send hundreds of students to the browser.
    # ---------------------------------------------------------

    students = students[:20]

    results = []

    for student in students:

        full_name = (
            student.user.get_full_name()
            or student.user.username
        )

        results.append({
            "id": student.id,
            "name": full_name,
            "admission_number": student.admission_number,
            "class_name": (
                str(student.school_class)
                if student.school_class
                else ""
            ),
        })

    return JsonResponse({
        "students": results,
    })

@login_required
@school_permission_required("billing.manage")
@billing_required
def manage_optional_fee_students(request, assignment_id):
    """
    Manage students enrolled in an optional fee assignment.

    Allows staff to:
    - View students applicable to the assignment
    - Opt students in
    - Remove students from the optional fee
    - Search students by name or admission number
    """

    # ---------------------------------------------------------
    # GET ASSIGNMENT
    # ---------------------------------------------------------

    assignment_queryset = FeeAssignment.objects.select_related(
        "fee_category",
        "term",
        "school_class",
        "department",
    )

    if not request.user.is_superuser:
        assignment_queryset = assignment_queryset.filter(
            fee_category__school=request.user.school
        )

    assignment = get_object_or_404(
        assignment_queryset,
        id=assignment_id,
    )

    # ---------------------------------------------------------
    # OPTIONAL FEE ONLY
    # ---------------------------------------------------------

    if assignment.fee_category.category_type != "OPTIONAL":
        messages.error(
            request,
            "Student enrollment management is only available "
            "for optional fees."
        )

        return redirect("fee_assignment_list")

    # ---------------------------------------------------------
    # DETERMINE APPLICABLE STUDENTS
    # ---------------------------------------------------------

    students_queryset = Student.objects.filter(
        is_active=True,
    )

    if assignment.student_id:

        # Individual student assignment
        students_queryset = students_queryset.filter(
            id=assignment.student_id
        )

    elif assignment.department_id:

        # Class + department assignment
        students_queryset = students_queryset.filter(
            school_class_id=assignment.school_class_id,
            department_id=assignment.department_id,
        )

    elif assignment.school_class_id:

        # Class-wide assignment
        students_queryset = students_queryset.filter(
            school_class_id=assignment.school_class_id,
        )

    else:

        students_queryset = Student.objects.none()

    # ---------------------------------------------------------
    # SCHOOL SECURITY
    # ---------------------------------------------------------

    if not request.user.is_superuser:

        students_queryset = students_queryset.filter(
            user__school=request.user.school
        )

    students_queryset = students_queryset.select_related(
        "user",
        "school_class",
        "department",
    )

    # ---------------------------------------------------------
    # SEARCH
    # ---------------------------------------------------------

    search = request.GET.get(
        "search",
        ""
    ).strip()

    if search:

        from django.db.models import Q

        students_queryset = students_queryset.filter(
            Q(user__first_name__icontains=search)
            | Q(user__last_name__icontains=search)
            | Q(user__other_name__icontains=search)
            | Q(admission_number__icontains=search)
        )

    # ---------------------------------------------------------
    # GET EXISTING ENROLLMENTS
    # ---------------------------------------------------------

    enrollments = OptionalFeeEnrollment.objects.filter(
        fee_assignment=assignment,
        student__in=students_queryset,
    )

    enrollment_map = {
        enrollment.student_id: enrollment
        for enrollment in enrollments
    }

    # ---------------------------------------------------------
    # BUILD STUDENT LIST
    # ---------------------------------------------------------

    student_records = []

    for student in students_queryset:

        enrollment = enrollment_map.get(
            student.id
        )

        student_records.append(
            {
                "student": student,
                "enrollment": enrollment,
                "opted_in": (
                    enrollment.opted_in
                    if enrollment
                    else True
                ),
            }
        )

    # ---------------------------------------------------------
    # HANDLE ACTION
    # ---------------------------------------------------------

    if request.method == "POST":

        student_id = request.POST.get(
            "student_id"
        )

        action = request.POST.get(
            "action"
        )

        student = get_object_or_404(
            students_queryset,
            id=student_id,
        )

        enrollment, created = (
            OptionalFeeEnrollment.objects.get_or_create(
                fee_assignment=assignment,
                student=student,
                defaults={
                    "opted_in": True,
                },
            )
        )

        if action == "opt_in":

            enrollment.opted_in = True

            enrollment.save(
                update_fields=[
                    "opted_in",
                    "updated_at",
                ]
            )

            messages.success(
                request,
                f"{student} has been added to "
                f"{assignment.fee_category.name}."
            )

        elif action == "opt_out":

            enrollment.opted_in = False

            enrollment.save(
                update_fields=[
                    "opted_in",
                    "updated_at",
                ]
            )

            messages.success(
                request,
                f"{student} has been removed from "
                f"{assignment.fee_category.name}."
            )

        return redirect(
            "manage_optional_fee_students",
            assignment_id=assignment.id,
        )

    return render(
        request,
        "billing/manage_optional_fee_students.html",
        {
            "assignment": assignment,
            "student_records": student_records,
            "search": search,
            "total_students": students_queryset.count(),
        },
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def fee_assignment_list(request):
    """
    Display fee assignments with filtering and search.

    Filters:
    - Academic session
    - Term
    - Fee category
    - Compulsory / Optional
    - Active / Inactive
    - Search by student, admission number, class, or fee category
    """

    # ---------------------------------------------------------
    # BASE QUERYSET
    # ---------------------------------------------------------

    assignments = FeeAssignment.objects.select_related(
        "fee_category",
        "term",
        "term__session",
        "school_class",
        "department",
        "student",
        "student__user",
    )

    # ---------------------------------------------------------
    # SCHOOL SECURITY
    # ---------------------------------------------------------

    if not request.user.is_superuser:
        assignments = assignments.filter(
            fee_category__school=request.user.school
        )

    # ---------------------------------------------------------
    # FILTER VALUES
    # ---------------------------------------------------------

    session_id = request.GET.get("session")
    term_id = request.GET.get("term")
    category_id = request.GET.get("category")
    category_type = request.GET.get("type")
    status = request.GET.get("status")
    search = request.GET.get("search", "").strip()

    # ---------------------------------------------------------
    # SESSION FILTER
    # ---------------------------------------------------------

    if session_id:
        assignments = assignments.filter(
            term__session_id=session_id
        )

    # ---------------------------------------------------------
    # TERM FILTER
    # ---------------------------------------------------------

    if term_id:
        assignments = assignments.filter(
            term_id=term_id
        )

    # ---------------------------------------------------------
    # FEE CATEGORY FILTER
    # ---------------------------------------------------------

    if category_id:
        assignments = assignments.filter(
            fee_category_id=category_id
        )

    # ---------------------------------------------------------
    # CATEGORY TYPE FILTER
    # ---------------------------------------------------------

    if category_type in ["COMPULSORY", "OPTIONAL"]:
        assignments = assignments.filter(
            fee_category__category_type=category_type
        )

    # ---------------------------------------------------------
    # STATUS FILTER
    # ---------------------------------------------------------

    if status == "active":
        assignments = assignments.filter(
            is_active=True
        )

    elif status == "inactive":
        assignments = assignments.filter(
            is_active=False
        )

    # ---------------------------------------------------------
    # SEARCH
    # ---------------------------------------------------------

    if search:

        assignments = assignments.filter(
            Q(fee_category__name__icontains=search)
            | Q(student__user__first_name__icontains=search)
            | Q(student__user__last_name__icontains=search)
            | Q(student__user__other_name__icontains=search)
            | Q(student__admission_number__icontains=search)
            | Q(school_class__name__icontains=search)
        )

    # ---------------------------------------------------------
    # ORDERING
    # ---------------------------------------------------------

    sort = request.GET.get("sort")

    if sort == "class":
        assignments = assignments.order_by(
            "term__session__name",
            "term",
            "school_class__name",
            "department__name",
            "student__user__last_name",
            "student__user__first_name",
            "fee_category__name",
        )
    else:
        assignments = assignments.order_by(
            "term__session__name",
            "term",
            "fee_category__name",
        )

    # ---------------------------------------------------------
    # OPTIONAL FEE ENROLLMENT COUNTS
    # ---------------------------------------------------------

    assignments = list(assignments)

    for assignment in assignments:

        if assignment.fee_category.category_type != "OPTIONAL":
            assignment.enrollment_count = 0
            continue

        if assignment.student_id:

            applicable_students = Student.objects.filter(
                id=assignment.student_id,
                is_active=True,
            )

        elif assignment.department_id:

            applicable_students = Student.objects.filter(
                school_class_id=assignment.school_class_id,
                department_id=assignment.department_id,
                is_active=True,
            )

        elif assignment.school_class_id:

            applicable_students = Student.objects.filter(
                school_class_id=assignment.school_class_id,
                is_active=True,
            )

        else:

            applicable_students = Student.objects.none()

        opted_out_count = OptionalFeeEnrollment.objects.filter(
            fee_assignment=assignment,
            student__in=applicable_students,
            opted_in=False,
        ).count()

        assignment.enrollment_count = (
            applicable_students.count()
            - opted_out_count
        )

    # ---------------------------------------------------------
    # FILTER DROPDOWNS
    # ---------------------------------------------------------

    sessions = AcademicSession.objects.all().order_by(
        "-name"
    )

    terms = Term.objects.select_related(
        "session"
    ).all()

    categories = FeeCategory.objects.filter(
        is_active=True
    ).order_by(
        "name"
    )

    # ---------------------------------------------------------
    # SCHOOL SECURITY FOR FILTER DROPDOWNS
    # ---------------------------------------------------------

    if not request.user.is_superuser:

        sessions = sessions.filter(
            school=request.user.school
        )

        terms = terms.filter(
            session__school=request.user.school
        )

        categories = categories.filter(
            school=request.user.school
        )

    # ---------------------------------------------------------
    # CONTEXT
    # ---------------------------------------------------------

    context = {
        "assignments": assignments,
        "sessions": sessions,
        "terms": terms,
        "categories": categories,

        "selected_session": session_id,
        "selected_term": term_id,
        "selected_category": category_id,
        "selected_type": category_type,
        "selected_status": status,
        "selected_sort": sort,
        "search": search,
    }

    return render(
        request,
        "billing/fee_assignment_list.html",
        context,
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def fee_assignment_terms(request):

    session_id = request.GET.get("session")

    if not session_id:
        return JsonResponse(
            {"terms": []}
        )

    terms_queryset = Term.objects.filter(
        session_id=session_id
    )

    if not request.user.is_superuser:

        terms_queryset = terms_queryset.filter(
            session__school=request.user.school
        )

    terms = [
        {
            "id": term.id,
            "name": term.get_name_display(),
        }
        for term in terms_queryset
    ]

    return JsonResponse(
        {"terms": terms}
    )

@login_required
@school_permission_required("billing.manage")
@billing_required
def edit_fee_assignment(request, assignment_id):

    assignment_queryset = FeeAssignment.objects.select_related(
        "fee_category",
        "term",
        "school_class",
        "department",
        "student",
    )

    if not request.user.is_superuser:
        assignment_queryset = assignment_queryset.filter(
            fee_category__school=request.user.school
        )

    assignment = get_object_or_404(
        assignment_queryset,
        id=assignment_id,
    )

    if request.method == "POST":

        form = FeeAssignmentForm(
            request.POST,
            instance=assignment,
            user=request.user,
        )

        if form.is_valid():

            updated_assignment = form.save(
                commit=False
            )

            # -------------------------------------------------
            # SECURITY CHECKS
            # -------------------------------------------------

            if not request.user.is_superuser:

                if (
                    updated_assignment.fee_category.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a fee category "
                        "from another school."
                    )

                if (
                    updated_assignment.term.session.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a term "
                        "from another school."
                    )

                if (
                    updated_assignment.school_class
                    and updated_assignment.school_class.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot assign a fee "
                        "to another school."
                    )

                if (
                    updated_assignment.department
                    and updated_assignment.department.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot use a department "
                        "from another school."
                    )

                if (
                    updated_assignment.student
                    and updated_assignment.student.user.school_id
                    != request.user.school_id
                ):
                    raise PermissionDenied(
                        "You cannot assign a fee "
                        "to a student from another school."
                    )

            updated_assignment.save()

            messages.success(
                request,
                "Fee assignment updated successfully."
            )

            return redirect(
                "fee_assignment_list"
            )

    else:

        form = FeeAssignmentForm(
            instance=assignment,
            user=request.user,
        )

    return render(
        request,
        "billing/edit_fee_assignment.html",
        {
            "form": form,
            "assignment": assignment,
            "page_title": "Edit Fee Assignment",
        },
    )



@login_required
@school_permission_required("billing.record_payment")
@feature_required("BILLING")
def record_payment(request, student_id, term_id):

    student_queryset = Student.objects.all()
    term_queryset = Term.objects.all()

    if not request.user.is_superuser:

        student_queryset = student_queryset.filter(
            user__school=request.user.school
        )

        term_queryset = term_queryset.filter(
            session__school=request.user.school
        )

    student = get_object_or_404(
        student_queryset,
        id=student_id
    )

    term = get_object_or_404(
        term_queryset,
        id=term_id
    )

    if student.user.school_id != term.session.school_id:

        raise PermissionDenied(
            "The student and term must belong to the same school."
        )

    # ---------------------------------------------------------
    # CURRENT FEE BREAKDOWN
    # ---------------------------------------------------------

    fee_breakdown = get_student_fee_breakdown(
        student,
        term
    )

    fee_category_ids = [
        item["fee_category"].id
        for item in fee_breakdown
        if item["balance"] > 0
    ]

    fee_categories = FeeCategory.objects.filter(
        id__in=fee_category_ids,
        school=student.user.school,
    ).order_by("name")

    # ---------------------------------------------------------
    # POST
    # ---------------------------------------------------------

    if request.method == "POST":

        form = PaymentForm(
            request.POST
        )

        allocation_formset = PaymentAllocationFormSet(
            request.POST,
            form_kwargs={
                "fee_categories": fee_categories,
                "fee_breakdown": fee_breakdown,
            }
        )

        if form.is_valid() and allocation_formset.is_valid():

            payment_amount = form.cleaned_data["amount"]

            allocation_total = 0

            allocation_data = []

            for allocation_form in allocation_formset:

                if not allocation_form.cleaned_data:
                    continue

                if allocation_form.cleaned_data.get("DELETE"):
                    continue

                category = allocation_form.cleaned_data.get(
                    "fee_category"
                )

                amount = allocation_form.cleaned_data.get(
                    "amount"
                )

                if not category or not amount:
                    continue

                allocation_total += amount

                allocation_data.append({
                    "fee_category": category,
                    "amount": amount,
                    "note": allocation_form.cleaned_data.get(
                        "note",
                        ""
                    ),
                })

            if allocation_total != payment_amount:

                allocation_formset._non_form_errors.append(
                    forms.ValidationError(
                        "The allocation total must equal "
                        "the payment amount."
                    )
                )

            else:

                valid_allocations = True
                allocated_by_category = {}

                for allocation in allocation_data:
                    category_id = allocation["fee_category"].id
                    allocated_by_category[category_id] = (
                        allocated_by_category.get(category_id, 0)
                        + allocation["amount"]
                    )

                for category_id, amount in allocated_by_category.items():

                    category = next(
                        allocation["fee_category"]
                        for allocation in allocation_data
                        if allocation["fee_category"].id == category_id
                    )

                    category_balance = 0

                    for item in fee_breakdown:

                        if (
                            item["fee_category"].id
                            == category.id
                        ):

                            category_balance = item["balance"]
                            break

                    if amount > category_balance:

                        valid_allocations = False

                        allocation_formset._non_form_errors.append(
                            forms.ValidationError(
                                f"{category.name} has only "
                                f"₦{category_balance:,.2f} "
                                f"outstanding."
                            )
                        )

                if valid_allocations:

                    with transaction.atomic():

                        payment = form.save(
                            commit=False
                        )

                        payment.student = student
                        payment.term = term
                        payment.recorded_by = request.user

                        payment.save()

                        for allocation in allocation_data:

                            PaymentAllocation.objects.create(
                                payment=payment,
                                fee_category=allocation["fee_category"],
                                amount=allocation["amount"],
                                note=allocation["note"],
                            )

                            # Opt the student into an optional fee when a
                            # positive payment allocation is recorded.
                            if (
                                allocation["fee_category"].category_type == "OPTIONAL"
                                and allocation["amount"] > Decimal("0.00")
                            ):
                                fee_item = next(
                                    (
                                        item
                                        for item in fee_breakdown
                                        if item["fee_category"].id
                                        == allocation["fee_category"].id
                                    ),
                                    None,
                                )

                                if fee_item:
                                    OptionalFeeEnrollment.objects.update_or_create(
                                        fee_assignment=fee_item["assignment"],
                                        student=student,
                                        defaults={"opted_in": True},
                                    )

                    return render(
                        request,
                        "billing/payment_success.html",
                        {
                            "payment": payment,
                        }
                    )

    else:

        form = PaymentForm()

        allocation_formset = PaymentAllocationFormSet(
            initial=[
                {"fee_category": item["fee_category"].id}
                for item in fee_breakdown
                if item["balance"] > 0
            ],
            form_kwargs={
                "fee_categories": fee_categories,
                "fee_breakdown": fee_breakdown,
            }
        )

    # ---------------------------------------------------------
    # CURRENT TOTALS
    # ---------------------------------------------------------

    fee_amount = sum(
        item["amount"]
        for item in fee_breakdown
    )

    total_paid = sum(
        item["paid"]
        for item in fee_breakdown
    )

    balance = sum(
        item["balance"]
        for item in fee_breakdown
    )
    
    fee_balances = {
        str(item["fee_category"].id): str(item["balance"])
        for item in fee_breakdown
    }

    return render(
        request,
        "billing/record_payment.html",
        {
            "form": form,
            "allocation_formset": allocation_formset,
            "student": student,
            "term": term,
            "fee_amount": fee_amount,
            "total_paid": total_paid,
            "balance": balance,
            "fee_breakdown": fee_breakdown,
            "fee_balances": fee_balances,
        }
    )


@login_required
@school_permission_required("billing.view")
@billing_required
def students_owing(request):

    class_id = request.GET.get("class")
    session_id = request.GET.get("session")
    term_id = request.GET.get("term")

    school = request.user.school

    current_term = get_current_term(request.user)

    # ---------------------------------------------------------
    # DEFAULT SESSION / TERM
    # ---------------------------------------------------------
    # On the first visit, use the current session and term.
    # Once the user selects a session, do NOT automatically
    # force the current term if it belongs to another session.
    # ---------------------------------------------------------

    if not session_id and current_term:
        session_id = str(current_term.session_id)

    if not term_id and current_term:
        if not session_id or str(current_term.session_id) == str(session_id):
            term_id = str(current_term.id)

    # ---------------------------------------------------------
    # STUDENTS
    # ---------------------------------------------------------

    students = Student.objects.filter(
        user__school=school,
        is_active=True,
    )

    if class_id:
        students = students.filter(
            school_class_id=class_id,
            school_class__school=school,
        )

    rows = []
    term = None
    session = None

    # ---------------------------------------------------------
    # SELECT SESSION
    # ---------------------------------------------------------

    if session_id:

        session = get_object_or_404(
            AcademicSession,
            id=session_id,
            school=school,
        )

    # ---------------------------------------------------------
    # SELECT TERM
    # ---------------------------------------------------------

    if term_id:

        # If a session has been selected, the term MUST belong
        # to that exact session.
        if session:

            term = get_object_or_404(
                Term,
                id=term_id,
                session=session,
                session__school=school,
            )

        else:

            term = get_object_or_404(
                Term,
                id=term_id,
                session__school=school,
            )

            # Keep session synchronized with the selected term.
            session = term.session
            session_id = str(term.session_id)

    # ---------------------------------------------------------
    # ACCOUNT TERMS
    # ---------------------------------------------------------
    # Keep this unchanged so account arrears continue to show
    # outstanding balances across all sessions.
    # ---------------------------------------------------------

    account_terms = Term.objects.filter(
        session__school=school,
    ).select_related(
        "session"
    )

    # ---------------------------------------------------------
    # STUDENT OWING CALCULATION
    # ---------------------------------------------------------

    if term:

        for student in students:

            # Keep this page in sync with the allocation-based
            # student bill.
            fee_breakdown = get_student_fee_breakdown(
                student,
                term,
            )

            fee_amount = sum(
                item["amount"]
                for item in fee_breakdown
            )

            total_paid = sum(
                item["paid"]
                for item in fee_breakdown
            )

            balance = sum(
                item["balance"]
                for item in fee_breakdown
            )

            outstanding_terms = []

            term_arrears = Decimal("0.00")

            for account_term in sort_terms_chronologically(
                account_terms,
            ):

                account_breakdown = get_student_fee_breakdown(
                    student,
                    account_term,
                )

                account_balance = sum(
                    (
                        item["balance"]
                        for item in account_breakdown
                    ),
                    Decimal("0.00"),
                )

                if account_balance > 0:

                    term_arrears += account_balance

                    outstanding_terms.append({
                        "term": account_term,
                        "balance": account_balance,
                    })

            account_summary = get_student_account_summary(
                student
            )

            opening_arrears = account_summary[
                "opening_arrears"
            ]

            account_arrears = account_summary[
                "account_arrears"
            ]

            if account_arrears > 0:

                rows.append({
                    "student": student,
                    "fee_amount": fee_amount,
                    "total_paid": total_paid,
                    "balance": balance,
                    "account_arrears": account_arrears,
                    "outstanding_terms": outstanding_terms,
                    "opening_arrears": opening_arrears,
                })

    # ---------------------------------------------------------
    # FILTER DATA
    # ---------------------------------------------------------

    sessions = AcademicSession.objects.filter(
        school=school
    ).order_by(
        "-name"
    )

    terms = Term.objects.filter(
        session__school=school
    ).select_related(
        "session"
    ).order_by(
        "session__name",
        "name",
    )

    # Only show terms belonging to the selected session.
    if session:

        terms = terms.filter(
            session=session
        )

    # ---------------------------------------------------------
    # RENDER
    # ---------------------------------------------------------

    return render(
        request,
        "billing/students_owing.html",
        {
            "rows": rows,

            "classes": SchoolClass.objects.filter(
                school=school
            ),

            "sessions": sessions,

            "terms": terms,

            "selected_class": class_id,

            "selected_session": session_id,

            "selected_term": term_id,

            "session": session,

            "term": term,
        },
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def students_owing_print(request):

    class_id = request.GET.get("class")
    session_id = request.GET.get("session")
    term_id = request.GET.get("term")

    school = request.user.school

    # ---------------------------------------------------------
    # VALIDATE SESSION
    # ---------------------------------------------------------

    session = get_object_or_404(
        AcademicSession,
        id=session_id,
        school=school,
    )

    # ---------------------------------------------------------
    # VALIDATE TERM
    # ---------------------------------------------------------

    term = get_object_or_404(
        Term,
        id=term_id,
        session=session,
        session__school=school,
    )

    # ---------------------------------------------------------
    # STUDENTS
    # ---------------------------------------------------------

    students = Student.objects.filter(
        user__school=school,
        is_active=True,
    ).select_related(
        "user",
        "school_class",
    )

    # ---------------------------------------------------------
    # FILTER BY CLASS
    # ---------------------------------------------------------

    selected_class = None

    if class_id:

        selected_class = get_object_or_404(
            SchoolClass,
            id=class_id,
            school=school,
        )

        students = students.filter(
            school_class=selected_class,
        )

    # ---------------------------------------------------------
    # ACCOUNT TERMS
    # ---------------------------------------------------------

    account_terms = Term.objects.filter(
        session__school=school,
    ).select_related(
        "session",
    )

    # ---------------------------------------------------------
    # BUILD PRINT ROWS
    # ---------------------------------------------------------

    rows = []

    for student in students:

        fee_breakdown = get_student_fee_breakdown(
            student,
            term,
        )

        fee_amount = sum(
            item["amount"]
            for item in fee_breakdown
        )

        total_paid = sum(
            item["paid"]
            for item in fee_breakdown
        )

        balance = sum(
            item["balance"]
            for item in fee_breakdown
        )

        # -----------------------------------------------------
        # ACCOUNT ARREARS
        # -----------------------------------------------------

        outstanding_terms = []

        for account_term in sort_terms_chronologically(
            account_terms,
        ):

            account_breakdown = get_student_fee_breakdown(
                student,
                account_term,
            )

            account_balance = sum(
                (
                    item["balance"]
                    for item in account_breakdown
                ),
                Decimal("0.00"),
            )

            if account_balance > 0:

                outstanding_terms.append({
                    "term": account_term,
                    "balance": account_balance,
                })

        account_summary = get_student_account_summary(
            student
        )

        opening_arrears = account_summary[
            "opening_arrears"
        ]

        account_arrears = account_summary[
            "account_arrears"
        ]

        # -----------------------------------------------------
        # ONLY INCLUDE STUDENTS WHO OWE
        # -----------------------------------------------------

        if account_arrears > 0:

            rows.append({
                "student": student,
                "fee_amount": fee_amount,
                "total_paid": total_paid,
                "balance": balance,
                "account_arrears": account_arrears,
                "outstanding_terms": outstanding_terms,
                "opening_arrears": opening_arrears,
            })

    # ---------------------------------------------------------
    # RENDER PRINT PAGE
    # ---------------------------------------------------------

    return render(
        request,
        "billing/students_owing_print.html",
        {
            "rows": rows,
            "school": school,
            "session": session,
            "term": term,
            "selected_class": selected_class,
        },
    )

@login_required
@school_permission_required("billing.manage")
@billing_required
def add_opening_balance(request):

    if request.method == 'POST':

        form = OpeningBalanceForm(
            request.POST,
            user=request.user
        )

        if form.is_valid():

            balance = form.save(commit=False)

            if (
                not request.user.is_superuser
                and balance.student.user.school_id != request.user.school_id
            ):
                raise PermissionDenied(
                    "You cannot create an opening balance for a student "
                    "from another school."
                )

            balance.save()

            return redirect(
                'students_owing'
            )

    else:

        form = OpeningBalanceForm(
            user=request.user
        )

    return render(
        request,
        'billing/add_opening_balance.html',
        {
            'form': form,
            'students_owing_url': '/billing/owing/',
        }
    )

@login_required
@school_permission_required("billing.record_payment")
@billing_required
def pay_opening_balance(request, balance_id):

    # ---------------------------------------------------------
    # GET OPENING BALANCE
    # ---------------------------------------------------------

    opening_balance_queryset = OpeningBalance.objects.select_related(
        "student",
        "student__user",
    )

    # ---------------------------------------------------------
    # SCHOOL SECURITY
    # ---------------------------------------------------------

    if not request.user.is_superuser:

        opening_balance_queryset = opening_balance_queryset.filter(
            student__user__school=request.user.school
        )

    opening_balance = get_object_or_404(
        opening_balance_queryset,
        id=balance_id,
    )

    # ---------------------------------------------------------
    # CALCULATE PAYMENT HISTORY
    # ---------------------------------------------------------

    total_paid = (
        opening_balance.payments.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    remaining_balance = (
        opening_balance.amount - total_paid
    )

    # ---------------------------------------------------------
    # PREVENT PAYMENT WHEN FULLY PAID
    # ---------------------------------------------------------

    if remaining_balance <= Decimal("0.00"):

        messages.info(
            request,
            "This opening balance has already been fully paid."
        )

        return redirect(
            "billing:opening_balance_list"
        )

    # ---------------------------------------------------------
    # POST
    # ---------------------------------------------------------

    if request.method == "POST":

        form = OpeningBalancePaymentForm(
            request.POST,
            opening_balance=opening_balance,
        )

        if form.is_valid():

            with transaction.atomic():

                payment = form.save(
                    commit=False
                )

                payment.opening_balance = (
                    opening_balance
                )

                payment.recorded_by = (
                    request.user
                )

                payment.save()

            messages.success(
                request,
                (
                    f"Opening balance payment of "
                    f"₦{payment.amount:,.2f} recorded successfully."
                )
            )

            return render(
                request,
                "billing/opening_balance_payment_success.html",
                {
                    "payment": payment,
                    "opening_balance": opening_balance,
                },
            )

    else:

        form = OpeningBalancePaymentForm(
            opening_balance=opening_balance,
        )

    # ---------------------------------------------------------
    # REFRESH PAYMENT TOTALS
    # ---------------------------------------------------------

    total_paid = (
        opening_balance.payments.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    remaining_balance = (
        opening_balance.amount - total_paid
    )

    # ---------------------------------------------------------
    # RENDER
    # ---------------------------------------------------------

    return render(
        request,
        "billing/pay_opening_balance.html",
        {
            "form": form,
            "opening_balance": opening_balance,
            "student": opening_balance.student,
            "total_paid": total_paid,
            "remaining_balance": remaining_balance,
        },
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def opening_balance_list(request):

    balances = OpeningBalance.objects.select_related(
        "student",
        "student__user"
    ).filter(
        student__user__school=request.user.school
    ).annotate(
        total_paid=Sum("payments__amount")
    )

    search = request.GET.get("search", "")

    if search:

        balances = balances.filter(
            Q(student__user__first_name__icontains=search)
            | Q(student__user__last_name__icontains=search)
            | Q(student__admission_number__icontains=search)
        )

    # ---------------------------------------------------------
    # CALCULATE REMAINING BALANCE
    # ---------------------------------------------------------

    for balance in balances:

        balance.total_paid = (
            balance.total_paid
            or Decimal("0.00")
        )

        balance.remaining_balance = (
            balance.amount
            - balance.total_paid
        )

    return render(
        request,
        "billing/opening_balance_list.html",
        {
            "balances": balances,
            "search": search,
        }
    )

def _bill_context_for_student(student, term):

    fee_breakdown = get_student_fee_breakdown(
        student,
        term
    )

    fee_amount = sum(
        item["amount"]
        for item in fee_breakdown
    )

    total_paid = sum(
        item["paid"]
        for item in fee_breakdown
    )

    balance = sum(
        item["balance"]
        for item in fee_breakdown
    )

    return {
        'student': student,
        'term': term,
        'fee_amount': fee_amount,
        'total_paid': total_paid,
        'balance': balance,
        'fee_breakdown': fee_breakdown,
        'school_settings': SchoolSettings.load(
            student.user.school
        ),
    }

@login_required
@school_permission_required("billing.view")
@billing_required
def select_student_bill(request):

    if request.method == "POST":

        form = StudentBillForm(
            request.POST,
            user=request.user
        )

        if form.is_valid():

            student = form.cleaned_data["student"]
            term = form.cleaned_data["term"]

            return redirect(
                "student_bill",
                student_id=student.id,
                term_id=term.id
            )

    else:

        form = StudentBillForm(
            user=request.user
        )

    return render(
        request,
        "billing/select_student_bill.html",
        {
            "form": form,
        }
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def students_by_class(request):

    school_class_id = request.GET.get("school_class")

    if not school_class_id:
        return JsonResponse(
            {"students": []}
        )

    students_queryset = Student.objects.filter(
        school_class_id=school_class_id,
        is_active=True,
        user__school=request.user.school,
    ).select_related(
        "user"
    ).order_by(
        "user__first_name",
        "user__last_name"
    )

    students = []

    for student in students_queryset:

        students.append({
            "id": student.id,
            "name": student.user.get_full_name(),
            "admission_number": student.admission_number,
        })

    return JsonResponse({
        "students": students
    })
    
@login_required
@school_permission_required("billing.view")
@billing_required
def terms_by_session(request):

    session_id = request.GET.get("session")

    if not session_id:
        return JsonResponse(
            {"terms": []}
        )

    session = get_object_or_404(
        AcademicSession,
        id=session_id,
        school=request.user.school,
    )

    terms_queryset = Term.objects.filter(
        session=session
    ).order_by("name")

    terms = []

    for term in terms_queryset:

        terms.append({
            "id": term.id,
            "name": term.get_name_display(),
        })

    return JsonResponse({
        "terms": terms
    })

@login_required
def student_bill(request, student_id, term_id):

    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school
    )

    context = _bill_context_for_student(
        student,
        term
    )

    return render(
        request,
        'billing/bill.html',
        context
    )


@login_required
def student_bill_pdf(request, student_id, term_id):

    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school
    )

    context = _bill_context_for_student(
        student,
        term
    )

    template = get_template(
        'billing/bill.html'
    )

    html_string = template.render(
        context,
        request=request
    )

    response = HttpResponse(
        content_type='application/pdf'
    )

    response['Content-Disposition'] = (
        f'attachment; '
        f'filename="{student.admission_number}_bill.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri('/')
    ).write_pdf(response)

    return response


@login_required
@school_permission_required("billing.view")
@billing_required
def class_bill_pdf(request, class_id, term_id):

    school_class = get_object_or_404(
        SchoolClass,
        id=class_id,
        school=request.user.school
    )

    term = get_object_or_404(
        Term,
        id=term_id,
        session__school=request.user.school
    )

    students = Student.objects.filter(
        school_class=school_class,
        user__school=request.user.school,
        is_active=True
    )

    bills = [
        _bill_context_for_student(
            student,
            term
        )
        for student in students
    ]

    template = get_template(
        'billing/class_bills.html'
    )

    html_string = template.render(
        {
            'bills': bills,
            'school_class': school_class,
            'term': term,
        },
        request=request
    )

    response = HttpResponse(
        content_type='application/pdf'
    )

    response['Content-Disposition'] = (
        f'attachment; '
        f'filename="{school_class}_bills.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri('/')
    ).write_pdf(response)

    return response


@login_required
@school_permission_required("billing.manage")
@billing_required
def edit_opening_balance(request, balance_id):

    balance_queryset = OpeningBalance.objects.all()

    if not request.user.is_superuser:
        balance_queryset = balance_queryset.filter(
            student__user__school=request.user.school
        )

    balance = get_object_or_404(
        balance_queryset,
        id=balance_id
    )

    if request.method == "POST":

        form = OpeningBalanceForm(
            request.POST,
            instance=balance,
            user=request.user
        )

        if form.is_valid():

            updated_balance = form.save(commit=False)

            if (
                not request.user.is_superuser
                and updated_balance.student.user.school_id
                != request.user.school_id
            ):
                raise PermissionDenied(
                    "You cannot assign an opening balance "
                    "to a student from another school."
                )

            updated_balance.save()

            return redirect(
                "opening_balance_list"
            )

    else:

        form = OpeningBalanceForm(
            instance=balance,
            user=request.user
        )

    return render(
        request,
        "billing/add_opening_balance.html",
        {
            "form": form,
        },
    )
    
@login_required
@school_permission_required("billing.manage")
@billing_required
def delete_opening_balance(request, balance_id):

    balance_queryset = OpeningBalance.objects.all()

    if not request.user.is_superuser:
        balance_queryset = balance_queryset.filter(
            student__user__school=request.user.school
        )

    balance = get_object_or_404(
        balance_queryset,
        id=balance_id
    )

    balance.delete()

    return redirect(
        "opening_balance_list"
    )


@login_required
@school_permission_required("billing.view")
@billing_required
def payment_list(request):

    payments = Payment.objects.select_related(
        "student",
        "student__user",
        "student__school_class",
        "term",
    ).filter(
        student__user__school=request.user.school
    ).order_by(
        "-date_paid",
        "-id"
    )

    search = request.GET.get("search")
    class_id = request.GET.get("class")
    term_id = request.GET.get("term")
    method = request.GET.get("method")

    if search:
        payments = payments.filter(
            Q(receipt_number__icontains=search)
            | Q(student__admission_number__icontains=search)
            | Q(student__user__first_name__icontains=search)
            | Q(student__user__last_name__icontains=search)
        )

    if class_id:
        payments = payments.filter(
            student__school_class_id=class_id,
            student__school_class__school=request.user.school
        )

    if term_id:
        payments = payments.filter(
            term_id=term_id,
            term__session__school=request.user.school
        )

    if method:
        payments = payments.filter(
            payment_method=method
        )

    return render(
        request,
        "billing/payment_list.html",
        {
            "payments": payments,
            "classes": SchoolClass.objects.filter(
                school=request.user.school
            ),
            "terms": Term.objects.filter(
                session__school=request.user.school
            ),
            "methods": Payment.PAYMENT_METHODS,
            "selected_class": class_id or "",
            "selected_term": term_id or "",
            "selected_method": method or "",
            "can_manage_payment_allocation": user_has_permission(
                request.user,
                "billing.manage",
            )
        },
    )


@login_required
@school_permission_required("billing.manage")
@feature_required("BILLING")
def manage_payment_allocation(request, payment_id):

    # ---------------------------------------------------------
    # PAYMENT — STRICT SCHOOL ISOLATION
    # ---------------------------------------------------------

    payment = get_object_or_404(
        Payment.objects.select_related(
            "student",
            "student__user",
            "term",
            "term__session",
        ),
        id=payment_id,
        student__user__school=request.user.school,
    )

    student = payment.student
    term = payment.term

    # ---------------------------------------------------------
    # CURRENT FEE BREAKDOWN
    # ---------------------------------------------------------
    # This includes the current payment's existing allocations.
    # We will add those allocations back below so they remain
    # available while this payment is being corrected.
    # ---------------------------------------------------------

    fee_breakdown = get_student_fee_breakdown(
        student,
        term,
    )

    existing_allocations = list(
        PaymentAllocation.objects.filter(
            payment=payment,
            fee_category__school=request.user.school,
        ).select_related(
            "fee_category",
        )
    )

    existing_by_category = {}

    for allocation in existing_allocations:

        category_id = allocation.fee_category_id

        existing_by_category[category_id] = (
            existing_by_category.get(
                category_id,
                Decimal("0.00"),
            )
            + allocation.amount
        )

    # ---------------------------------------------------------
    # EDITABLE FEE BALANCES
    # ---------------------------------------------------------
    # Release this payment's existing allocations back into
    # the available balance.
    # ---------------------------------------------------------

    editable_fee_breakdown = []

    for item in fee_breakdown:

        category_id = item["fee_category"].id

        editable_balance = (
            item["balance"]
            + existing_by_category.get(
                category_id,
                Decimal("0.00"),
            )
        )

        editable_item = item.copy()
        editable_item["balance"] = editable_balance

        editable_fee_breakdown.append(
            editable_item
        )

    # ---------------------------------------------------------
    # AVAILABLE FEE CATEGORIES
    # ---------------------------------------------------------

    fee_category_ids = [
        item["fee_category"].id
        for item in editable_fee_breakdown
        if item["balance"] > 0
    ]

    fee_categories = FeeCategory.objects.filter(
        id__in=fee_category_ids,
        school=request.user.school,
    ).order_by(
        "name"
    )

    # ---------------------------------------------------------
    # POST
    # ---------------------------------------------------------

    if request.method == "POST":

        allocation_formset = PaymentAllocationFormSet(
            request.POST,
            form_kwargs={
                "fee_categories": fee_categories,
                "fee_breakdown": editable_fee_breakdown,
            },
        )

        if allocation_formset.is_valid():

            payment_amount = payment.amount

            allocation_total = Decimal("0.00")

            allocation_data = []

            for allocation_form in allocation_formset:

                if not allocation_form.cleaned_data:
                    continue

                if allocation_form.cleaned_data.get("DELETE"):
                    continue

                category = allocation_form.cleaned_data.get(
                    "fee_category"
                )

                amount = allocation_form.cleaned_data.get(
                    "amount"
                )

                if not category or not amount:
                    continue

                allocation_total += amount

                allocation_data.append(
                    {
                        "fee_category": category,
                        "amount": amount,
                        "note": allocation_form.cleaned_data.get(
                            "note",
                            "",
                        ),
                    }
                )

            # -------------------------------------------------
            # TOTAL MUST MATCH PAYMENT
            # -------------------------------------------------

            if allocation_total != payment_amount:

                allocation_formset._non_form_errors.append(
                    forms.ValidationError(
                        "The allocation total must equal "
                        "the payment amount."
                    )
                )

            else:

                valid_allocations = True
                allocated_by_category = {}

                for allocation in allocation_data:

                    category_id = (
                        allocation["fee_category"].id
                    )

                    allocated_by_category[category_id] = (
                        allocated_by_category.get(
                            category_id,
                            Decimal("0.00"),
                        )
                        + allocation["amount"]
                    )

                # ---------------------------------------------
                # CATEGORY BALANCE VALIDATION
                # ---------------------------------------------

                for category_id, amount in (
                    allocated_by_category.items()
                ):

                    category = next(
                        allocation["fee_category"]
                        for allocation in allocation_data
                        if allocation["fee_category"].id
                        == category_id
                    )

                    category_balance = Decimal("0.00")

                    for item in editable_fee_breakdown:

                        if (
                            item["fee_category"].id
                            == category.id
                        ):
                            category_balance = item["balance"]
                            break

                    if amount > category_balance:

                        valid_allocations = False

                        allocation_formset._non_form_errors.append(
                            forms.ValidationError(
                                f"{category.name} has only "
                                f"₦{category_balance:,.2f} "
                                f"outstanding."
                            )
                        )

                # ---------------------------------------------
                # SAVE — ATOMIC REPLACEMENT
                # ---------------------------------------------

                if valid_allocations:

                    with transaction.atomic():

                        # ---------------------------------------------
                        # IDENTIFY OPTIONAL FEES AFFECTED BY THE EDIT
                        # ---------------------------------------------

                        affected_optional_category_ids = set()

                        # Optional fees previously allocated to this payment.
                        for allocation in existing_allocations:

                            if (
                                allocation.fee_category.category_type
                                == "OPTIONAL"
                            ):
                                affected_optional_category_ids.add(
                                    allocation.fee_category_id
                                )

                        # Optional fees being allocated to this payment now.
                        for allocation in allocation_data:

                            category = allocation["fee_category"]

                            if category.category_type == "OPTIONAL":

                                affected_optional_category_ids.add(
                                    category.id
                                )

                        # ---------------------------------------------
                        # DELETE ONLY NORMAL FEE ALLOCATIONS
                        # ---------------------------------------------
                        # Preserve any opening-balance allocations.
                        # ---------------------------------------------

                        PaymentAllocation.objects.filter(
                            payment=payment,
                            fee_category__isnull=False,
                        ).delete()

                        # ---------------------------------------------
                        # RECREATE THE CORRECTED ALLOCATIONS
                        # ---------------------------------------------

                        for allocation in allocation_data:

                            PaymentAllocation.objects.create(
                                payment=payment,
                                fee_category=allocation[
                                    "fee_category"
                                ],
                                amount=allocation[
                                    "amount"
                                ],
                                note=allocation[
                                    "note"
                                ],
                            )

                        # ---------------------------------------------
                        # RECALCULATE OPTIONAL FEE ENROLMENTS
                        # ---------------------------------------------

                        for category_id in affected_optional_category_ids:

                            fee_item = next(
                                (
                                    item
                                    for item in fee_breakdown
                                    if (
                                        item["fee_category"].id
                                        == category_id
                                        and item["category_type"] == "OPTIONAL"
                                    )
                                ),
                                None,
                            )

                            if not fee_item:
                                continue

                            # Check whether any positive allocation remains
                            # for this optional fee across the student's
                            # payments for this term.
                            has_allocation = PaymentAllocation.objects.filter(
                                payment__student=student,
                                payment__term=term,
                                fee_category_id=category_id,
                                amount__gt=Decimal("0.00"),
                            ).exists()

                            OptionalFeeEnrollment.objects.update_or_create(
                                fee_assignment=fee_item["assignment"],
                                student=student,
                                defaults={
                                    "opted_in": has_allocation,
                                },
                            )

                    messages.success(
                        request,
                        "Payment allocation updated successfully.",
                    )

                    return redirect(
                        "payment_list"
                    )

    else:

        # -----------------------------------------------------
        # LOAD EXISTING ALLOCATIONS
        # -----------------------------------------------------

        if existing_allocations:

            initial = [
                {
                    "fee_category": allocation.fee_category_id,
                    "amount": allocation.amount,
                    "note": allocation.note,
                }
                for allocation in existing_allocations
            ]

        else:

            # Payment has no allocation yet.
            # Provide one blank row so staff can create
            # the allocation without needing an "Add Row"
            # action.
            initial = [{}]

        allocation_formset = PaymentAllocationFormSet(
            initial=initial,
            form_kwargs={
                "fee_categories": fee_categories,
                "fee_breakdown": editable_fee_breakdown,
            },
        )

    # ---------------------------------------------------------
    # CURRENT ALLOCATION TOTAL
    # ---------------------------------------------------------

    total_allocated = sum(
        (
            allocation.amount
            for allocation in existing_allocations
        ),
        Decimal("0.00"),
    )

    return render(
        request,
        "billing/manage_payment_allocation.html",
        {
            "payment": payment,
            "student": student,
            "term": term,
            "allocation_formset": allocation_formset,
            "total_allocated": total_allocated,
            "payment_amount": payment.amount,
        },
    )
    
@login_required
@school_permission_required("billing.view")
@billing_required
def payment_receipt(request, payment_id):

    payment = get_object_or_404(
        Payment,
        id=payment_id,
        student__user__school=request.user.school
    )

    context = {
        "payment": payment,
        "school_settings": SchoolSettings.load(
            payment.student.user.school
            ),
    }

    return render(
        request,
        "billing/payment_receipt.html",
        context
    )
    

@login_required
@school_permission_required("billing.view")
@billing_required
def payment_receipt_pdf(request, payment_id):

    payment = get_object_or_404(
        Payment,
        id=payment_id,
        student__user__school=request.user.school
    )

    context = {
        "payment": payment,
        "school_settings": SchoolSettings.load(
            payment.student.user.school
        ),
    }

    template = get_template(
        "billing/payment_receipt.html"
    )

    html_string = template.render(
        context,
        request=request
    )

    response = HttpResponse(
        content_type="application/pdf"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="receipt_{payment.receipt_number}.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri("/")
    ).write_pdf(response)

    return response

@login_required
@feature_required("STUDENT_PORTAL")
def my_payment_receipt_pdf(request, payment_id):
    """
    Student-facing payment receipt.

    A student can only access a receipt belonging to
    their own payment record.
    """

    student = get_object_or_404(
        Student,
        user=request.user,
        user__school=request.user.school,
    )

    payment = get_object_or_404(
        Payment,
        id=payment_id,
        student=student,
        student__user__school=request.user.school,
    )

    context = {
        "payment": payment,
        "school_settings": SchoolSettings.load(
            payment.student.user.school
        ),
    }

    template = get_template(
        "billing/payment_receipt.html"
    )

    html_string = template.render(
        context,
        request=request
    )

    response = HttpResponse(
        content_type="application/pdf"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="receipt_{payment.receipt_number}.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri("/")
    ).write_pdf(response)

    return response

@login_required
@school_permission_required("billing.view")
@billing_required
def student_payment_history(request, student_id):

    student = get_object_or_404(
        Student,
        id=student_id,
        user__school=request.user.school
    )

    payments = Payment.objects.filter(
        student=student,
        student__user__school=request.user.school
    ).select_related(
        "term",
        "recorded_by"
    ).order_by(
        "-date_paid"
    )

    total_paid = payments.aggregate(
        total=models.Sum("amount")
    )["total"] or 0

    return render(
        request,
        "billing/student_payment_history.html",
        {
            "student": student,
            "payments": payments,
            "total_paid": total_paid,
        }
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def opening_balance_payment_history(request, balance_id):

    opening_balance = get_object_or_404(
        OpeningBalance.objects.select_related(
            "student",
            "student__user",
        ),
        id=balance_id,
        student__user__school=request.user.school,
    )

    payments = (
        opening_balance.payments
        .select_related("recorded_by")
        .order_by("-date_paid", "-id")
    )

    total_paid = (
        payments.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    remaining_balance = (
        opening_balance.amount
        - total_paid
    )

    return render(
        request,
        "billing/opening_balance_payment_history.html",
        {
            "opening_balance": opening_balance,
            "student": opening_balance.student,
            "payments": payments,
            "total_paid": total_paid,
            "remaining_balance": remaining_balance,
        },
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def opening_balance_payment_receipt(
    request,
    payment_id,
):

    payment = get_object_or_404(
        OpeningBalancePayment.objects.select_related(
            "opening_balance",
            "opening_balance__student",
            "opening_balance__student__user",
            "recorded_by",
        ),
        id=payment_id,
        opening_balance__student__user__school=request.user.school,
    
    )
    total_paid = (
        payment.opening_balance.payments.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    remaining_balance = (
        payment.opening_balance.amount
        - total_paid
    )
    
    context = {
        "student": payment.opening_balance.student,
        "payment": payment,
        "opening_balance": payment.opening_balance,
        "remaining_balance": remaining_balance,
        "school_settings": SchoolSettings.load(
            payment.opening_balance.student.user.school
        ),
    }

    return render(
        request,
        "billing/opening_balance_payment_receipt.html",
        context,
    )

@login_required
@school_permission_required("billing.view")
@billing_required
def opening_balance_payment_receipt_pdf(
    request,
    payment_id,
):

    payment = get_object_or_404(
        OpeningBalancePayment.objects.select_related(
            "opening_balance",
            "opening_balance__student",
            "opening_balance__student__user",
            "recorded_by",
        ),
        id=payment_id,
        opening_balance__student__user__school=request.user.school,
    
    )
    total_paid = (
        payment.opening_balance.payments.aggregate(
            total=Sum("amount")
        )["total"]
        or Decimal("0.00")
    )

    remaining_balance = (
        payment.opening_balance.amount
        - total_paid
    ) 

    context = {
        "student": payment.opening_balance.student,
        "payment": payment,
        "opening_balance": payment.opening_balance,
        "remaining_balance": remaining_balance,
        "school_settings": SchoolSettings.load(
            payment.opening_balance.student.user.school
        ),
    }

    template = get_template(
        "billing/opening_balance_payment_receipt.html"
    )

    html_string = template.render(
        context,
        request=request,
    )

    response = HttpResponse(
        content_type="application/pdf"
    )

    response["Content-Disposition"] = (
        f'attachment; filename="'
        f'opening_balance_receipt_'
        f'{payment.receipt_number}.pdf"'
    )

    HTML(
        string=html_string,
        base_url=request.build_absolute_uri("/")
    ).write_pdf(response)

    return response


@login_required
def student_account_statement(request, student_id):
    """
    Read-only allocation-based account statement across all sessions.

    Billing staff can view students in their school.
    Students can only view their own account statement.
    """

    if is_student(request.user):

        student = get_object_or_404(
            Student,
            id=student_id,
            user=request.user,
            user__school=request.user.school,
        )

    else:

        if not can_manage_billing(request.user):
            raise PermissionDenied(
                "You do not have permission to access this account statement."
            )

        student = get_object_or_404(
            Student,
            id=student_id,
            user__school=request.user.school,
        )

    # Deliberately derive paid amounts through get_student_fee_breakdown(),
    # which sums PaymentAllocation records.  Raw Payment amounts are not used:
    # legacy, unallocated payments must not reduce a category or term balance.
    sessions = sort_sessions_chronologically(
        AcademicSession.objects.filter(
            school=request.user.school,
        )
    )
    statement_sessions = []
    total_charged = Decimal("0.00")
    total_allocated = Decimal("0.00")

    for session in sessions:
        term_rows = []
        for term in sort_terms_chronologically(session.terms.all()):
            breakdown = get_student_fee_breakdown(student, term)
            charged = sum((item["amount"] for item in breakdown), Decimal("0.00"))
            allocated = sum((item["paid"] for item in breakdown), Decimal("0.00"))
            balance = sum((item["balance"] for item in breakdown), Decimal("0.00"))

            # Do not add empty terms to a statement.  A paid allocation is
            # included even if its matching fee assignment was later removed.
            allocation_exists = PaymentAllocation.objects.filter(
                payment__student=student,
                payment__term=term,
            ).exists()
            if charged or allocated or allocation_exists:
                term_rows.append({
                    "term": term,
                    "charged": charged,
                    "allocated": allocated,
                    "balance": balance,
                    "breakdown": breakdown,
                })
                total_charged += charged
                total_allocated += allocated

        if term_rows:
            statement_sessions.append({
                "session": session,
                "terms": term_rows,
                "charged": sum((row["charged"] for row in term_rows), Decimal("0.00")),
                "allocated": sum((row["allocated"] for row in term_rows), Decimal("0.00")),
                "arrears": sum((row["balance"] for row in term_rows), Decimal("0.00")),
            })

    # ---------------------------------------------------------
    # OPENING BALANCE
    # ---------------------------------------------------------

    opening_balance = OpeningBalance.objects.filter(
        student=student
    ).first()

    opening_amount = (
        opening_balance.amount
        if opening_balance
        else Decimal("0.00")
    )

    # ---------------------------------------------------------
    # OPENING BALANCE PAYMENTS
    # ---------------------------------------------------------

    opening_paid = Decimal("0.00")

    if opening_balance:

        opening_paid = (
            opening_balance.payments.aggregate(
                total=Sum("amount")
            )["total"]
            or Decimal("0.00")
        )

    # ---------------------------------------------------------
    # OPENING BALANCE REMAINING
    # ---------------------------------------------------------

    opening_arrears = (
        opening_amount - opening_paid
    )

    # Prevent negative balance in case of legacy/incorrect data.

    if opening_arrears < Decimal("0.00"):

        opening_arrears = Decimal("0.00")

    # ---------------------------------------------------------
    # TERM ARREARS
    # ---------------------------------------------------------

    term_arrears = sum(
        (
            session_row["arrears"]
            for session_row in statement_sessions
        ),
        Decimal("0.00"),
    )

    # ---------------------------------------------------------
    # TOTAL ACCOUNT ARREARS
    # ---------------------------------------------------------

    account_arrears = (
        term_arrears
        + opening_arrears
    )

    return render(
        request,
        "billing/student_account_statement.html",
        {
            "student": student,
            "is_student_portal": is_student(request.user),
            "statement_sessions": statement_sessions,
            "total_charged": total_charged,
            "total_allocated": total_allocated,
            "term_arrears": term_arrears,

            "opening_balance": opening_balance,
            "opening_amount": opening_amount,
            "opening_paid": opening_paid,
            "opening_arrears": opening_arrears,

            "account_arrears": account_arrears,
        },
    )
    
@login_required
@school_permission_required("billing.view")
@billing_required
def select_student_account_statement(request):

    school = request.user.school

    students = Student.objects.filter(
        user__school=school,
        is_active=True,
    ).select_related(
        "user",
        "school_class",
    ).order_by(
        "school_class__name",
        "user__last_name",
        "user__first_name",
    )

    query = request.GET.get("q", "").strip()

    if query:
        students = students.filter(
            Q(user__first_name__icontains=query)
            | Q(user__last_name__icontains=query)
            | Q(admission_number__icontains=query)
        )

    return render(
        request,
        "billing/select_student_account_statement.html",
        {
            "students": students,
            "query": query,
        },
    )
    
@login_required
@feature_required("STUDENT_PORTAL")
def my_payment_history(request):
    """
    Student-facing payment history.

    A student can only see payments belonging to their own
    student account.
    """

    student = get_object_or_404(
        Student,
        user=request.user,
        user__school=request.user.school,
    )

    payments = (
        Payment.objects
        .filter(
            student=student,
            student__user__school=request.user.school,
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

    total_paid = payments.aggregate(
        total=models.Sum("amount")
    )["total"] or 0

    return render(
        request,
        "billing/student_payment_history.html",
        {
            "student": student,
            "payments": payments,
            "total_paid": total_paid,
            "is_student_portal": True,
        }
    )
    
