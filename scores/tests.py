from django.test import TestCase
from django.urls import reverse
from students.models import Student, Department
from .services import (
    get_students_for_allocation,
    get_principal_remark,
)
from django.http import HttpResponse
from .models import Score, ReportCardExtra
from academics.models import SchoolSettings
from datetime import date
from unittest.mock import patch
from activitylog.models import ActivityLog

from accounts.models import User
from schools.models import (
    School,
    SchoolRole,
    Permission,
    Feature,
    SubscriptionPackage,
    SchoolSubscription,
)

from django.template.loader import render_to_string
from types import SimpleNamespace

from django.utils import timezone
from academics.models import AcademicSession, Term
from students.models import SchoolClass
from teachers.models import Teacher
from subjects.models import Subject, ClassSubject
from allocations.models import SubjectAllocation
from accounts.permissions import can_edit_allocation

class PrincipalRemarkTests(TestCase):

    def test_principal_remark_percentage_boundaries(self):
        test_cases = [
            (
                0,
                "This is not your best result. Work harder for a better result next term.",
            ),
            (
                49.9,
                "This is not your best result. Work harder for a better result next term.",
            ),
            (
                50,
                "An average result. You need to improve on your performance.",
            ),
            (
                59.9,
                "An average result. You need to improve on your performance.",
            ),
            (
                60,
                "A satisfactory result. You still need to work hard.",
            ),
            (
                69.9,
                "A satisfactory result. You still need to work hard.",
            ),
            (
                70,
                "An excellent result. Keep it up.",
            ),
            (
                100,
                "An excellent result. Keep it up.",
            ),
        ]

        for percentage, expected_remark in test_cases:
            with self.subTest(percentage=percentage):
                self.assertEqual(
                    get_principal_remark(percentage),
                    expected_remark,
                )

    def test_generated_remark_updates_when_percentage_band_changes(self):
        previous_remark = get_principal_remark(45)

        updated_remark = get_principal_remark(
            65,
            previous_remark,
        )

        self.assertEqual(
            updated_remark,
            "A satisfactory result. You still need to work hard.",
        )

    def test_generated_remark_updates_across_all_bands(self):
        previous_remark = ""

        percentages = [45, 55, 65, 75]

        expected_remarks = [
            "This is not your best result. Work harder for a better result next term.",
            "An average result. You need to improve on your performance.",
            "A satisfactory result. You still need to work hard.",
            "An excellent result. Keep it up.",
        ]

        for percentage, expected_remark in zip(
            percentages,
            expected_remarks,
        ):
            with self.subTest(percentage=percentage):
                previous_remark = get_principal_remark(
                    percentage,
                    previous_remark,
                )

                self.assertEqual(
                    previous_remark,
                    expected_remark,
                )

    def test_manually_customised_remark_is_preserved(self):
        custom_remark = (
            "Paul has demonstrated excellent leadership "
            "and consistent academic improvement."
        )

        result = get_principal_remark(
            35,
            custom_remark,
        )

        self.assertEqual(result, custom_remark)


class ScorePermissionTestMixin:

    def create_school(self, name, code):
        return School.objects.create(
            name=name,
            code=code,
        )

    def create_user(
        self,
        school,
        username,
        role=User.Role.TEACHER,
    ):
        return User.objects.create_user(
            username=username,
            password="TestPassword123!",
            first_name="Test",
            last_name=username,
            school=school,
            role=role,
        )

    def create_teacher(self, school, username, staff_id):
        user = self.create_user(
            school=school,
            username=username,
        )

        return Teacher.objects.create(
            user=user,
            staff_id=staff_id,
        )

    def create_class(self, school, name):
        return SchoolClass.objects.create(
            school=school,
            name=name,
            section=SchoolClass.Section.PRIMARY,
        )

    def create_subject(self, school, name, code):
        return Subject.objects.create(
            school=school,
            name=name,
            code=code,
        )

    def create_term(self, school):
        session = AcademicSession.objects.create(
            school=school,
            name="2026/2027",
            is_current=True,
        )

        return Term.objects.create(
            session=session,
            name=Term.TermName.FIRST,
            is_current=True,
        )


