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

    def test_optional_fee_remains_included_when_student_opts_out(self):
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

        self.assertIn(
            assignment,
            assignments,
        )
        
    def test_billing_summary_includes_optional_fees_in_bills_but_not_expected_revenue_without_payment(self):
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
            Decimal("210.00"),
        )
        
        self.assertEqual(summary["total_collected"], Decimal("50.00"))
        self.assertEqual(summary["students_owing"], 2)
        self.assertEqual(
            summary["expected_revenue"],
            Decimal("200.00"),
        )
        self.assertEqual(summary["collection_rate"], Decimal("25.00"))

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

        with self.assertNumQueries(4):
            summary = get_current_term_billing_summary(
                students,
                self.term,
            )

        self.assertEqual(summary["students_owing"], 2)
        self.assertEqual(
            summary["expected_revenue"],
            Decimal("200.00"),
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
        
    def test_optional_fee_is_counted_in_expected_revenue_after_payment_allocation(self):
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

        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("5.00"),
            recorded_by=self.bursar,
        )

        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=optional_category,
            amount=Decimal("5.00"),
        )

        summary = get_current_term_billing_summary(
            [self.student],
            self.term,
        )

        self.assertEqual(
            summary["expected_revenue"],
            Decimal("125.00"),
        )

        self.assertEqual(
            summary["outstanding"],
            Decimal("120.00"),
        )
    
    def test_term_financial_report_handles_unpaid_and_paid_optional_fees(self):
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

        url = reverse("term_financial_report")

        # Optional fee is visible but not yet included in expected revenue.
        response = self.client.get(
            url,
            {
                "session": self.term.session_id,
                "term": self.term.id,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["expected_revenue"],
            Decimal("100.00"),
        )
        self.assertEqual(
            response.context["outstanding"],
            Decimal("125.00"),
        )

        optional_row = next(
            row for row in response.context["category_rows"]
            if row["category"].id == optional_category.id
        )
        self.assertEqual(optional_row["expected"], Decimal("0.00"))
        self.assertEqual(optional_row["balance"], Decimal("25.00"))

        # A positive allocation makes the optional fee count as expected revenue.
        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("5.00"),
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=optional_category,
            amount=Decimal("5.00"),
        )

        response = self.client.get(
            url,
            {
                "session": self.term.session_id,
                "term": self.term.id,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["expected_revenue"],
            Decimal("125.00"),
        )
        self.assertEqual(
            response.context["outstanding"],
            Decimal("120.00"),
        )
        
    def test_session_financial_report_handles_unpaid_and_paid_optional_fees(self):
        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Excursion Fee",
            category_type="OPTIONAL",
        )

        assignment = FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("25.00"),
        )

        OptionalFeeEnrollment.objects.create(
            fee_assignment=assignment,
            student=self.student,
            opted_in=False,
        )

        url = reverse("session_financial_report")

        # Optional fee remains visible but is excluded from expected revenue.
        response = self.client.get(
            url,
            {"session": self.term.session_id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["expected_revenue"],
            Decimal("100.00"),
        )
        self.assertEqual(
            response.context["outstanding"],
            Decimal("125.00"),
        )

        optional_row = next(
            row for row in response.context["category_rows"]
            if row["category"].id == optional_category.id
        )
        self.assertEqual(optional_row["expected"], Decimal("0.00"))
        self.assertEqual(optional_row["balance"], Decimal("25.00"))

        # After a positive allocation, include the optional fee in expected revenue.
        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("5.00"),
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=optional_category,
            amount=Decimal("5.00"),
        )

        response = self.client.get(
            url,
            {"session": self.term.session_id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["expected_revenue"],
            Decimal("125.00"),
        )
        self.assertEqual(
            response.context["outstanding"],
            Decimal("120.00"),
        )

        term_row = next(
            row for row in response.context["term_rows"]
            if row["term"].id == self.term.id
        )
        self.assertEqual(term_row["expected"], Decimal("125.00"))
        
    def create_optional_fee(self):
        optional_category = FeeCategory.objects.create(
            school=self.school,
            name="Graduation Party",
            category_type="OPTIONAL",
        )
        assignment = FeeAssignment.objects.create(
            fee_category=optional_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("25.00"),
        )
        return optional_category, assignment


    def test_recording_optional_fee_payment_opts_student_in(self):
        optional_category, assignment = self.create_optional_fee()

        response = self.client.post(
            reverse("record_payment", args=[self.student.id, self.term.id]),
            {
                "amount": "10.00",
                "payment_method": "Cash",
                "reference": "",
                "note": "",
                "form-TOTAL_FORMS": "1",
                "form-INITIAL_FORMS": "0",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-fee_category": str(optional_category.id),
                "form-0-amount": "10.00",
                "form-0-note": "",
            },
        )

        self.assertEqual(response.status_code, 200)

        enrollment = OptionalFeeEnrollment.objects.get(
            fee_assignment=assignment,
            student=self.student,
        )
        self.assertTrue(enrollment.opted_in)

        self.assertTrue(
            PaymentAllocation.objects.filter(
                payment__student=self.student,
                fee_category=optional_category,
                amount=Decimal("10.00"),
            ).exists()
        )


    def test_editing_payment_removes_optional_opt_in_when_no_allocation_remains(self):
        optional_category, assignment = self.create_optional_fee()

        payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("10.00"),
            payment_method="Cash",
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=payment,
            fee_category=optional_category,
            amount=Decimal("10.00"),
        )
        OptionalFeeEnrollment.objects.create(
            fee_assignment=assignment,
            student=self.student,
            opted_in=True,
        )

        response = self.client.post(
            reverse("manage_payment_allocation", args=[payment.id]),
            {
                "form-TOTAL_FORMS": "1",
                "form-INITIAL_FORMS": "1",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-fee_category": str(self.category.id),
                "form-0-amount": "10.00",
                "form-0-note": "",
            },
        )

        self.assertEqual(response.status_code, 302)

        enrollment = OptionalFeeEnrollment.objects.get(
            fee_assignment=assignment,
            student=self.student,
        )
        self.assertFalse(enrollment.opted_in)

        self.assertFalse(
            PaymentAllocation.objects.filter(
                payment=payment,
                fee_category=optional_category,
            ).exists()
        )
        self.assertTrue(
            PaymentAllocation.objects.filter(
                payment=payment,
                fee_category=self.category,
                amount=Decimal("10.00"),
            ).exists()
        )


    def test_editing_payment_keeps_optional_opt_in_if_another_payment_still_allocates_it(self):
        optional_category, assignment = self.create_optional_fee()

        first_payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("10.00"),
            payment_method="Cash",
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=first_payment,
            fee_category=optional_category,
            amount=Decimal("10.00"),
        )

        second_payment = Payment.objects.create(
            student=self.student,
            term=self.term,
            amount=Decimal("10.00"),
            payment_method="Cash",
            recorded_by=self.bursar,
        )
        PaymentAllocation.objects.create(
            payment=second_payment,
            fee_category=optional_category,
            amount=Decimal("10.00"),
        )

        enrollment = OptionalFeeEnrollment.objects.create(
            fee_assignment=assignment,
            student=self.student,
            opted_in=True,
        )

        response = self.client.post(
            reverse("manage_payment_allocation", args=[first_payment.id]),
            {
                "form-TOTAL_FORMS": "1",
                "form-INITIAL_FORMS": "1",
                "form-MIN_NUM_FORMS": "0",
                "form-MAX_NUM_FORMS": "1000",
                "form-0-fee_category": str(self.category.id),
                "form-0-amount": "10.00",
                "form-0-note": "",
            },
        )

        self.assertEqual(response.status_code, 302)

        enrollment.refresh_from_db()
        self.assertTrue(enrollment.opted_in)

        self.assertTrue(
            PaymentAllocation.objects.filter(
                payment=second_payment,
                fee_category=optional_category,
                amount__gt=Decimal("0.00"),
            ).exists()
        )
        self.assertFalse(
            PaymentAllocation.objects.filter(
                payment=first_payment,
                fee_category=optional_category,
            ).exists()
        )
    
    def create_bulk_optional_fee(self):
        return FeeCategory.objects.create(
            school=self.school,
            name="Bulk Optional Fee",
            category_type="OPTIONAL",
        )


    def post_bulk_optional_fee(self, category, classes):
        return self.client.post(
            reverse("add_bulk_fee_assignment"),
            {
                "fee_category": category.pk,
                "session": self.term.session_id,
                "term": self.term.pk,
                "school_classes": [str(school_class.pk) for school_class in classes],
                "amount": "2500.00",
                "is_active": "on",
            },
        )
        
    def test_bulk_optional_fee_assignment_creates_one_assignment_per_class(self):
        category = self.create_bulk_optional_fee()

        second_class = SchoolClass.objects.create(
            school=self.school,
            name="Primary 2",
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class, second_class],
        )

        self.assertRedirects(
            response,
            reverse("fee_assignment_list"),
        )

        assignments = FeeAssignment.objects.filter(
            fee_category=category,
            term=self.term,
            department__isnull=True,
            student__isnull=True,
        )

        self.assertEqual(assignments.count(), 2)

        self.assertSetEqual(
            set(assignments.values_list("school_class_id", flat=True)),
            {self.school_class.pk, second_class.pk},
        )

        self.assertTrue(
            all(
                assignment.amount == Decimal("2500.00")
                for assignment in assignments
            )
        )

        self.assertEqual(
            OptionalFeeEnrollment.objects.filter(
                fee_assignment__in=assignments
            ).count(),
            0,
        )
        
    def test_bulk_optional_fee_assignment_creates_nothing_if_one_class_is_duplicate(self):
        category = self.create_bulk_optional_fee()

        second_class = SchoolClass.objects.create(
            school=self.school,
            name="Primary 2",
        )

        FeeAssignment.objects.create(
            fee_category=category,
            term=self.term,
            school_class=second_class,
            amount=Decimal("2000.00"),
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class, second_class],
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
            ).count(),
            1,
        )

        self.assertContains(
            response,
            "No assignments were created.",
        )
        
    def test_inactive_class_wide_assignment_blocks_bulk_duplicate(self):
        category = self.create_bulk_optional_fee()

        FeeAssignment.objects.create(
            fee_category=category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("2000.00"),
            is_active=False,
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class],
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
            ).count(),
            1,
        )
        
    def test_bulk_optional_fee_assignment_rejects_another_schools_class(self):
        category = self.create_bulk_optional_fee()

        other_class = SchoolClass.objects.create(
            school=self.other_school,
            name="Primary 1",
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class, other_class],
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
            ).count(),
            0,
        )
        
    def test_individual_optional_assignment_does_not_block_bulk_class_assignment(self):
        category = self.create_bulk_optional_fee()

        FeeAssignment.objects.create(
            fee_category=category,
            term=self.term,
            student=self.student,
            amount=Decimal("1000.00"),
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class],
        )

        self.assertRedirects(
            response,
            reverse("fee_assignment_list"),
        )

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
                school_class=self.school_class,
                department__isnull=True,
                student__isnull=True,
            ).count(),
            1,
        )
        
    def test_department_optional_assignment_does_not_block_bulk_class_assignment(self):
        category = self.create_bulk_optional_fee()

        department = Department.objects.create(
            school=self.school,
            name="Science",
        )

        FeeAssignment.objects.create(
            fee_category=category,
            term=self.term,
            school_class=self.school_class,
            department=department,
            amount=Decimal("1500.00"),
        )

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class],
        )

        self.assertRedirects(
            response,
            reverse("fee_assignment_list"),
        )

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
                school_class=self.school_class,
                department__isnull=True,
                student__isnull=True,
            ).count(),
            1,
        )

        self.assertEqual(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
                department=department,
            ).count(),
            1,
        )
        
    
    def test_different_optional_category_does_not_block_bulk_assignment(self):
        FeeCategory.objects.create(
            school=self.school,
            name="Another Optional Fee",
            category_type="OPTIONAL",
        )

        other_category = FeeCategory.objects.get(
            school=self.school,
            name="Another Optional Fee",
        )

        FeeAssignment.objects.create(
            fee_category=other_category,
            term=self.term,
            school_class=self.school_class,
            amount=Decimal("1500.00"),
        )

        category = self.create_bulk_optional_fee()

        response = self.post_bulk_optional_fee(
            category,
            [self.school_class],
        )

        self.assertRedirects(
            response,
            reverse("fee_assignment_list"),
        )

        self.assertTrue(
            FeeAssignment.objects.filter(
                fee_category=category,
                term=self.term,
                school_class=self.school_class,
                department__isnull=True,
                student__isnull=True,
            ).exists()
        )