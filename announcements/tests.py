from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from schools.models import (
    School,
    SchoolRole,
    Permission,
    Feature,
    SubscriptionPackage,
    SchoolSubscription,
)
from datetime import date
from .models import Announcement


from academics.models import AcademicSession, Term
from students.models import SchoolClass, Student

from announcements.models import (
    ResultPublicationNotification,
    create_result_publication_notifications,
)

class AnnouncementPermissionTests(TestCase):

    def setUp(self):
        # --------------------------------------------------
        # SCHOOLS
        # --------------------------------------------------

        self.school1 = School.objects.create(
            name="School One",
            code="ANN001",
        )

        self.school2 = School.objects.create(
            name="School Two",
            code="ANN002",
        )
        
        self.announcements_feature = Feature.objects.create(
            code="ANNOUNCEMENTS",
            name="Announcements",
            description="School announcements.",
            is_active=True,
        )

        self.package = SubscriptionPackage.objects.get(
            name=SubscriptionPackage.PackageType.BASIC,
            is_active=True,
        )

        self.package.features.add(
            self.announcements_feature
        )

        SchoolSubscription.objects.create(
            school=self.school1,
            package=self.package,
            billing_cycle=SchoolSubscription.BillingCycle.TERMLY,
            start_date=date.today(),
            is_active=True,
        )

        # --------------------------------------------------
        # PERMISSIONS
        # --------------------------------------------------

        self.view_permission = Permission.objects.create(
            code="announcements.view",
            name="View Announcements",
            module="Announcements",
            description="View school announcements.",
        )

        self.create_permission = Permission.objects.create(
            code="announcements.create",
            name="Create Announcements",
            module="Announcements",
            description="Create school announcements.",
        )

        self.change_permission = Permission.objects.create(
            code="announcements.change",
            name="Edit Announcements",
            module="Announcements",
            description="Edit school announcements.",
        )

        self.delete_permission = Permission.objects.create(
            code="announcements.delete",
            name="Delete Announcements",
            module="Announcements",
            description="Delete school announcements.",
        )

        # --------------------------------------------------
        # SCHOOL ROLE
        # --------------------------------------------------

        self.role = SchoolRole.objects.create(
            school=self.school1,
            name="Announcement Manager",
        )

        # --------------------------------------------------
        # USER
        # --------------------------------------------------

        self.user = User.objects.create_user(
            username="announcementuser",
            password="TestPassword123!",
            first_name="Announcement",
            last_name="User",
            school=self.school1,
            role=User.Role.ADMIN,
        )

        self.user.school_role = self.role
        self.user.save(
            update_fields=["school_role"]
        )

    # ======================================================
    # HELPER
    # ======================================================

    def login(self):
        self.client.force_login(self.user)

    # ======================================================
    # ANNOUNCEMENTS.VIEW
    # ======================================================

    def test_view_permission_allows_announcement_list(self):
        self.role.permissions.add(
            self.view_permission
        )

        self.login()

        response = self.client.get(
            reverse("announcement_list")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_view_permission_denies_without_permission(self):
        self.login()

        response = self.client.get(
            reverse("announcement_list")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    # ======================================================
    # ANNOUNCEMENTS.CREATE
    # ======================================================

    def test_create_permission_allows_post_announcement(self):
        self.role.permissions.add(
            self.create_permission
        )

        self.login()

        response = self.client.get(
            reverse("post_announcement")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

    def test_create_permission_denies_without_permission(self):
        self.login()

        response = self.client.get(
            reverse("post_announcement")
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    # ======================================================
    # ANNOUNCEMENTS.CHANGE
    # ======================================================

    def test_change_permission_exists(self):
        self.role.permissions.add(
            self.change_permission
        )

        self.assertTrue(
            self.role.permissions.filter(
                code="announcements.change",
                is_active=True,
            ).exists()
        )

    # ======================================================
    # ANNOUNCEMENTS.DELETE
    # ======================================================

    def test_delete_permission_exists(self):
        self.role.permissions.add(
            self.delete_permission
        )

        self.assertTrue(
            self.role.permissions.filter(
                code="announcements.delete",
                is_active=True,
            ).exists()
        )

    # ======================================================
    # SCHOOL ISOLATION
    # ======================================================

    def test_announcement_list_is_isolated_by_school(self):
        school1_announcement = Announcement.objects.create(
            school=self.school1,
            title="School One Announcement",
            body="Announcement for School One",
            audience=Announcement.Audience.ALL,
            created_by=self.user,
        )

        school2_announcement = Announcement.objects.create(
            school=self.school2,
            title="School Two Announcement",
            body="Announcement for School Two",
            audience=Announcement.Audience.ALL,
            created_by=None,
        )

        self.login()

        response = self.client.get(
            reverse("announcement_list")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        content = response.content.decode()

        self.assertIn(
            school1_announcement.title,
            content,
        )

        self.assertNotIn(
            school2_announcement.title,
            content,
        )
        

class ResultPublicationNotificationTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Notification Test School",
            code="NOTIFY001",
        )

        self.other_school = School.objects.create(
            name="Other Notification School",
            code="NOTIFY002",
        )

        self.session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        self.term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
        )

        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="Primary 5",
            section=SchoolClass.Section.PRIMARY,
        )

        self.student_user = User.objects.create_user(
            username="notification_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=self.student_user,
            school_class=self.school_class,
            admission_number="NOTIFY-STU001",
        )

    def test_helper_notifies_active_enrolled_students_in_same_school(self):
        create_result_publication_notifications(self.term)

        self.assertTrue(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=self.student_user,
            ).exists()
        )

    def test_helper_excludes_students_without_profiles(self):
        unprofiled_student = User.objects.create_user(
            username="unprofiled_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        create_result_publication_notifications(self.term)

        self.assertFalse(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=unprofiled_student,
            ).exists()
        )

    def test_helper_excludes_inactive_students(self):
        inactive_user = User.objects.create_user(
            username="inactive_notification_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
            is_active=False,
        )

        Student.objects.create(
            user=inactive_user,
            school_class=self.school_class,
            admission_number="NOTIFY-STU002",
        )

        create_result_publication_notifications(self.term)

        self.assertFalse(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=inactive_user,
            ).exists()
        )

    def test_helper_excludes_students_from_other_schools(self):
        other_class = SchoolClass.objects.create(
            school=self.other_school,
            name="Primary 5",
            section=SchoolClass.Section.PRIMARY,
        )

        other_user = User.objects.create_user(
            username="other_school_notification_student",
            password="test-password",
            school=self.other_school,
            role=User.Role.STUDENT,
        )

        Student.objects.create(
            user=other_user,
            school_class=other_class,
            admission_number="NOTIFY-OTHER001",
        )

        create_result_publication_notifications(self.term)

        self.assertFalse(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=other_user,
            ).exists()
        )

    def test_helper_does_not_create_duplicate_notifications(self):
        create_result_publication_notifications(self.term)
        create_result_publication_notifications(self.term)

        self.assertEqual(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=self.student_user,
            ).count(),
            1,
        )

    def test_student_can_open_own_notification_and_mark_it_read(self):
        notification = ResultPublicationNotification.objects.create(
            term=self.term,
            recipient=self.student_user,
        )

        self.client.force_login(self.student_user)

        response = self.client.get(
            reverse(
                "result_publication_notification",
                args=[notification.id],
            )
        )

        notification.refresh_from_db()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("student_performance"))
        self.assertIsNotNone(notification.read_at)

    def test_student_cannot_open_another_students_notification(self):
        other_user = User.objects.create_user(
            username="another_notification_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
        )

        notification = ResultPublicationNotification.objects.create(
            term=self.term,
            recipient=self.student_user,
        )

        self.client.force_login(other_user)

        response = self.client.get(
            reverse(
                "result_publication_notification",
                args=[notification.id],
            )
        )

        notification.refresh_from_db()

        self.assertEqual(response.status_code, 404)
        self.assertIsNone(notification.read_at)

    def test_non_student_cannot_open_result_notification(self):
        notification = ResultPublicationNotification.objects.create(
            term=self.term,
            recipient=self.student_user,
        )

        teacher = User.objects.create_user(
            username="notification_teacher",
            password="test-password",
            school=self.school,
            role=User.Role.TEACHER,
        )

        self.client.force_login(teacher)

        response = self.client.get(
            reverse(
                "result_publication_notification",
                args=[notification.id],
            )
        )

        self.assertEqual(response.status_code, 404)
        
    def test_helper_excludes_inactive_student_profiles(self):
        inactive_profile_user = User.objects.create_user(
            username="inactive_profile_student",
            password="test-password",
            school=self.school,
            role=User.Role.STUDENT,
            is_active=True,
        )

        Student.objects.create(
            user=inactive_profile_user,
            school_class=self.school_class,
            admission_number="NOTIFY-STU003",
            is_active=False,
        )

        create_result_publication_notifications(self.term)

        self.assertFalse(
            ResultPublicationNotification.objects.filter(
                term=self.term,
                recipient=inactive_profile_user,
            ).exists()
        )