class ScorePermissionTests(ScorePermissionTestMixin, TestCase):

    def setUp(self):
        self.school1 = self.create_school(
            "School One",
            "SCORE001",
        )

        SchoolSettings.objects.create(
            school=self.school1,
            school_name="School One",
        )

        self.school2 = self.create_school(
            "School Two",
            "SCORE002",
        )

        self.package = SubscriptionPackage.objects.get(
            name=SubscriptionPackage.PackageType.BASIC,
        )

        self.advanced_reporting_feature, _ = Feature.objects.get_or_create(
            code="ADVANCED_REPORTING",
            defaults={
                "name": "Advanced Reporting",
                "description": "Advanced report generation and exports.",
                "is_active": True,
            },
        )

        # Keep the default fixture without this entitlement.
        self.package.features.remove(self.advanced_reporting_feature)

        SchoolSubscription.objects.create(
            school=self.school1,
            package=self.package,
            start_date=timezone.now().date(),
        )

        self.view_permission = Permission.objects.create(
            code="scores.view",
            name="View Scores",
            module="Scores",
        )

        self.enter_permission = Permission.objects.create(
            code="scores.enter",
            name="Enter Scores",
            module="Scores",
        )

        self.submit_permission = Permission.objects.create(
            code="scores.submit",
            name="Submit Scores",
            module="Scores",
        )

        self.review_permission = Permission.objects.create(
            code="scores.review",
            name="Review Scores",
            module="Scores",
        )

        self.approve_permission = Permission.objects.create(
            code="scores.approve",
            name="Approve Results",
            module="Scores",
        )

        self.publish_permission = Permission.objects.create(
            code="scores.publish",
            name="Publish Results",
            module="Scores",
        )

        self.role = SchoolRole.objects.create(
            school=self.school1,
            name="Scores Manager",
        )

        self.user = self.create_user(
            self.school1,
            "scoreuser",
            User.Role.ADMIN,
        )

        self.user.school_role = self.role
        self.user.save(update_fields=["school_role"])

        self.teacher1 = self.create_teacher(
            self.school1,
            "scoreteacher1",
            "SCORE-T001",
        )

        self.class1 = self.create_class(
            self.school1,
            "Primary 1",
        )

        self.subject1 = self.create_subject(
            self.school1,
            "Mathematics",
            "SCORE-M001",
        )

        self.term1 = self.create_term(
            self.school1,
        )

        self.allocation = SubjectAllocation.objects.create(
            teacher=self.teacher1,
            subject=self.subject1,
            school_class=self.class1,
            term=self.term1,
        )

    def grant(self, permission):
        self.role.permissions.add(permission)


    def create_selector_allocation(
        self,
        school_class,
        subject,
        teacher,
    ):
        ClassSubject.objects.create(
            school_class=school_class,
            subject=subject,
        )

        return SubjectAllocation.objects.create(
            teacher=teacher,
            subject=subject,
            school_class=school_class,
            term=self.term1,
        )

    def get_teacher_allocation_ids(self, teacher):
        self.grant(self.view_permission)

        teacher.user.school_role = self.role
        teacher.user.save(update_fields=["school_role"])

        ClassSubject.objects.get_or_create(
            school_class=self.class1,
            subject=self.subject1,
        )

        self.client.force_login(teacher.user)

        response = self.client.get(reverse("select_allocation"))

        self.assertEqual(response.status_code, 200)

        allocation_ids = [
            allocation.id
            for group in response.context["grouped"]
            for allocation in group["allocations"]
        ]

        self.client.logout()

        return allocation_ids

    def test_class_teacher_sees_all_allocations_for_assigned_class(self):
        self.subject1.level = Subject.SubjectLevel.PRIMARY
        self.subject1.save(update_fields=["level"])

        self.teacher1.is_class_teacher = True
        self.teacher1.assigned_class = self.class1
        self.teacher1.save(
            update_fields=["is_class_teacher", "assigned_class"]
        )

        # Another teacher's allocation in the assigned class.
        other_teacher = self.create_teacher(
            self.school1,
            "classonlyother",
            "SCORE-T002",
        )

        subject2 = self.create_subject(
            self.school1,
            "English",
            "SCORE-E001",
        )
        subject2.level = Subject.SubjectLevel.PRIMARY
        subject2.save(update_fields=["level"])

        class_allocation = self.create_selector_allocation(
            self.class1,
            subject2,
            other_teacher,
        )

        # An allocation outside the assigned class belonging
        # to another teacher must not appear.
        class2 = self.create_class(self.school1, "Primary 2")

        outside_allocation = self.create_selector_allocation(
            class2,
            subject2,
            other_teacher,
        )

        allocation_ids = self.get_teacher_allocation_ids(self.teacher1)

        self.assertCountEqual(
            allocation_ids,
            [self.allocation.id, class_allocation.id],
        )
        self.assertNotIn(outside_allocation.id, allocation_ids)

    def test_subject_teacher_sees_own_allocations_across_classes(self):
        self.subject1.level = Subject.SubjectLevel.PRIMARY
        self.subject1.save(update_fields=["level"])

        class2 = self.create_class(self.school1, "Primary 2")

        subject2 = self.create_subject(
            self.school1,
            "English",
            "SCORE-E002",
        )
        subject2.level = Subject.SubjectLevel.PRIMARY
        subject2.save(update_fields=["level"])

        own_allocation = self.create_selector_allocation(
            class2,
            subject2,
            self.teacher1,
        )

        other_teacher = self.create_teacher(
            self.school1,
            "subjectonlyother",
            "SCORE-T003",
        )

        other_allocation = self.create_selector_allocation(
            self.class1,
            subject2,
            other_teacher,
        )

        allocation_ids = self.get_teacher_allocation_ids(self.teacher1)

        self.assertCountEqual(
            allocation_ids,
            [self.allocation.id, own_allocation.id],
        )
        self.assertNotIn(other_allocation.id, allocation_ids)

    def test_dual_role_teacher_sees_class_and_subject_allocations_once(self):
        self.subject1.level = Subject.SubjectLevel.PRIMARY
        self.subject1.save(update_fields=["level"])

        self.teacher1.is_class_teacher = True
        self.teacher1.assigned_class = self.class1
        self.teacher1.save(
            update_fields=["is_class_teacher", "assigned_class"]
        )

        other_teacher = self.create_teacher(
            self.school1,
            "dualroleother",
            "SCORE-T004",
        )

        subject2 = self.create_subject(
            self.school1,
            "English",
            "SCORE-E003",
        )
        subject2.level = Subject.SubjectLevel.PRIMARY
        subject2.save(update_fields=["level"])

        class_allocation = self.create_selector_allocation(
            self.class1,
            subject2,
            other_teacher,
        )

        class2 = self.create_class(self.school1, "Primary 2")

        subject_allocation = self.create_selector_allocation(
            class2,
            subject2,
            self.teacher1,
        )

        allocation_ids = self.get_teacher_allocation_ids(self.teacher1)

        expected_ids = [
            self.allocation.id,
            class_allocation.id,
            subject_allocation.id,
        ]

        self.assertCountEqual(allocation_ids, expected_ids)
        self.assertEqual(len(allocation_ids), len(set(allocation_ids)))

    def test_scores_view_permission_allows_select_allocation(self):
        self.grant(self.view_permission)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse("select_allocation")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_allocation_selector_uses_actual_academic_chronology(self):
        self.grant(self.view_permission)
        self.client.force_login(self.user)

        # Session names deliberately conflict with their actual dates.
        earlier_session = AcademicSession.objects.create(
            school=self.school1,
            name="2028/2029",
        )

        later_session = AcademicSession.objects.create(
            school=self.school1,
            name="2024/2025",
        )

        earlier_term = Term.objects.create(
            session=earlier_session,
            name=Term.TermName.SECOND,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 3, 31),
        )

        later_term = Term.objects.create(
            session=later_session,
            name=Term.TermName.FIRST,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 3, 31),
        )

        # Create a term belonging to another school.
        foreign_session = AcademicSession.objects.create(
            school=self.school2,
            name="2023/2024",
        )

        foreign_term = Term.objects.create(
            session=foreign_session,
            name=Term.TermName.FIRST,
            start_date=date(2023, 1, 1),
            end_date=date(2023, 3, 31),
        )

        response = self.client.get(
            reverse("select_allocation")
        )

        self.assertEqual(response.status_code, 200)

        # Terms should follow actual dates, with undated legacy
        # terms placed after completely dated terms.
        self.assertEqual(
            list(response.context["terms"]),
            [earlier_term, later_term, self.term1],
        )

        # Sessions should follow their earliest complete term dates.
        self.assertEqual(
            list(response.context["sessions"]),
            [
                earlier_session,
                later_session,
                self.term1.session,
            ],
        )

        # Another school's term must never appear.
        self.assertNotIn(
            foreign_term,
            response.context["terms"],
        )

    def test_management_can_return_reviewed_allocation_for_correction(self):
        self.grant(self.approve_permission)

        student_user = self.create_user(
            self.school1,
            "returnteststudent",
            User.Role.STUDENT,
        )

        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="RETURN001",
        )

        score = Score.objects.create(
            student=student,
            subject=self.subject1,
            term=self.term1,
            ca_score=30,
            exam_score=50,
            recorded_by=self.teacher1,
        )

        self.allocation.status = SubjectAllocation.Status.REVIEWED
        self.allocation.class_teacher_comment = "Please review these scores."
        self.allocation.save(
            update_fields=["status", "class_teacher_comment"]
        )

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        score.refresh_from_db()

        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.DRAFT,
        )
        self.assertEqual(
            self.allocation.class_teacher_comment,
            "Please review these scores.",
        )
        self.assertEqual(score.ca_score, 30)
        self.assertEqual(score.exam_score, 50)


    def test_return_allocation_denied_without_approval_permission(self):
        self.allocation.status = SubjectAllocation.Status.REVIEWED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_return_allocation_denies_cross_school_access(self):
        self.grant(self.approve_permission)

        teacher2 = self.create_teacher(
            self.school2,
            "returnteacher2",
            "RETURN-T002",
        )
        class2 = self.create_class(self.school2, "Primary 1")
        subject2 = self.create_subject(
            self.school2,
            "Mathematics",
            "RETURN-M002",
        )
        term2 = self.create_term(self.school2)

        other_allocation = SubjectAllocation.objects.create(
            teacher=teacher2,
            subject=subject2,
            school_class=class2,
            term=term2,
            status=SubjectAllocation.Status.REVIEWED,
        )

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": other_allocation.id},
            )
        )

        self.assertEqual(response.status_code, 404)


    def test_return_allocation_rejects_unreviewed_allocation(self):
        self.grant(self.approve_permission)

        self.allocation.status = SubjectAllocation.Status.DRAFT
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.DRAFT,
        )

    def test_scores_view_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("select_allocation")
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_teacher_cannot_return_allocation_even_with_approval_permission(self):
        self.grant(self.approve_permission)

        teacher_user = self.teacher1.user
        teacher_user.school_role = self.role
        teacher_user.save(update_fields=["school_role"])

        self.allocation.status = SubjectAllocation.Status.REVIEWED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(teacher_user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.REVIEWED,
        )

    def test_scores_enter_permission_allows_enter_scores(self):
        self.grant(self.enter_permission)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "enter_scores",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_scores_enter_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "enter_scores",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )


    def test_management_can_edit_draft_allocation_with_enter_permission(self):
        self.grant(self.enter_permission)

        self.assertTrue(
            can_edit_allocation(self.user, self.allocation)
        )

    def test_management_cannot_edit_without_enter_permission(self):
        self.assertFalse(
            can_edit_allocation(self.user, self.allocation)
        )

    def test_management_cannot_edit_non_draft_allocations(self):
        self.grant(self.enter_permission)

        restricted_statuses = [
            SubjectAllocation.Status.SUBMITTED,
            SubjectAllocation.Status.REVIEWED,
            SubjectAllocation.Status.APPROVED,
            SubjectAllocation.Status.PUBLISHED,
        ]

        for status in restricted_statuses:
            with self.subTest(status=status):
                self.allocation.status = status

                self.assertFalse(
                    can_edit_allocation(self.user, self.allocation)
                )

    def test_management_cannot_edit_another_schools_allocation(self):
        self.grant(self.enter_permission)

        teacher2 = self.create_teacher(
            self.school2,
            "scoreteacher2",
            "SCORE-T002",
        )

        class2 = self.create_class(
            self.school2,
            "Primary 1",
        )

        subject2 = self.create_subject(
            self.school2,
            "Mathematics",
            "SCORE-M002",
        )

        term2 = self.create_term(self.school2)

        other_allocation = SubjectAllocation.objects.create(
            teacher=teacher2,
            subject=subject2,
            school_class=class2,
            term=term2,
        )

        self.assertFalse(
            can_edit_allocation(self.user, other_allocation)
        )

    def test_scores_submit_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "submit_allocation",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )


    def test_management_can_post_and_save_scores_for_draft_allocation(self):
        self.grant(self.enter_permission)

        from subjects.models import ClassSubject

        student_user = self.create_user(
            self.school1,
            "management_entry_student",
            User.Role.STUDENT,
        )

        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="MGMT-ENTRY-001",
        )

        # Mathematics must be a Primary subject for Primary 1.
        self.subject1.level = Subject.SubjectLevel.PRIMARY
        self.subject1.save(update_fields=["level"])

        # Assign Mathematics to the student's class.
        ClassSubject.objects.create(
            school_class=self.class1,
            subject=self.subject1,
        )

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "enter_scores",
                kwargs={"allocation_id": self.allocation.id},
            ),
            {
                f"ca_{student.id}": "32",
                f"exam_{student.id}": "55",
            },
        )

        self.assertEqual(response.status_code, 302)

        score = Score.objects.get(
            student=student,
            subject=self.subject1,
            term=self.term1,
        )

        self.assertEqual(score.ca_score, 32)
        self.assertEqual(score.exam_score, 55)
        self.assertEqual(score.recorded_by, self.teacher1)

        creation_log = ActivityLog.objects.filter(
            user=self.user,
            description__contains="entered scores",
        ).latest("created_at")

        self.assertIn(str(student), creation_log.description)

        # Update the existing scores.
        update_response = self.client.post(
            reverse(
                "enter_scores",
                kwargs={"allocation_id": self.allocation.id},
            ),
            {
                f"ca_{student.id}": "35",
                f"exam_{student.id}": "58",
            },
        )

        self.assertEqual(update_response.status_code, 302)

        score.refresh_from_db()

        self.assertEqual(score.ca_score, 35)
        self.assertEqual(score.exam_score, 58)

        update_log = ActivityLog.objects.filter(
            user=self.user,
            description__contains="updated scores",
        ).latest("created_at")

        self.assertIn(str(student), update_log.description)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.DRAFT,
        )

    def test_scores_review_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "review_allocation",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_scores_approve_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "approve_allocation",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_scores_publish_permission_denies_without_permission(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "publish_allocation",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            403,
        )



    def test_inactive_class_excluded_from_score_allocation_selection(self):
        self.grant(self.view_permission)

        inactive_class = SchoolClass.objects.create(
            school=self.school1,
            name="Primary 2",
            section=SchoolClass.Section.PRIMARY,
            is_active=False,
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse("select_allocation")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            self.class1.name,
        )

        self.assertNotContains(
            response,
            inactive_class.name,
        )


    def test_inactive_class_cannot_access_enter_scores(self):
        self.grant(self.enter_permission)

        inactive_class = SchoolClass.objects.create(
            school=self.school1,
            name="Primary 2",
            section=SchoolClass.Section.PRIMARY,
            is_active=False,
        )

        inactive_allocation = SubjectAllocation.objects.create(
            teacher=self.teacher1,
            subject=self.subject1,
            school_class=inactive_class,
            term=self.term1,
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "enter_scores",
                kwargs={
                    "allocation_id": inactive_allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            404,
        )


    def test_active_class_can_access_enter_scores(self):
        self.grant(self.enter_permission)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "enter_scores",
                kwargs={
                    "allocation_id": self.allocation.id,
                },
            )
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_scores_are_preserved_when_class_is_deactivated(self):
        """Deactivating a class must not delete its existing scores."""
        student_user = self.create_user(
            self.school1,
            "historicalstudent",
            User.Role.STUDENT,
        )

        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="HIST001",
        )

        score = Score.objects.create(
            student=student,
            subject=self.subject1,
            term=self.term1,
            ca_score=30,
            exam_score=50,
            recorded_by=self.teacher1,
        )

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        score.refresh_from_db()

        self.assertEqual(score.ca_score, 30)
        self.assertEqual(score.exam_score, 50)
        self.assertEqual(score.student_id, student.id)
        self.assertEqual(score.subject_id, self.subject1.id)
        self.assertEqual(score.term_id, self.term1.id)


    def test_historical_class_results_remain_accessible_for_inactive_class(self):
        """Historical results should remain reportable after class deactivation."""
        self.grant(self.view_permission)

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        self.client.force_login(self.user)

        response = self.client.get(
            reverse("class_results"),
            {"class_id": self.class1.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.class1.name)


    def test_student_report_card_remains_accessible_after_class_deactivation(self):
            """A student's historical report card must remain accessible."""
            student_user = self.create_user(
                self.school1,
                "reportstudent",
                User.Role.STUDENT,
            )

            student = Student.objects.create(
                user=student_user,
                school_class=self.class1,
                admission_number="REPORT001",
            )

            self.class1.is_active = False
            self.class1.save(update_fields=["is_active"])

            self.client.force_login(self.user)

            response = self.client.get(
                reverse(
                    "report_card",
                    kwargs={
                        "student_id": student.id,
                        "term_id": self.term1.id,
                    },
                )
            )

            self.assertEqual(response.status_code, 200)

    def test_student_report_term_selector_uses_actual_academic_chronology(self):
        student_user = self.create_user(
            self.school1,
            "chronologystudent",
            User.Role.STUDENT,
        )

        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="CHRON001",
        )

        # Session names deliberately conflict with actual dates.
        earlier_session = AcademicSession.objects.create(
            school=self.school1,
            name="2028/2029",
        )

        later_session = AcademicSession.objects.create(
            school=self.school1,
            name="2024/2025",
        )

        earlier_term = Term.objects.create(
            session=earlier_session,
            name=Term.TermName.SECOND,
            start_date=date(2024, 1, 1),
            end_date=date(2024, 3, 31),
        )

        later_term = Term.objects.create(
            session=later_session,
            name=Term.TermName.FIRST,
            start_date=date(2025, 1, 1),
            end_date=date(2025, 3, 31),
        )

        foreign_session = AcademicSession.objects.create(
            school=self.school2,
            name="2023/2024",
        )

        foreign_term = Term.objects.create(
            session=foreign_session,
            name=Term.TermName.FIRST,
            start_date=date(2023, 1, 1),
            end_date=date(2023, 3, 31),
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "select_report_term",
                kwargs={"student_id": student.id},
            )
        )

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            list(response.context["terms"]),
            [earlier_term, later_term, self.term1],
        )

        self.assertNotIn(
            foreign_term,
            response.context["terms"],
        )

    def test_inactive_class_allows_existing_allocation_submission(self):
        """An existing allocation can still be submitted after class deactivation."""
        self.grant(self.submit_permission)

        self.allocation.status = SubjectAllocation.Status.DRAFT
        self.allocation.save(update_fields=["status"])

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "submit_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.SUBMITTED,
        )


    def test_inactive_class_allows_existing_allocation_review(self):
        """A submitted allocation can still be reviewed after class deactivation."""
        self.grant(self.review_permission)

        self.allocation.status = SubjectAllocation.Status.SUBMITTED
        self.allocation.save(update_fields=["status"])

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "review_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.REVIEWED,
        )


    def test_inactive_class_allows_existing_allocation_approval(self):
        """A reviewed allocation can still be approved after class deactivation."""
        self.grant(self.approve_permission)

        self.allocation.status = SubjectAllocation.Status.REVIEWED
        self.allocation.save(update_fields=["status"])

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "approve_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.APPROVED,
        )


    def test_inactive_class_allows_existing_allocation_publication(self):
        """An approved allocation can still be published after class deactivation."""
        self.grant(self.publish_permission)

        self.allocation.status = SubjectAllocation.Status.APPROVED
        self.allocation.save(update_fields=["status"])

        self.class1.is_active = False
        self.class1.save(update_fields=["is_active"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "publish_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.PUBLISHED,
        )

    @patch("scores.views.HTML")
    @patch("scores.views.get_template")
    @patch("scores.views.services.build_report_card_context")
    @patch("scores.views.services.check_report_card_access")
    def test_bulk_report_cards_pdf_includes_all_active_students(
        self,
        mock_check_access,
        mock_build_context,
        mock_get_template,
        mock_html,
    ):
        self.grant(self.view_permission)
        self.package.features.add(self.advanced_reporting_feature)

        student_users = [
            self.create_user(
                self.school1,
                "bulk_student_one",
                User.Role.STUDENT,
            ),
            self.create_user(
                self.school1,
                "bulk_student_two",
                User.Role.STUDENT,
            ),
        ]

        students = [
            Student.objects.create(
                user=student_users[0],
                school_class=self.class1,
                admission_number="BULK001",
            ),
            Student.objects.create(
                user=student_users[1],
                school_class=self.class1,
                admission_number="BULK002",
            ),
        ]

        custom_principal_remark = "A manually customised principal remark."

        ReportCardExtra.objects.create(
            student=students[0],
            term=self.term1,
            principal_remark=custom_principal_remark,
        )

        # This student must not appear in the combined PDF.
        inactive_user = self.create_user(
            self.school1,
            "bulk_inactive_student",
            User.Role.STUDENT,
        )

        Student.objects.create(
            user=inactive_user,
            school_class=self.class1,
            admission_number="BULK003",
            is_active=False,
        )

        mock_build_context.return_value = {
            "overall_percentage": 65,
        }

        mock_template = mock_get_template.return_value
        mock_template.render.return_value = "<html>Combined reports</html>"

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn(
            f'class_{self.class1.id}_term_{self.term1.id}_report_cards.pdf',
            response["Content-Disposition"],
        )

        mock_check_access.assert_any_call(
            self.user,
            students[0],
            self.term1,
        )
        mock_check_access.assert_any_call(
            self.user,
            students[1],
            self.term1,
        )

        self.assertEqual(mock_build_context.call_count, 2)

        rendered_context = mock_template.render.call_args.args[0]

        report_students = [
            report["student"]
            for report in rendered_context["reports"]
        ]

        self.assertEqual(
            {student.id for student in report_students},
            {student.id for student in students},
        )

        reports_by_student_id = {
            report["student"].id: report
            for report in rendered_context["reports"]
        }

        self.assertEqual(
            reports_by_student_id[students[0].id]["principal_remark"],
            custom_principal_remark,
        )

        self.assertEqual(
            reports_by_student_id[students[1].id]["principal_remark"],
            "A satisfactory result. You still need to work hard.",
        )

        self.assertTrue(rendered_context["bulk_mode"])
        mock_html.return_value.write_pdf.assert_called_once()

    def test_bulk_report_cards_pdf_requires_scores_view_permission(self):
        self.package.features.add(self.advanced_reporting_feature)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 403)


    def test_bulk_report_cards_pdf_requires_advanced_reporting_feature(self):
        self.grant(self.view_permission)

        # ADVANCED_REPORTING remains disabled in the default fixture.
        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_bulk_report_cards_pdf_rejects_foreign_school_class_and_term(self):
        self.grant(self.view_permission)
        self.package.features.add(self.advanced_reporting_feature)

        foreign_class = self.create_class(
            self.school2,
            "Primary 1",
        )
        foreign_term = self.create_term(self.school2)

        self.client.force_login(self.user)

        # A class belonging to another school must not be accessible.
        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": foreign_class.id,
                    "term_id": self.term1.id,
                },
            )
        )
        self.assertEqual(response.status_code, 404)

        # A term belonging to another school must not be accessible.
        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": foreign_term.id,
                },
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_bulk_report_cards_pdf_restricts_class_teacher_to_assigned_class(self):
        self.grant(self.view_permission)
        self.package.features.add(self.advanced_reporting_feature)

        other_class = self.create_class(
            self.school1,
            "Primary 2",
        )

        self.teacher1.is_class_teacher = True
        self.teacher1.assigned_class = other_class
        self.teacher1.save(
            update_fields=["is_class_teacher", "assigned_class"]
        )

        self.teacher1.user.school_role = self.role
        self.teacher1.user.save(update_fields=["school_role"])

        self.client.force_login(self.teacher1.user)

        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 403)

    def test_bulk_report_cards_pdf_redirects_when_class_has_no_active_students(self):
        self.grant(self.view_permission)
        self.package.features.add(self.advanced_reporting_feature)

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            (
                f"{reverse('class_results')}?"
                f"class={self.class1.id}"
                f"&session={self.term1.session_id}"
                f"&term={self.term1.id}"
            ),
        )

    def test_class_results_shows_bulk_report_button_without_scores(self):
        self.grant(self.view_permission)

        student_user = self.create_user(
            self.school1,
            "bulkbuttonstudent",
            User.Role.STUDENT,
        )

        Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="BUTTON001",
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse("class_results"),
            {
                "class": self.class1.id,
                "session": self.term1.session_id,
                "term": self.term1.id,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["active_student_count"], 1)

        self.assertContains(
            response,
            f"Download All Report Cards (1)",
        )

        self.assertContains(
            response,
            reverse(
                "class_report_cards_pdf",
                kwargs={
                    "class_id": self.class1.id,
                    "term_id": self.term1.id,
                },
            ),
        )


    def test_staff_report_card_preserves_filtered_class_results_return_url(self):
        self.grant(self.view_permission)

        student_user = self.create_user(
            self.school1,
            "staffreturnstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="STAFFRETURN001",
        )

        self.client.force_login(self.user)

        return_url = (
            f"{reverse('class_results')}"
            f"?class={self.class1.id}"
            f"&session={self.term1.session_id}"
            f"&term={self.term1.id}"
        )

        response = self.client.get(
            reverse(
                "report_card",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {"next": return_url},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["return_url"], return_url)

    def test_student_report_card_defaults_back_to_own_term_selection(self):
        student_user = self.create_user(
            self.school1,
            "studentreturn",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="STUDENTRETURN001",
        )

        self.allocation.status = SubjectAllocation.Status.PUBLISHED
        self.allocation.save(update_fields=["status"])
        
        self.term1.is_published = True
        self.term1.save(update_fields=["is_published"])

        self.client.force_login(student_user)

        response = self.client.get(
            reverse(
                "report_card",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            )
        )

        expected_return_url = reverse(
            "select_report_term",
            kwargs={"student_id": student.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["return_url"],
            expected_return_url,
        )

    def test_report_card_rejects_external_return_url(self):
        self.grant(self.view_permission)

        student_user = self.create_user(
            self.school1,
            "externalreturnstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="EXTERNALRETURN001",
        )

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "report_card",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {"next": "https://example.com/"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["return_url"],
            reverse("class_results"),
        )

    def test_edit_report_extra_preserves_return_url_after_saving(self):
        self.grant(self.view_permission)

        teacher_remark_permission = Permission.objects.create(
            code="reports.teacher_remark",
            name="Edit Teacher Remark",
            module="Reports",
        )
        self.grant(teacher_remark_permission)

        student_user = self.create_user(
            self.school1,
            "editreturnstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="EDITRETURN001",
        )

        self.client.force_login(self.user)

        return_url = (
            f"{reverse('class_results')}"
            f"?class={self.class1.id}"
            f"&session={self.term1.session_id}"
            f"&term={self.term1.id}"
        )

        response = self.client.post(
            reverse(
                "edit_report_extra",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {
                "next": return_url,
                "teacher_remark": "Making good progress.",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            f"next={return_url.replace('/', '%2F').replace('?', '%3F').replace('&', '%26').replace('=', '%3D')}",
            response.url,
        )
        
    def test_edit_report_extra_cannot_change_principal_remark_without_permission(self):
        self.grant(self.view_permission)

        teacher_remark_permission = Permission.objects.create(
            code="reports.teacher_remark",
            name="Edit Teacher Remark",
            module="Reports",
        )
        self.grant(teacher_remark_permission)

        student_user = self.create_user(
            self.school1,
            "principalpermissionstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="PRINCPERM001",    
        )

        existing_principal_remark = "Previously saved principal remark."

        extra = ReportCardExtra.objects.create(
            student=student,
            term=self.term1,
            principal_remark=existing_principal_remark,
        )

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "edit_report_extra",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {
                "teacher_remark": "Making good progress.",
                "principal_remark": "Unauthorised replacement.",
            },
        )

        self.assertEqual(response.status_code, 302)

        extra.refresh_from_db()

        self.assertEqual(
            extra.principal_remark,
            existing_principal_remark,
        )
        self.assertEqual(
            extra.teacher_remark,
            "Making good progress.",
        )

    def test_edit_teacher_remark_preserves_return_url_after_saving(self):
        self.grant(self.view_permission)

        teacher_remark_permission = Permission.objects.create(
            code="reports.teacher_remark",
            name="Edit Teacher Remark",
            module="Reports",
        )
        self.grant(teacher_remark_permission)

        student_user = self.create_user(
            self.school1,
            "teacherremarkstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="TEACHERREMARK001",
        )

        self.client.force_login(self.user)

        return_url = (
            f"{reverse('class_results')}"
            f"?class={self.class1.id}"
            f"&session={self.term1.session_id}"
            f"&term={self.term1.id}"
        )

        response = self.client.post(
            reverse(
                "edit_teacher_remark",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {
                "next": return_url,
                "teacher_remark": "Excellent effort.",
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertIn(
            f"next={return_url.replace('/', '%2F').replace('?', '%3F').replace('&', '%26').replace('=', '%3D')}",
            response.url,
        )

    def test_management_can_return_submitted_allocation_for_correction(self):
        self.grant(self.review_permission)

        self.allocation.status = SubjectAllocation.Status.SUBMITTED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.DRAFT,
        )

    def test_management_can_return_approved_allocation_for_correction(self):
        self.grant(self.publish_permission)

        self.allocation.status = SubjectAllocation.Status.APPROVED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 302)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.DRAFT,
        )

    def test_return_allocation_rejects_published_allocation(self):
        self.grant(self.review_permission)
        self.grant(self.approve_permission)
        self.grant(self.publish_permission)

        self.allocation.status = SubjectAllocation.Status.PUBLISHED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.PUBLISHED,
        )

    def test_return_allocation_rejects_permission_from_wrong_stage(self):
        self.grant(self.approve_permission)

        self.allocation.status = SubjectAllocation.Status.SUBMITTED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.SUBMITTED,
        )

    def test_teacher_cannot_return_submitted_allocation_even_with_review_permission(self):
        self.grant(self.review_permission)

        teacher_user = self.teacher1.user
        teacher_user.school_role = self.role
        teacher_user.save(update_fields=["school_role"])

        self.allocation.status = SubjectAllocation.Status.SUBMITTED
        self.allocation.save(update_fields=["status"])

        self.client.force_login(teacher_user)

        response = self.client.post(
            reverse(
                "return_allocation",
                kwargs={"allocation_id": self.allocation.id},
            )
        )

        self.assertEqual(response.status_code, 403)

        self.allocation.refresh_from_db()
        self.assertEqual(
            self.allocation.status,
            SubjectAllocation.Status.SUBMITTED,
        )
        
    @patch("scores.views.render")
    @patch("scores.views.services.build_report_card_context")
    @patch("scores.views.services.check_report_card_access")
    def test_report_card_displays_generated_principal_remark(
        self,
        mock_check_access,
        mock_build_context,
        mock_render,
    ):
        student_user = self.create_user(
            self.school1,
            "principalreportstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="PRINCREPORT001",
        )

        mock_build_context.return_value = {
            "overall_percentage": 65,
        }
        mock_render.return_value = HttpResponse()

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "report_card",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 200)

        rendered_context = mock_render.call_args.args[2]

        self.assertEqual(
            rendered_context["principal_remark"],
            "A satisfactory result. You still need to work hard.",
        )
        
    @patch("scores.views.HTML")
    @patch("scores.views.get_template")
    @patch("scores.views.services.build_report_card_context")
    @patch("scores.views.services.check_report_card_access")
    def test_report_card_pdf_displays_generated_principal_remark(
        self,
        mock_check_access,
        mock_build_context,
        mock_get_template,
        mock_html,
    ):
        self.package.features.add(self.advanced_reporting_feature)

        student_user = self.create_user(
            self.school1,
            "principalpdfstudent",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="PRINCPDF001",
        )

        mock_build_context.return_value = {
            "overall_percentage": 75,
        }

        mock_template = mock_get_template.return_value
        mock_template.render.return_value = "<html>Report card</html>"

        self.client.force_login(self.user)

        response = self.client.get(
            reverse(
                "report_card_pdf",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        mock_get_template.assert_called_once_with(
            "scores/report_card.html",
        )

        rendered_context = mock_template.render.call_args.args[0]

        self.assertEqual(
            rendered_context["principal_remark"],
            "An excellent result. Keep it up.",
        )

        mock_html.return_value.write_pdf.assert_called_once()


    @patch("scores.views.services.build_report_card_context")
    def test_edit_report_extra_updates_previous_generated_principal_remark(
        self,
        mock_build_context,
    ):
        self.grant(self.view_permission)

        principal_remark_permission = Permission.objects.create(
            code="reports.principal_remark",
            name="Edit Principal Remark",
            module="Reports",
        )
        self.grant(principal_remark_permission)

        student_user = self.create_user(
            self.school1,
            "principalupdate_student",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="PRINCIPALUPDATE001",
        )

        previous_remark = (
            "This is not your best result. Work harder for a better result next term."
        )

        extra = ReportCardExtra.objects.create(
            student=student,
            term=self.term1,
            principal_remark=previous_remark,
        )

        mock_build_context.return_value = {
            "overall_percentage": 65,
        }

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "edit_report_extra",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {
                "principal_remark": previous_remark,
            },
        )

        self.assertEqual(response.status_code, 302)

        extra.refresh_from_db()

        self.assertEqual(
            extra.principal_remark,
            "A satisfactory result. You still need to work hard.",
        )
        
    
    @patch("scores.views.services.build_report_card_context")
    def test_edit_report_extra_generates_remark_when_submitted_value_is_blank(
        self,
        mock_build_context,
    ):
        self.grant(self.view_permission)

        principal_remark_permission = Permission.objects.create(
            code="reports.principal_remark",
            name="Edit Principal Remark",
            module="Reports",
        )
        self.grant(principal_remark_permission)

        student_user = self.create_user(
            self.school1,
            "principalblank_student",
            User.Role.STUDENT,
        )
        student = Student.objects.create(
            user=student_user,
            school_class=self.class1,
            admission_number="PRINCIPALBLANK001",
        )

        previous_remark = (
            "This is not your best result. Work harder for a better result next term."
        )

        extra = ReportCardExtra.objects.create(
            student=student,
            term=self.term1,
            principal_remark=previous_remark,
        )

        mock_build_context.return_value = {
            "overall_percentage": 65,
        }

        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "edit_report_extra",
                kwargs={
                    "student_id": student.id,
                    "term_id": self.term1.id,
                },
            ),
            {
                "principal_remark": "",
            },
        )

        self.assertEqual(response.status_code, 302)

        extra.refresh_from_db()

        self.assertEqual(
            extra.principal_remark,
            "A satisfactory result. You still need to work hard.",
        )

