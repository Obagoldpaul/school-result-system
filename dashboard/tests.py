from django.test import TestCase
from django.contrib.auth import get_user_model

from django.contrib.messages import get_messages
from django.urls import reverse

from academics.models import AcademicSession, Term
from accounts.models import User
from schools.models import Permission, SchoolRole

from schools.models import School
from students.models import Department, SchoolClass, Student
from subjects.models import ClassSubject, Subject

from .services import get_registered_subjects_for_student

from datetime import timedelta
from unittest.mock import patch

from django.http import HttpResponse
from django.utils import timezone

from schools.models import (
    Feature,
    School,
    SchoolRole,
    Permission,
    SchoolSubscription,
    SubscriptionPackage,
)


User = get_user_model()


class RegisteredSubjectsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = School.objects.create(
            name="Test School",
            code="TST001",
            school_type=School.SchoolType.SECONDARY,
        )

        cls.school_class = SchoolClass.objects.create(
            school=cls.school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        cls.science_department = Department.objects.create(
            school=cls.school,
            name="Science",
        )

        cls.arts_department = Department.objects.create(
            school=cls.school,
            name="Arts",
        )

        cls.science_student = cls.create_student(
            username="science_student",
            admission_number="TST001",
            department=cls.science_department,
        )

        cls.arts_student = cls.create_student(
            username="arts_student",
            admission_number="TST002",
            department=cls.arts_department,
        )

        cls.compulsory_subject = cls.create_subject(
            "English Language", "TST-ENG"
        )
        cls.elective_subject = cls.create_subject(
            "Physics", "TST-PHY", is_elective=True
        )
        cls.science_subject = cls.create_subject(
            "Chemistry", "TST-CHEM"
        )
        cls.arts_subject = cls.create_subject(
            "Literature", "TST-LIT"
        )
        cls.inactive_subject = cls.create_subject(
            "Inactive Subject", "TST-INACT", is_active=False
        )

        ClassSubject.objects.create(
            school_class=cls.school_class,
            subject=cls.compulsory_subject,
        )
        ClassSubject.objects.create(
            school_class=cls.school_class,
            subject=cls.elective_subject,
        )
        ClassSubject.objects.create(
            school_class=cls.school_class,
            subject=cls.science_subject,
        )
        ClassSubject.objects.create(
            school_class=cls.school_class,
            subject=cls.arts_subject,
        )
        ClassSubject.objects.create(
            school_class=cls.school_class,
            subject=cls.inactive_subject,
        )

    @classmethod
    def create_student(cls, username, admission_number, department):
        user = User.objects.create_user(
            username=username,
            password="test-password",
            school=cls.school,
            role=User.Role.STUDENT,
        )
        return Student.objects.create(
            user=user,
            school_class=cls.school_class,
            department=department,
            admission_number=admission_number,
        )

    @classmethod
    def create_subject(
        cls, name, code, is_elective=False, is_active=True
    ):
        return Subject.objects.create(
            name=name,
            code=code,
            school=cls.school,
            level=Subject.SubjectLevel.SECONDARY,
            is_elective=is_elective,
            is_active=is_active,
        )

    def get_subject_ids(self, student):
        return set(
            get_registered_subjects_for_student(
                student, self.school
            ).values_list("id", flat=True)
        )

    def test_compulsory_subject_is_included_automatically(self):
        self.assertIn(
            self.compulsory_subject.id,
            self.get_subject_ids(self.science_student),
        )

    def test_unselected_elective_is_excluded(self):
        self.assertNotIn(
            self.elective_subject.id,
            self.get_subject_ids(self.science_student),
        )

    def test_selected_eligible_elective_is_included(self):
        self.science_student.elective_subjects.add(
            self.elective_subject
        )
        self.assertIn(
            self.elective_subject.id,
            self.get_subject_ids(self.science_student),
        )

    def test_class_subject_assignment_does_not_restrict_students(self):
        science_ids = self.get_subject_ids(self.science_student)
        arts_ids = self.get_subject_ids(self.arts_student)

        self.assertIn(self.science_subject.id, science_ids)
        self.assertIn(self.science_subject.id, arts_ids)
        self.assertIn(self.arts_subject.id, science_ids)
        self.assertIn(self.arts_subject.id, arts_ids)

    def test_inactive_subject_is_excluded(self):
        self.assertNotIn(
            self.inactive_subject.id,
            self.get_subject_ids(self.science_student),
        )

    def test_registered_subject_count_has_no_duplicates(self):
        self.science_student.elective_subjects.add(
            self.elective_subject
        )
        subjects = get_registered_subjects_for_student(
            self.science_student, self.school
        )
        subject_ids = list(subjects.values_list("id", flat=True))

        self.assertEqual(len(subject_ids), len(set(subject_ids)))
        
    
    def test_student_from_another_school_gets_no_subjects(self):
        other_school = School.objects.create(
            name="Other Test School",
            code="TST002",
            school_type=School.SchoolType.SECONDARY,
        )

        other_school_user = User.objects.create_user(
            username="other_school_student",
            password="test-password",
            school=other_school,
            role=User.Role.STUDENT,
        )

        other_school_class = SchoolClass.objects.create(
            school=other_school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        other_school_student = Student.objects.create(
            user=other_school_user,
            school_class=other_school_class,
            admission_number="OTHER001",
        )

        subjects = get_registered_subjects_for_student(
            other_school_student,
            self.school,
        )

        self.assertFalse(subjects.exists())

class CreateTermViewTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Term View Test School",
            code="TERMVIEW-001",
        )

        self.permission = Permission.objects.create(
            code="academics.manage",
            name="Manage Academics",
            module="Academics",
        )

        self.school_role = SchoolRole.objects.create(
            school=self.school,
            name="Principal",
            base_role=SchoolRole.BaseRole.ADMIN,
        )

        self.school_role.permissions.add(self.permission)

        self.user = User.objects.create_user(
            username="term_view_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
            school_role=self.school_role,
        )

        self.client.force_login(self.user)

        self.session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

    def post_term(self, name, start_date, end_date):
        return self.client.post(
            reverse("create_term"),
            {
                "session_id": self.session.id,
                "name": name,
                "start_date": start_date,
                "end_date": end_date,
            },
        )

    def get_messages(self, response):
        return [
            message.message
            for message in get_messages(response.wsgi_request)
        ]

    def test_missing_dates_are_rejected(self):
        response = self.post_term(
            Term.TermName.FIRST,
            "",
            "",
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            Term.objects.filter(session=self.session).exists()
        )
        self.assertTrue(
            any(
                "Both the start date and end date are required."
                in message
                for message in self.get_messages(response)
            )
        )

    def test_invalid_date_order_is_rejected(self):
        response = self.post_term(
            Term.TermName.FIRST,
            "2025-09-01",
            "2025-08-31",
        )

        self.assertFalse(
            Term.objects.filter(session=self.session).exists()
        )
        self.assertTrue(
            any(
                "end date cannot be earlier"
                in message
                for message in self.get_messages(response)
            )
        )

    def test_overlapping_term_dates_are_rejected(self):
        Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        second_session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

        response = self.client.post(
            reverse("create_term"),
            {
                "session_id": second_session.id,
                "name": Term.TermName.FIRST,
                "start_date": "2025-12-01",
                "end_date": "2026-03-30",
            },
        )

        self.assertFalse(
            Term.objects.filter(session=second_session).exists()
        )
        self.assertTrue(
            any(
                "overlap with another academic term"
                in message
                for message in self.get_messages(response)
            )
        )

    def test_valid_term_is_created_successfully(self):
        response = self.post_term(
            Term.TermName.FIRST,
            "2025-09-01",
            "2025-12-15",
        )

        self.assertEqual(response.status_code, 302)

        term = Term.objects.get(
            session=self.session,
            name=Term.TermName.FIRST,
        )

        self.assertEqual(
            str(term.start_date),
            "2025-09-01",
        )
        self.assertEqual(
            str(term.end_date),
            "2025-12-15",
        )
        
class StudentPerformanceViewTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Performance Test School",
            code="PTS001",
            school_type=School.SchoolType.SECONDARY,
        )

        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        self.department = Department.objects.create(
            school=self.school,
            name="Science",
        )

        self.student_user = User.objects.create_user(
            username="performance_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        self.student = Student.objects.create(
            user=self.student_user,
            school_class=self.school_class,
            department=self.department,
            admission_number="PTS-PERF-001",
        )

        self.feature, _ = Feature.objects.get_or_create(
            code="STUDENT_PORTAL",
            defaults={
                "name": "Student Portal",
                "is_active": True,
            },
        )

        self.package, _ = SubscriptionPackage.objects.get_or_create(
            name=SubscriptionPackage.PackageType.BASIC,
        )

        self.package.features.add(self.feature)

        SchoolSubscription.objects.create(
            school=self.school,
            package=self.package,
            start_date=timezone.localdate(),
            is_active=True,
        )

        self.session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

    def test_student_can_access_own_performance_page(self):
        completed_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=timezone.localdate() - timedelta(days=30),
            end_date=timezone.localdate() - timedelta(days=10),
        )

        self.client.force_login(self.student_user)

        with patch(
            "dashboard.views.get_student_cumulative_performance",
            return_value={
                "status": "INSUFFICIENT_DATA",
                "term": completed_term,
                "percentage": None,
                "reason": "No recorded scores are available.",
            },
        ) as mock_performance:
            response = self.client.get(
                reverse("student_performance")
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "My Performance")
        self.assertContains(response, "2026/2027")

        mock_performance.assert_called_once_with(
            self.student,
            completed_term,
        )
    
    def test_chart_plots_only_eligible_performance_and_breaks_gaps(self):
        today = timezone.localdate()

        first_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=today - timedelta(days=90),
            end_date=today - timedelta(days=80),
        )

        second_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.SECOND,
            start_date=today - timedelta(days=60),
            end_date=today - timedelta(days=50),
        )

        third_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.THIRD,
            start_date=today - timedelta(days=30),
            end_date=today - timedelta(days=20),
        )

        performance_results = {
            first_term.pk: {
                "status": "ELIGIBLE",
                "term": first_term,
                "percentage": 82.2,
                "reason": "",
            },
            second_term.pk: {
                "status": "UNPUBLISHED",
                "term": second_term,
                "percentage": None,
                "reason": "Results are not fully published.",
            },
            third_term.pk: {
                "status": "ELIGIBLE",
                "term": third_term,
                "percentage": 79.0,
                "reason": "",
            },
        }

        self.client.force_login(self.student_user)

        with (
            patch(
                "dashboard.views.render",
                return_value=HttpResponse("OK"),
            ) as mock_render,
            patch(
                "dashboard.views.get_student_cumulative_performance",
                side_effect=lambda student, term: performance_results[
                    term.pk
                ],
            ),
        ):
            response = self.client.get(
                reverse("student_performance")
            )

        self.assertEqual(response.status_code, 200)

        context = mock_render.call_args.args[2]
        chart = context["performance_sessions"][0]["chart"]

        self.assertEqual(len(chart["labels"]), 3)
        self.assertEqual(len(chart["points"]), 2)

        self.assertEqual(
            [point["percentage"] for point in chart["points"]],
            [82.2, 79.0],
        )

        self.assertEqual(
            chart["segments"],
            [],
            "The graph must not connect eligible points across an unavailable term.",
        )

        self.assertTrue(chart["has_data"])

    def test_non_student_cannot_access_performance_page(self):
        teacher_user = User.objects.create_user(
            username="performance_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 403)

    def test_student_without_profile_cannot_access_page(self):
        user = User.objects.create_user(
            username="student_without_profile",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        self.client.force_login(user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 403)

    def test_only_completed_dated_terms_are_included(self):
        today = timezone.localdate()

        completed_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=today - timedelta(days=30),
            end_date=today - timedelta(days=10),
        )

        Term.objects.create(
            session=self.session,
            name=Term.TermName.SECOND,
            start_date=today - timedelta(days=5),
            end_date=today,
        )

        Term.objects.create(
            session=self.session,
            name=Term.TermName.THIRD,
            start_date=today + timedelta(days=5),
            end_date=today + timedelta(days=20),
        )

        previous_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        Term.objects.create(
            session=previous_session,
            name=Term.TermName.FIRST,
        )

        self.client.force_login(self.student_user)

        with (
            patch(
                "dashboard.views.render",
                return_value=HttpResponse("OK"),
            ) as mock_render,
            patch(
                "dashboard.views.get_student_cumulative_performance",
                side_effect=lambda student, term: {
                    "status": "INSUFFICIENT_DATA",
                    "term": term,
                    "percentage": None,
                },
            ) as mock_performance,
        ):
            response = self.client.get(
                reverse("student_performance")
            )

        self.assertEqual(response.status_code, 200)

        mock_performance.assert_called_once_with(
            self.student,
            completed_term,
        )

        context = mock_render.call_args.args[2]

        self.assertEqual(
            len(context["performance_sessions"]),
            1,
        )

        self.assertEqual(
            context["performance_sessions"][0]["points"][0]["term"],
            completed_term,
        )

    def test_student_without_active_subscription_cannot_access_page(self):
        subscription = SchoolSubscription.objects.get(
            school=self.school
        )
        subscription.is_active = False
        subscription.save(update_fields=["is_active"])

        self.client.force_login(self.student_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 403)