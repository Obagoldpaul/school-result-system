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
from teachers.models import Teacher

from .services import get_registered_subjects_for_student
from allocations.models import SubjectAllocation
from .services import build_dashboard

from datetime import timedelta
from unittest.mock import patch

from django.http import HttpResponse
from django.utils import timezone
from announcements.models import ResultPublicationNotification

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
        
    def test_management_user_can_publish_term_results(self):
        term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            is_published=False,
        )

        response = self.client.post(
            reverse("toggle_term_publication", args=[term.id])
        )

        term.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(term.is_published)
        self.assertEqual(
            response.url,
            f"{reverse('academic_management')}?session={self.session.id}",
        )

    def test_management_user_can_unpublish_term_results(self):
        term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            is_published=True,
        )

        response = self.client.post(
            reverse("toggle_term_publication", args=[term.id])
        )

        term.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertFalse(term.is_published)

    def test_user_without_academics_permission_cannot_toggle_publication(self):
        teacher_user = User.objects.create_user(
            username="term_publication_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
        )

        self.client.force_login(teacher_user)

        response = self.client.post(
            reverse("toggle_term_publication", args=[term.id])
        )

        term.refresh_from_db()

        self.assertEqual(response.status_code, 403)
        self.assertFalse(term.is_published)

    def test_user_cannot_toggle_another_schools_term(self):
        other_school = School.objects.create(
            name="Another School",
            code="TERMVIEW-002",
        )

        other_session = AcademicSession.objects.create(
            school=other_school,
            name="2025/2026",
        )

        other_term = Term.objects.create(
            session=other_session,
            name=Term.TermName.FIRST,
        )

        response = self.client.post(
            reverse(
                "toggle_term_publication",
                args=[other_term.id],
            )
        )

        other_term.refresh_from_db()

        self.assertEqual(response.status_code, 404)
        self.assertFalse(other_term.is_published)

    def test_get_request_cannot_toggle_term_publication(self):
        term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
        )

        response = self.client.get(
            reverse("toggle_term_publication", args=[term.id])
        )

        term.refresh_from_db()

        self.assertEqual(response.status_code, 405)
        self.assertFalse(term.is_published)
        
    def test_publishing_term_creates_student_notification(self):
        student_user = User.objects.create_user(
            username="publication_test_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        school_class = SchoolClass.objects.create(
            school=self.school,
            name="Primary 5",
            section=SchoolClass.Section.PRIMARY,
        )

        Student.objects.create(
            user=student_user,
            school_class=school_class,
            admission_number="PUB001",
        )

        term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            is_published=False,
        )

        response = self.client.post(
            reverse("toggle_term_publication", args=[term.id])
        )

        self.assertEqual(response.status_code, 302)

        term.refresh_from_db()
        self.assertTrue(term.is_published)

        self.assertTrue(
            ResultPublicationNotification.objects.filter(
                term=term,
                recipient=student_user,
            ).exists()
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
    
    def test_management_can_access_student_performance_list(self):
        management_user = User.objects.create_user(
            username="performance_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student")
        self.assertContains(response, "PTS-PERF-001")

    def test_management_sees_only_students_in_own_school(self):
        other_school = School.objects.create(
            name="Other Performance School",
            code="OPS001",
            school_type=School.SchoolType.SECONDARY,
        )

        other_class = SchoolClass.objects.create(
            school=other_school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        other_user = User.objects.create_user(
            username="other_school_student",
            password="test-password",
            school=other_school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=other_user,
            school_class=other_class,
            admission_number="OPS-PERF-001",
        )

        management_user = User.objects.create_user(
            username="performance_admin_2",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student")
        self.assertNotContains(response, "other_school_student")

    def test_class_teacher_can_access_assigned_class_students(self):
        teacher_user = User.objects.create_user(
            username="performance_class_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-001",
            is_class_teacher=True,
            assigned_class=self.school_class,
            is_active=True,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student")

    def test_non_class_teacher_cannot_access_student_list(self):
        teacher_user = User.objects.create_user(
            username="performance_subject_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-002",
            is_class_teacher=False,
            is_active=True,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 403)
        
    def test_management_student_list_is_paginated(self):
        for index in range(1, 26):
            student_user = User.objects.create_user(
                username=f"performance_page_student_{index}",
                password="test-password",
                school=self.school,
                role=User.Role.STUDENT,
            )

            Student.objects.create(
                user=student_user,
                school_class=self.school_class,
                admission_number=f"PTS-PAGE-{index:03d}",
            )

        management_user = User.objects.create_user(
            username="performance_pagination_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        first_page = self.client.get(
            reverse("student_performance")
        )

        second_page = self.client.get(
            reverse("student_performance"),
            {"page": 2},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(second_page.status_code, 200)

        self.assertEqual(len(first_page.context["students"]), 25)
        self.assertEqual(len(second_page.context["students"]), 1)

        self.assertEqual(
            first_page.context["students"].paginator.count,
            26,
        )
        
    def test_management_class_filter_is_preserved_in_pagination(self):
        for index in range(1, 26):
            student_user = User.objects.create_user(
                username=f"filtered_page_student_{index}",
                password="test-password",
                school=self.school,
                role=User.Role.STUDENT,
            )

            Student.objects.create(
                user=student_user,
                school_class=self.school_class,
                admission_number=f"PTS-FILTER-{index:03d}",
            )

        another_class = SchoolClass.objects.create(
            school=self.school,
            name="SS 2",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        another_user = User.objects.create_user(
            username="unfiltered_performance_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=another_user,
            school_class=another_class,
            admission_number="PTS-OTHER-001",
        )

        management_user = User.objects.create_user(
            username="performance_filter_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse("student_performance"),
            {
                "class_id": self.school_class.id,
                "page": 2,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["students"]), 1)

        self.assertEqual(
            response.context["selected_class_id"],
            str(self.school_class.id),
        )

        self.assertEqual(
            response.context["students"].paginator.count,
            26,
        )

        self.assertNotContains(
            response,
            "unfiltered_performance_student",
        )

        self.assertContains(
            response,
            f"class_id={self.school_class.id}&amp;page=1",
        )
        
    def test_class_teacher_student_list_is_paginated(self):
        for index in range(1, 26):
            student_user = User.objects.create_user(
                username=f"teacher_page_student_{index}",
                password="test-password",
                school=self.school,
                role=User.Role.STUDENT,
            )

            Student.objects.create(
                user=student_user,
                school_class=self.school_class,
                admission_number=f"PTS-TEACHER-{index:03d}",
            )

        another_class = SchoolClass.objects.create(
            school=self.school,
            name="SS 2",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        another_user = User.objects.create_user(
            username="outside_assigned_class_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=another_user,
            school_class=another_class,
            admission_number="PTS-OUTSIDE-001",
        )

        teacher_user = User.objects.create_user(
            username="performance_pagination_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-PAGE",
            is_class_teacher=True,
            assigned_class=self.school_class,
            is_active=True,
        )

        self.client.force_login(teacher_user)

        first_page = self.client.get(
            reverse("student_performance")
        )

        second_page = self.client.get(
            reverse("student_performance"),
            {"page": 2},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(second_page.status_code, 200)

        self.assertEqual(len(first_page.context["students"]), 25)
        self.assertEqual(len(second_page.context["students"]), 1)

        self.assertEqual(
            second_page.context["students"].paginator.count,
            26,
        )

        self.assertNotContains(
            second_page,
            "outside_assigned_class_student",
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
        
    def test_management_can_view_individual_student_performance(self):
        management_user = User.objects.create_user(
            username="performance_detail_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse(
                "student_performance_detail",
                args=[self.student.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student")
        self.assertContains(response, "Student Performance")

    def test_class_teacher_can_view_assigned_student_performance(self):
        teacher_user = User.objects.create_user(
            username="performance_detail_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-003",
            is_class_teacher=True,
            assigned_class=self.school_class,
            is_active=True,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse(
                "student_performance_detail",
                args=[self.student.id],
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student")

    def test_class_teacher_cannot_view_student_outside_assigned_class(self):
        another_class = SchoolClass.objects.create(
            school=self.school,
            name="SS 2",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        another_user = User.objects.create_user(
            username="another_class_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        another_student = Student.objects.create(
            user=another_user,
            school_class=another_class,
            admission_number="PTS-PERF-002",
        )

        teacher_user = User.objects.create_user(
            username="restricted_class_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-004",
            is_class_teacher=True,
            assigned_class=self.school_class,
            is_active=True,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse(
                "student_performance_detail",
                args=[another_student.id],
            )
        )

        self.assertEqual(response.status_code, 403)
        
    
    def test_inactive_class_teacher_cannot_access_student_list(self):
        teacher_user = User.objects.create_user(
            username="inactive_performance_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        Teacher.objects.create(
            user=teacher_user,
            staff_id="PTS-STAFF-005",
            is_class_teacher=True,
            assigned_class=self.school_class,
            is_active=False,
        )

        self.client.force_login(teacher_user)

        response = self.client.get(
            reverse("student_performance")
        )

        self.assertEqual(response.status_code, 403)
    
    def test_management_cannot_view_another_school_student(self):
        other_school = School.objects.create(
            name="External Performance School",
            code="EPS001",
            school_type=School.SchoolType.SECONDARY,
        )

        other_class = SchoolClass.objects.create(
            school=other_school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        other_user = User.objects.create_user(
            username="external_performance_student",
            password="test-password",
            school=other_school,
            role=User.Role.STUDENT,
        )

        other_student = Student.objects.create(
            user=other_user,
            school_class=other_class,
            admission_number="EPS-PERF-001",
        )

        management_user = User.objects.create_user(
            username="isolated_performance_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse(
                "student_performance_detail",
                args=[other_student.id],
            )
        )

        self.assertEqual(response.status_code, 404)
    
    def test_management_can_filter_students_by_class(self):
        another_class = SchoolClass.objects.create(
            school=self.school,
            name="SS 2",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        another_user = User.objects.create_user(
            username="performance_student_ss2",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=another_user,
            school_class=another_class,
            admission_number="PTS-PERF-002",
        )

        management_user = User.objects.create_user(
            username="performance_filter_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse("student_performance"),
            {"class_id": another_class.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "performance_student_ss2")
        self.assertNotContains(response, "PTS-PERF-001")
        self.assertEqual(
            response.context["selected_class_id"],
            str(another_class.id),
        )
    
    def test_management_class_filter_cannot_access_another_school(self):
        other_school = School.objects.create(
            name="Other Filter School",
            code="OFS001",
            school_type=School.SchoolType.SECONDARY,
        )

        other_class = SchoolClass.objects.create(
            school=other_school,
            name="SS 1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        management_user = User.objects.create_user(
            username="performance_filter_isolation_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.client.force_login(management_user)

        response = self.client.get(
            reverse("student_performance"),
            {"class_id": other_class.id},
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "performance_student")
        self.assertEqual(
            list(response.context["students"]),
            [],
        )
    
    def test_student_can_filter_performance_by_session(self):
        another_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        performance_sessions = [
            {"session": self.session},
            {"session": another_session},
        ]

        self.client.force_login(self.student_user)

        with (
            patch(
                "dashboard.views._build_student_performance_context",
                return_value={
                    "student": self.student,
                    "performance_sessions": performance_sessions.copy(),
                },
            ),
            patch(
                "dashboard.views.render",
                return_value=HttpResponse("OK"),
            ) as mock_render,
        ):
            response = self.client.get(
                reverse("student_performance"),
                {"session_id": str(another_session.id)},
            )

        self.assertEqual(response.status_code, 200)

        context = mock_render.call_args.args[2]

        self.assertEqual(
            [group["session"].id for group in context["performance_sessions"]],
            [another_session.id],
        )
        self.assertEqual(
            context["selected_session_id"],
            str(another_session.id),
        )
        self.assertEqual(
            len(context["available_sessions"]),
            2,
        )
        
    def test_invalid_session_filter_shows_all_sessions(self):
        another_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        performance_sessions = [
            {"session": self.session},
            {"session": another_session},
        ]

        self.client.force_login(self.student_user)

        with (
            patch(
                "dashboard.views._build_student_performance_context",
                return_value={
                    "student": self.student,
                    "performance_sessions": performance_sessions.copy(),
                },
            ),
            patch(
                "dashboard.views.render",
                return_value=HttpResponse("OK"),
            ) as mock_render,
        ):
            response = self.client.get(
                reverse("student_performance"),
                {"session_id": "999999"},
            )

        self.assertEqual(response.status_code, 200)

        context = mock_render.call_args.args[2]

        self.assertEqual(
            len(context["performance_sessions"]),
            2,
        )
        self.assertEqual(
            context["selected_session_id"],
            "",
        )
        
        

class DashboardAllocationFilterTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Dashboard Allocation Test School",
            code="DASHALLOC-001",
        )

        self.session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

        self.term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            is_current=True,
        )

        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="JSS 1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
        )

        self.teacher_user = User.objects.create_user(
            username="dashboard_allocation_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        self.teacher = Teacher.objects.create(
            user=self.teacher_user,
            staff_id="DASH-T001",
        )

        self.management_user = User.objects.create_user(
            username="dashboard_allocation_admin",
            password="test-password",
            school=self.school,
            role=User.Role.ADMIN,
        )

        self.subject1 = self.create_subject(
            "Dashboard Mathematics",
            "DASH-MATH",
        )

        self.subject2 = self.create_subject(
            "Dashboard English",
            "DASH-ENG",
        )

        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=self.subject1,
        )

        ClassSubject.objects.create(
            school_class=self.school_class,
            subject=self.subject2,
        )

    def create_subject(self, name, code):
        return Subject.objects.create(
            name=name,
            code=code,
            school=self.school,
            level=Subject.SubjectLevel.SECONDARY,
        )

    def create_allocation(self, subject, status, term=None):
        return SubjectAllocation.objects.create(
            teacher=self.teacher,
            subject=subject,
            school_class=self.school_class,
            term=term or self.term,
            status=status,
        )

    def test_teacher_dashboard_excludes_unassigned_allocation(self):
        active_allocation = self.create_allocation(
            self.subject1,
            SubjectAllocation.Status.DRAFT,
        )

        historical_allocation = self.create_allocation(
            self.subject2,
            SubjectAllocation.Status.DRAFT,
        )

        ClassSubject.objects.filter(
            school_class=self.school_class,
            subject=self.subject2,
        ).delete()

        context = build_dashboard(self.teacher_user)

        self.assertQuerySetEqual(
            context["my_allocations"].order_by("id"),
            [active_allocation],
        )

        self.assertEqual(context["my_draft_count"], 1)

        self.assertTrue(
            SubjectAllocation.objects.filter(
                pk=historical_allocation.pk
            ).exists()
        )

    def test_class_teacher_dashboard_excludes_unassigned_pending_review(self):
        self.teacher.is_class_teacher = True
        self.teacher.assigned_class = self.school_class
        self.teacher.save()

        active_allocation = self.create_allocation(
            self.subject1,
            SubjectAllocation.Status.SUBMITTED,
        )

        historical_allocation = self.create_allocation(
            self.subject2,
            SubjectAllocation.Status.SUBMITTED,
        )

        ClassSubject.objects.filter(
            school_class=self.school_class,
            subject=self.subject2,
        ).delete()

        context = build_dashboard(self.teacher_user)

        self.assertQuerySetEqual(
            context["pending_review"].order_by("id"),
            [active_allocation],
        )

        self.assertTrue(
            SubjectAllocation.objects.filter(
                pk=historical_allocation.pk
            ).exists()
        )

    def test_management_dashboard_excludes_unassigned_allocations(self):
        active_draft = self.create_allocation(
            self.subject1,
            SubjectAllocation.Status.DRAFT,
        )

        historical_draft = self.create_allocation(
            self.subject2,
            SubjectAllocation.Status.DRAFT,
        )

        ClassSubject.objects.filter(
            school_class=self.school_class,
            subject=self.subject2,
        ).delete()

        context = build_dashboard(self.management_user)

        self.assertQuerySetEqual(
            context["my_allocations"].order_by("id"),
            [active_draft],
        )

        self.assertEqual(context["my_draft_count"], 1)
        self.assertEqual(context["pending_submission_count"], 1)

        self.assertTrue(
            SubjectAllocation.objects.filter(
                pk=historical_draft.pk
            ).exists()
        )
        
    def test_class_teacher_dashboard_counts_only_current_term_allocations(self):
        self.teacher.is_class_teacher = True
        self.teacher.assigned_class = self.school_class
        self.teacher.save()

        previous_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.SECOND,
            is_current=False,
        )

        current_allocation = self.create_allocation(
            self.subject1,
            SubjectAllocation.Status.SUBMITTED,
        )

        previous_allocation = self.create_allocation(
            self.subject2,
            SubjectAllocation.Status.SUBMITTED,
            term=previous_term,
        )

        context = build_dashboard(self.teacher_user)

        self.assertQuerySetEqual(
            context["pending_review"].order_by("id"),
            [current_allocation],
        )

        self.assertTrue(
            SubjectAllocation.objects.filter(
                pk=previous_allocation.pk
            ).exists()
        )
        
    def test_management_dashboard_counts_only_current_term_allocations(self):
        previous_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.SECOND,
            is_current=False,
        )

        current_allocation = self.create_allocation(
            self.subject1,
            SubjectAllocation.Status.DRAFT,
        )

        previous_allocation = self.create_allocation(
            self.subject2,
            SubjectAllocation.Status.DRAFT,
            term=previous_term,
        )

        context = build_dashboard(self.management_user)

        self.assertQuerySetEqual(
            context["my_allocations"].order_by("id"),
            [current_allocation],
        )

        self.assertEqual(context["my_draft_count"], 1)
        self.assertEqual(context["pending_submission_count"], 1)

        self.assertTrue(
            SubjectAllocation.objects.filter(
                pk=previous_allocation.pk
            ).exists()
        )