class ScoreEntryEligibilityTests(ScorePermissionTestMixin, TestCase):

    def setUp(self):
        self.school = self.create_school(
            "Eligibility Test School",
            "ELIG001",
        )

        self.teacher = self.create_teacher(
            self.school,
            "eligibility_teacher",
            "ELIG-T001",
        )

        self.school_class = self.create_class(
            self.school,
            "Primary 1",
        )

        self.term = self.create_term(self.school)

        self.department_a = Department.objects.create(
            school=self.school,
            name="Department A",
        )

        self.department_b = Department.objects.create(
            school=self.school,
            name="Department B",
        )

        self.student_a = self.create_student(
            "eligibility_student_a",
            "ELIG-ST001",
            department=self.department_a,
        )

        self.student_b = self.create_student(
            "eligibility_student_b",
            "ELIG-ST002",
            department=self.department_b,
        )

        self.student_without_department = self.create_student(
            "eligibility_student_c",
            "ELIG-ST003",
        )

    def create_student(
        self,
        username,
        admission_number,
        department=None,
    ):
        user = self.create_user(
            self.school,
            username,
            User.Role.STUDENT,
        )

        return Student.objects.create(
            user=user,
            school_class=self.school_class,
            department=department,
            admission_number=admission_number,
        )

    def create_primary_subject(
        self,
        name,
        code,
        is_elective=False,
    ):
        return Subject.objects.create(
            school=self.school,
            level=Subject.SubjectLevel.PRIMARY,
            name=name,
            code=code,
            is_elective=is_elective,
        )

    def create_allocation(self, subject):
        return SubjectAllocation.objects.create(
            teacher=self.teacher,
            subject=subject,
            school_class=self.school_class,
            term=self.term,
        )

    def test_compulsory_subject_is_available_to_all_class_students(self):
        subject = self.create_primary_subject(
            "Compulsory English",
            "ELIG-ENG",
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=subject,
        )
        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertSetEqual(
            set(students),
            {
                self.student_a,
                self.student_b,
                self.student_without_department,
            },
        )

    def test_unselected_elective_is_excluded(self):
        subject = self.create_primary_subject(
            "Elective Subject A",
            "ELIG-EA",
            is_elective=True,
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=subject,
        )
        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertFalse(students.exists())

    def test_selected_elective_is_included(self):
        subject = self.create_primary_subject(
            "Elective Subject B",
            "ELIG-EB",
            is_elective=True,
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=subject,
        )
        self.student_a.elective_subjects.add(subject)
        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertSetEqual(
            set(students),
            {self.student_a},
        )

    def test_class_subject_assignment_does_not_restrict_students(self):
        subject = self.create_primary_subject(
            "Department A Subject",
            "ELIG-DA",
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=subject,
        )
        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertSetEqual(
            set(students),
            {
                self.student_a,
                self.student_b,
                self.student_without_department,
            },
        )

    def test_subject_not_assigned_to_class_is_excluded(self):
        subject = self.create_primary_subject(
            "Unassigned Subject",
            "ELIG-UN",
        )
        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertFalse(students.exists())

    def test_inactive_students_are_excluded(self):
        subject = self.create_primary_subject(
            "Active Class Subject",
            "ELIG-ACT",
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=subject,
        )

        self.student_a.is_active = False
        self.student_a.save(update_fields=["is_active"])

        allocation = self.create_allocation(subject)

        students = get_students_for_allocation(allocation)

        self.assertNotIn(self.student_a, students)
        self.assertIn(self.student_b, students)

