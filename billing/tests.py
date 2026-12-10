from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from academics.models import AcademicSession, Term
from accounts.models import User

from schools.models import School, SchoolRole, Permission
from students.models import SchoolClass, Student, Department
from datetime import date
from billing.models import (
    FeeAssignment,
    FeeCategory,
    OptionalFeeEnrollment,
    Payment,
    PaymentAllocation,
    get_fee_assignments_for_student,
    get_student_fee_breakdown,
    get_current_term_billing_summary,
)

from schools.models import (
    Feature,
    SubscriptionPackage,
    SchoolSubscription,
)

class BillingConsistencyTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="School One", code="SCH1")
        self.other_school = School.objects.create(name="School Two", code="SCH2")
        
        billing_feature = Feature.objects.create(
            code="BILLING",
            name="Billing",
            is_active=True,
        )

        self.package = SubscriptionPackage.objects.get(
            name=SubscriptionPackage.PackageType.STANDARD,
            is_active=True,
        )

        self.package.features.add(
            billing_feature
        )

        SchoolSubscription.objects.create(
            school=self.school,
            package=self.package,
            billing_cycle=SchoolSubscription.BillingCycle.TERMLY,
            start_date=date.today(),
            is_active=True,
        )
        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="Primary 1",
        )
        session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
            is_current=True,
        )
        self.term = Term.objects.create(
            session=session,
            name=Term.TermName.FIRST,
            is_current=True,
        )
        self.student_user = User.objects.create_user(
            username="student-one",
            school=self.school,
            role=User.Role.STUDENT,
        )
        self.student = Student.objects.create(
            user=self.student_user,
            school_class=self.school_class,
            admission_number="SCH1-001",
        )
        self.bursar = User.objects.create_user(
            username="bursar-one",
            school=self.school,
            role=User.Role.TEACHER,
        )
        
        billing_permissions = [
            {
                "code": "billing.view",
                "name": "View Billing",
            },
            {
                "code": "billing.manage",
                "name": "Manage Billing",
            },
            {
                "code": "billing.record_payment",
                "name": "Record Payments",
            },
            {
                "code": "billing.edit_payment",
                "name": "Edit Payments",
            },
            {
                "code": "billing.delete_payment",
                "name": "Delete Payments",
            },
            {
                "code": "billing.view_reports",
                "name": "View Billing Reports",
            },
        ]

        for permission_data in billing_permissions:
            Permission.objects.create(
                code=permission_data["code"],
                name=permission_data["name"],
                module="Billing",
                is_active=True,
            )


        self.bursar_role = SchoolRole.objects.create(
            school=self.school,
            name="Bursar",
        )

        self.bursar_role.permissions.set(
            Permission.objects.filter(
                code__in=[
                    "billing.view",
                    "billing.manage",
                    "billing.record_payment",
                    "billing.edit_payment",
                    "billing.delete_payment",
                    "billing.view_reports",
                ]
            )
        )

        self.bursar.school_role = self.bursar_role
        self.bursar.save(update_fields=["school_role"])
        
        self.category = FeeCategory.objects.create(
            school=self.school,
            name="Tuition",
        )
        FeeAssignment.objects.create(
            fee_category=self.category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("100.00"),
        )
        self.client.force_login(self.bursar)

    def test_students_owing_matches_bill_when_a_legacy_payment_has_no_allocation(self):
        # This is the reported defect: a raw legacy payment made the old
        # cumulative list show no balance, although the bill still had no
        # category allocation and correctly showed a balance of 100.
        Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("100.00"),
            recorded_by=self.bursar,
        )

        response = self.client.get(
            reverse("students_owing"),
            {"term": self.term.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.admission_number)
        self.assertEqual(response.context["rows"][0]["balance"], Decimal("100.00"))

    def test_duplicate_category_allocations_are_rejected_before_payment_is_created(self):
        response = self.client.post(
            reverse("record_payment", args=[self.student.id, self.term.id]),
            {
                "amount": "120.00",
                "payment_method": "Cash",
                "reference": "",
                "note": "",
                "form-TOTAL_FORMS": "2",
                "form-INITIAL_FORMS": "0",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-fee_category": str(self.category.id),
                "form-0-amount": "60.00",
                "form-0-note": "",
                "form-1-fee_category": str(self.category.id),
                "form-1-amount": "60.00",
                "form-1-note": "",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tuition has only")
        self.assertEqual(Payment.objects.count(), 0)

    def test_record_payment_cannot_access_student_from_another_school(self):
        other_class = SchoolClass.objects.create(
            school=self.other_school,
            name="Primary 1",
        )
        other_user = User.objects.create_user(
            username="student-two",
            school=self.other_school,
            role=User.Role.STUDENT,
        )
        other_student = Student.objects.create(
            user=other_user,
            school_class=other_class,
            admission_number="SCH2-001",
        )

        response = self.client.get(
            reverse("record_payment", args=[other_student.id, self.term.id])
        )

        self.assertEqual(response.status_code, 404)

    def test_account_statement_uses_allocations_and_shows_prior_session_arrears(self):
        prior_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )
        prior_term = Term.objects.create(
            session=prior_session,
            name=Term.TermName.THIRD,
        )
        FeeAssignment.objects.create(
            fee_category=self.category,
            term=prior_term,
            school_class=self.school_class,
            amount=Decimal("80.00"),
        )
        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("40.00"),
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=self.category,
            amount=Decimal("40.00"),
        )
        # This legacy payment is deliberately not allocated and must not
        # reduce the current term's balance on the statement.
        Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("60.00"),
            recorded_by=self.bursar,
        )

        response = self.client.get(
            reverse("student_account_statement", args=[self.student.id])
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["term_arrears"], Decimal("140.00"))
        self.assertEqual(response.context["account_arrears"], Decimal("140.00"))
        self.assertContains(response, "2025/2026")
        self.assertContains(response, "140.00")
    
    def test_account_statement_orders_sessions_and_terms_by_actual_dates(self):
        # Create sessions in an order that conflicts with their dates
        # and names, so the test verifies actual chronological ordering.
        earlier_session = AcademicSession.objects.create(
            school=self.school,
            name="2027/2028",
        )
        later_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        # Deliberately make the SECOND term earlier than the FIRST term.
        first_term = Term.objects.create(
            session=earlier_session,
            name=Term.TermName.FIRST,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 3, 31),
        )
        second_term = Term.objects.create(
            session=earlier_session,
            name=Term.TermName.SECOND,
            start_date=date(2024, 9, 1),
            end_date=date(2024, 12, 15),
        )

        later_term = Term.objects.create(
            session=later_session,
            name=Term.TermName.FIRST,
            start_date=date(2026, 1, 1),
            end_date=date(2026, 3, 31),
        )

        for term in (first_term, second_term, later_term):
            FeeAssignment.objects.create(
                fee_category=self.category,
                term=term,
                school_class=self.school_class,
                amount=Decimal("50.00"),
            )

        response = self.client.get(
            reverse("student_account_statement", args=[self.student.id])
        )

        self.assertEqual(response.status_code, 200)

        statement_sessions = response.context["statement_sessions"]

        # Complete-date sessions come first, ordered by actual dates.
        self.assertEqual(
            [row["session"] for row in statement_sessions],
            [earlier_session, later_session, self.term.session],
        )

        # Terms within a session are also ordered by actual dates.
        self.assertEqual(
            [
                row["term"]
                for row in statement_sessions[0]["terms"]
            ],
            [second_term, first_term],
        )
    

    def test_students_owing_includes_prior_term_arrears_after_selected_term_is_paid(self):
        prior_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )
        prior_term = Term.objects.create(session=prior_session, name=Term.TermName.THIRD)
        FeeAssignment.objects.create(
            fee_category=self.category,
            term=prior_term,
            school_class=self.school_class,
            amount=Decimal("80.00"),
        )
        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("100.00"),
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=self.category,
            amount=Decimal("100.00"),
        )

        response = self.client.get(reverse("students_owing"), {"term": self.term.id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["rows"]), 1)
        row = response.context["rows"][0]
        self.assertEqual(row["balance"], Decimal("0.00"))
        self.assertEqual(row["account_arrears"], Decimal("80.00"))
        self.assertEqual(row["outstanding_terms"][0]["term"], prior_term)

    def test_class_and_department_fee_only_applies_to_matching_class(self):
        science_department = Department.objects.create(
            school=self.school,
            name="Science",
        )

        ss3 = SchoolClass.objects.create(
            school=self.school,
            name="SS3",
        )

        ss1 = SchoolClass.objects.create(
            school=self.school,
            name="SS1",
        )

        ss3_student_user = User.objects.create_user(
            username="ss3_science_student",
            password="password123",
            school=self.school,
        )

        ss3_student = Student.objects.create(
            user=ss3_student_user,
            school_class=ss3,
            department=science_department,
        )

        ss1_student_user = User.objects.create_user(
            username="ss1_science_student",
            password="password123",
            school=self.school,
        )

        ss1_student = Student.objects.create(
            user=ss1_student_user,
            school_class=ss1,
            department=science_department,
        )

        science_fee = FeeCategory.objects.create(
            school=self.school,
            name="Science Fee",
            category_type="COMPULSORY",
        )

        assignment = FeeAssignment.objects.create(
            fee_category=science_fee,
            term=self.term,
            school_class=ss3,
            department=science_department,
            amount=Decimal("50000.00"),
        )

        ss3_assignments = get_fee_assignments_for_student(
            ss3_student,
            self.term,
        )

        ss1_assignments = get_fee_assignments_for_student(
            ss1_student,
            self.term,
        )

        self.assertIn(
            assignment,
            ss3_assignments,
        )

        self.assertNotIn(
            assignment,
            ss1_assignments,
        )
    
    
    def test_department_fee_does_not_apply_to_another_department_in_same_class(self):
        science = Department.objects.create(
            school=self.school,
            name="Science",
        )
        humanities = Department.objects.create(
            school=self.school,
            name="Humanities",
        )

        ss2 = SchoolClass.objects.create(
            school=self.school,
            name="SS2",
        )

        science_user = User.objects.create_user(
            username="ss2_science_fee_student",
            password="password123",
            school=self.school,
        )
        science_student = Student.objects.create(
            user=science_user,
            school_class=ss2,
            department=science,
        )

        tuition = FeeCategory.objects.create(
            school=self.school,
            name="Department Tuition",
            category_type="COMPULSORY",
        )

        humanities_assignment = FeeAssignment.objects.create(
            fee_category=tuition,
            term=self.term,
            school_class=ss2,
            department=humanities,
            amount=Decimal("46000.00"),
        )
        science_assignment = FeeAssignment.objects.create(
            fee_category=tuition,
            term=self.term,
            school_class=ss2,
            department=science,
            amount=Decimal("52000.00"),
        )

        assignments = get_fee_assignments_for_student(
            science_student,
            self.term,
        )

        tuition_assignments = [
            assignment
            for assignment in assignments
            if assignment.fee_category_id == tuition.id
        ]

        self.assertEqual(len(tuition_assignments), 1)
        self.assertEqual(tuition_assignments[0], science_assignment)
        self.assertNotIn(humanities_assignment, assignments)
        self.assertEqual(
            tuition_assignments[0].amount,
            Decimal("52000.00"),
        )
        
        breakdown = get_student_fee_breakdown(
            science_student,
            self.term,
        )

        tuition_breakdown = [
            item
            for item in breakdown
            if item["fee_category"].id == tuition.id
        ]
        
        self.assertEqual(len(tuition_breakdown), 1)
        self.assertEqual(
            tuition_breakdown[0]["amount"],
            Decimal("52000.00"),
        )
        self.assertEqual(
            tuition_breakdown[0]["balance"],
            Decimal("52000.00"),
        )

  

    def test_optional_fee_is_included_by_default_without_enrollment(self):
        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Graduation Fee",
            category_type="OPTIONAL",
        )

        assignment = FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("25000.00"),
        )

        assignments = get_fee_assignments_for_student(
            self.student,
            self.term,
        )

        self.assertIn(
            assignment,
            assignments,
        )

    def test_optional_fee_is_excluded_when_student_opts_out(self):
        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Excursion Fee",
            category_type="OPTIONAL",
        )

        assignment = FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("15000.00"),
        )

        OptionalFeeEnrollment.objects.create(
            fee_assignment=assignment,
            student=self.student,
            opted_in=False,
        )

        assignments = get_fee_assignments_for_student(
            self.student,
            self.term,
        )

        self.assertNotIn(
            assignment,
            assignments,
        )
        
    def test_billing_summary_preserves_totals_and_optional_fee_opt_out(self):
        second_user = User.objects.create_user(
            username="student-two",
            school=self.school,
            role=User.Role.STUDENT,
        )
        second_student = Student.objects.create(
            user=second_user,
            school_class=self.school_class,
            admission_number="SCH1-002",
        )

        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Excursion Fee",
            category_type="OPTIONAL",
        )
        FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("25.00"),
        )

        OptionalFeeEnrollment.objects.create(
            fee_assignment=FeeAssignment.objects.get(
                fee_category=optional_category,
                term=self.term,
            ),
            student=self.student,
            opted_in=False,
        )

        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("40.00"),
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=self.category,
            amount=Decimal("40.00"),
        )

        # Legacy/unallocated payments count as collected but do not
        # reduce the student's category balance.
        Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("10.00"),
            recorded_by=self.bursar,
        )

        summary = get_current_term_billing_summary(
            [self.student, second_student],
            self.term,
        )

        self.assertEqual(
            summary["outstanding"],
            Decimal("185.00"),
        )
        
        self.assertEqual(summary["total_collected"], Decimal("50.00"))
        self.assertEqual(summary["students_owing"], 2)
        self.assertEqual(
            summary["expected_revenue"],
            Decimal("225.00"),
        )
        self.assertEqual(summary["collection_rate"], Decimal("22.22"))

    def test_billing_summary_recorded_payment_owing_mode_preserves_outstanding(self):
        Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("100.00"),
            recorded_by=self.bursar,
        )

        default_summary = get_current_term_billing_summary(
            [self.student],
            self.term,
        )

        billing_summary = get_current_term_billing_summary(
            [self.student],
            self.term,
            count_owing_by_recorded_payments=True,
        )

        # Default behaviour remains allocation-based.
        self.assertEqual(default_summary["students_owing"], 1)

        # Billing-page behaviour uses recorded payments.
        self.assertEqual(billing_summary["students_owing"], 0)

        # Neither calculation treats an unallocated payment
        # as an allocation against the student's fee.
        self.assertEqual(
            default_summary["outstanding"],
            Decimal("100.00"),
        )
        self.assertEqual(
            billing_summary["outstanding"],
            Decimal("100.00"),
        )
    
    def test_billing_dashboard_includes_inactive_student_payments(self):
        inactive_user = User.objects.create_user(
            username="inactive-student",
            school=self.school,
            role=User.Role.STUDENT,
        )

        inactive_student = Student.objects.create(
            user=inactive_user,
            school_class=self.school_class,
            admission_number="SCH1-004",
            is_active=False,
        )

        # Active student's payment is unallocated.
        Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("100.00"),
            recorded_by=self.bursar,
        )

        # Inactive student's payment must still count towards
        # the school-wide collection total.
        Payment.objects.create(
            student=inactive_student,
            term=self.term,
            amount=Decimal("25.00"),
            recorded_by=self.bursar,
        )

        response = self.client.get(
            reverse("billing_dashboard")
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context["current_term_collected"],
            Decimal("125.00"),
        )
        self.assertEqual(
            response.context["expected_revenue"],
            Decimal("100.00"),
        )
        self.assertEqual(
            response.context["outstanding"],
            Decimal("100.00"),
        )
        self.assertEqual(
            response.context["students_owing"],
            0,
        )
        self.assertEqual(
            response.context["collection_rate"],
            125.00,
        )
    
    def test_billing_summary_uses_a_bounded_number_of_queries(self):
        second_user = User.objects.create_user(
            username="student-three",
            school=self.school,
            role=User.Role.STUDENT,
        )
        second_student = Student.objects.create(
            user=second_user,
            school_class=self.school_class,
            admission_number="SCH1-003",
        )
        
        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Query Test Optional Fee",
            category_type="OPTIONAL",
        )

        optional_assignment = FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("25.00"),
        )

        OptionalFeeEnrollment.objects.create(
            fee_assignment=optional_assignment,
            student=self.student,
            opted_in=False,
        )

        students = [self.student, second_student]

        with self.assertNumQueries(5):
            summary = get_current_term_billing_summary(
                students,
                self.term,
            )

        self.assertEqual(summary["students_owing"], 2)
        self.assertEqual(
            summary["expected_revenue"],
            Decimal("225.00"),
        )

    def test_billing_summary_returns_zero_totals_for_no_students(self):
        summary = get_current_term_billing_summary(
            [],
            self.term,
        )

        self.assertEqual(
            summary,
            {
                "total_collected": Decimal("0.00"),
                "students_owing": 0,
                "outstanding": Decimal("0.00"),
                "expected_revenue": Decimal("0.00"),
                "collection_rate": 0,
            },
        )
        
    def test_billing_summary_prioritizes_individual_fee_assignment(self):
        FeeAssignment.objects.create(
            fee_category=self.category,
            term=self.term,
            student=self.student,
            amount=Decimal("150.00"),
        )

        summary = get_current_term_billing_summary(
            [self.student],
            self.term,
        )

        self.assertEqual(
            summary["expected_revenue"],
            Decimal("150.00"),
        )
        self.assertEqual(
            summary["outstanding"],
            Decimal("150.00"),
        )