class ReportCardCalculationTests(ScorePermissionTestMixin, TestCase):
    def setUp(self):
        self.school = self.create_school(
            name="Report Test School",
            code="RPTS",
        )
        self.school_class = self.create_class(
            self.school,
            "Primary 1",
        )

        student_user = self.create_user(
            self.school,
            "report_test_student",
            role=User.Role.STUDENT,
        )
        self.student = Student.objects.create(
            user=student_user,
            school_class=self.school_class,
            admission_number="RPT-001",
        )

        self.teacher = self.create_teacher(
            self.school,
            "report_test_teacher",
            "RPT-T001",
        )

        self.session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

        self.first_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=date(2026, 1, 5),
            end_date=date(2026, 3, 27),
        )

        self.second_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.SECOND,
            start_date=date(2026, 4, 20),
            end_date=date(2026, 7, 10),
        )

        self.parent_subject = Subject.objects.create(
            school=self.school,
            name="Basic Science",
            code="BS",
            level=Subject.SubjectLevel.PRIMARY,
        )

        self.child_one = Subject.objects.create(
            school=self.school,
            name="Basic Science - Biology",
            code="BS-BIO",
            parent=self.parent_subject,
            level=Subject.SubjectLevel.PRIMARY,
        )

        self.child_two = Subject.objects.create(
            school=self.school,
            name="Basic Science - Chemistry",
            code="BS-CHEM",
            parent=self.parent_subject,
            level=Subject.SubjectLevel.PRIMARY,
        )

        self.maths = Subject.objects.create(
            school=self.school,
            name="Mathematics",
            code="MATH",
            level=Subject.SubjectLevel.PRIMARY,
        )

        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=self.child_one,
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=self.child_two,
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=self.maths,
        )
        
        for subject in [
            self.child_one,
            self.child_two,
            self.maths,
        ]:
            self.create_published_allocation(subject, self.first_term)
            self.create_published_allocation(subject, self.second_term)

    def add_score(self, subject, term, ca_score, exam_score):
        return Score.objects.create(
            student=self.student,
            subject=subject,
            term=term,
            ca_score=ca_score,
            exam_score=exam_score,
            recorded_by=self.teacher,
        )

    def test_unassigned_subject_scores_are_excluded_from_report_card(self):
        self.add_score(self.child_one, self.first_term, 10, 40)
        self.add_score(self.child_two, self.first_term, 20, 60)
        self.add_score(self.maths, self.first_term, 20, 60)

        # Remove the Basic Science child-subject assignments.
        ClassSubject.objects.filter(
            school_class=self.school_class,
            subject__in=[self.child_one, self.child_two],
        ).delete()

        # Existing scores remain stored but must not appear.
        from scores.reports import get_report_card_rows

        rows = get_report_card_rows(
            self.student,
            self.first_term,
        )

        self.assertEqual(
            [row["subject_name"] for row in rows],
            ["Mathematics"],
        )

        self.assertTrue(
            Score.objects.filter(
                student=self.student,
                term=self.first_term,
                subject__in=[self.child_one, self.child_two],
            ).exists()
        )

    def test_report_card_combines_child_subjects_into_one_parent_row(self):
        self.add_score(self.child_one, self.first_term, 10, 40)
        self.add_score(self.child_two, self.first_term, 20, 60)

        from scores.reports import get_report_card_rows

        rows = get_report_card_rows(self.student, self.first_term)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["subject_name"], "Basic Science")
        self.assertEqual(rows[0]["ca_score"], 15)
        self.assertEqual(rows[0]["exam_score"], 50)
        self.assertEqual(rows[0]["total_score"], 65)

    def test_cumulative_rows_average_available_term_scores_per_subject(self):
        # Basic Science: two child subjects combined in each term.
        self.add_score(self.child_one, self.first_term, 10, 40)
        self.add_score(self.child_two, self.first_term, 20, 60)
        self.add_score(self.child_one, self.second_term, 20, 50)
        self.add_score(self.child_two, self.second_term, 30, 60)

        # Mathematics has a score only in First Term.
        self.add_score(self.maths, self.first_term, 20, 60)

        from scores.reports import get_cumulative_report_rows

        rows, relevant_terms = get_cumulative_report_rows(
            self.student,
            self.second_term,
        )

        rows_by_name = {
            row["subject_name"]: row
            for row in rows
        }

        self.assertEqual(
            [term.id for term in relevant_terms],
            [self.first_term.id, self.second_term.id],
        )
        self.assertEqual(
            rows_by_name["Basic Science"]["average"],
            72.5,
        )
        self.assertEqual(
            rows_by_name["Mathematics"]["average"],
            80,
        )
        self.assertEqual(
            rows_by_name["Mathematics"]["term_scores"],
            [80, None],
        )
        
    def test_student_can_access_published_term_with_no_published_subjects(self):
        from scores.services import check_report_card_access

        self.second_term.is_published = True
        self.second_term.save(update_fields=["is_published"])

        SubjectAllocation.objects.filter(
            school_class=self.school_class,
            term=self.second_term,
        ).update(status=SubjectAllocation.Status.DRAFT)

        check_report_card_access(
            self.student.user,
            self.student,
            self.second_term,
        )

    def test_student_cannot_access_unpublished_term(self):
        from django.core.exceptions import PermissionDenied
        from scores.services import check_report_card_access

        self.second_term.is_published = False
        self.second_term.save(update_fields=["is_published"])

        with self.assertRaises(PermissionDenied):
            check_report_card_access(
                self.student.user,
                self.student,
                self.second_term,
            )
    
    def create_published_allocation(self, subject, term):
        return SubjectAllocation.objects.create(
            teacher=self.teacher,
            subject=subject,
            school_class=self.school_class,
            term=term,
            status=SubjectAllocation.Status.PUBLISHED,
        )
        
    def test_unpublished_subject_scores_are_excluded_from_report_card(self):
        unpublished_subject = Subject.objects.create(
            school=self.school,
            name="Agricultural Science",
            code="AGR",
            level=Subject.SubjectLevel.PRIMARY,
        )
        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=unpublished_subject,
        )
        SubjectAllocation.objects.create(
            teacher=self.teacher,
            subject=unpublished_subject,
            school_class=self.school_class,
            term=self.first_term,
            status=SubjectAllocation.Status.DRAFT,
        )
        self.add_score(unpublished_subject, self.first_term, 20, 60)

        from scores.reports import get_report_card_rows

        rows = get_report_card_rows(self.student, self.first_term)

        self.assertNotIn(
            "Agricultural Science",
            [row["subject_name"] for row in rows],
        )
        self.assertTrue(
            Score.objects.filter(
                student=self.student,
                subject=unpublished_subject,
                term=self.first_term,
            ).exists()
        )
        
    def test_cumulative_report_excludes_subject_not_published_in_selected_term(self):
        self.add_score(self.maths, self.first_term, 20, 60)

        SubjectAllocation.objects.filter(
            school_class=self.school_class,
            subject=self.maths,
            term=self.second_term,
        ).update(status=SubjectAllocation.Status.DRAFT)

        from scores.reports import get_cumulative_report_rows

        rows, _ = get_cumulative_report_rows(
            self.student,
            self.second_term,
        )

        self.assertNotIn(
            "Mathematics",
            [row["subject_name"] for row in rows],
        )
        
    def test_cumulative_report_ignores_scores_from_unpublished_historical_term(self):
        self.add_score(self.maths, self.first_term, 20, 60)
        self.add_score(self.maths, self.second_term, 20, 60)

        SubjectAllocation.objects.filter(
            school_class=self.school_class,
            subject=self.maths,
            term=self.first_term,
        ).update(status=SubjectAllocation.Status.DRAFT)

        from scores.reports import get_cumulative_report_rows

        rows, _ = get_cumulative_report_rows(
            self.student,
            self.second_term,
        )

        maths_row = next(
            row for row in rows
            if row["subject_name"] == "Mathematics"
        )

        self.assertEqual(maths_row["term_scores"], [None, 80])
        self.assertEqual(maths_row["average"], 80)
        

class ReportCardSignatoryTemplateTests(TestCase):

    def test_signatory_and_principal_remark_for_all_school_sections(self):
        school_settings = SimpleNamespace(
            head_teacher_name="Head Teacher Example",
            head_teacher_signature=None,
            principal_name="Principal Example",
            principal_signature=None,
        )

        extra = SimpleNamespace(
            teacher_remark="Teacher remark remains visible.",
        )

        section_cases = [
            (
                SchoolClass.Section.PRE_PRIMARY,
                "Head Teacher Example",
                "Head Teacher",
                "Principal Example",
            ),
            (
                SchoolClass.Section.PRIMARY,
                "Head Teacher Example",
                "Head Teacher",
                "Principal Example",
            ),
            (
                SchoolClass.Section.JUNIOR_SECONDARY,
                "Principal Example",
                "Principal",
                "Head Teacher Example",
            ),
            (
                SchoolClass.Section.SENIOR_SECONDARY,
                "Principal Example",
                "Principal",
                "Head Teacher Example",
            ),
        ]

        for section, expected_name, expected_title, unexpected_name in section_cases:
            with self.subTest(section=section):
                student = SimpleNamespace(
                    school_class=SimpleNamespace(section=section),
                )

                html = render_to_string(
                    "scores/report/signatures.html",
                    {
                        "student": student,
                        "school_settings": school_settings,
                        "extra": extra,
                        "principal_remark": (
                            "Principal remark remains visible."
                        ),
                    },
                )

                self.assertIn(f"{expected_title}'s Remark:", html)
                self.assertIn(
                    "Principal remark remains visible.",
                    html,
                )
                self.assertIn(
                    "Teacher remark remains visible.",
                    html,
                )
                self.assertIn(expected_name, html)
                self.assertIn(
                    f"<small>{expected_title}</small>",
                    html,
                )
                self.assertNotIn(unexpected_name, html)