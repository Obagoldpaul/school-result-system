from django.test import TestCase

# Create your tests here.
from django.test import TestCase
from django.urls import reverse

from django.contrib import admin
from django.test import RequestFactory
from students.admin import StudentAdmin

from unittest.mock import patch
from accounts.models import User
from schools.models import School, SchoolRole, Permission
from students.models import (
    Student,
    SchoolClass,
    StudentClassHistory,
)
from students.forms import (
    StudentRegistrationForm,
    generate_admission_number,
)

from django.core.exceptions import ValidationError
from students.services import (
    change_student_class,
    get_student_class_at_term_end,
    get_student_term_performance_eligibility,
    get_student_cumulative_performance,
    get_student_term_subject_performance,
    classify_performance_trend,
)
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from io import StringIO

from io import BytesIO

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile

from datetime import date, datetime


from academics.models import AcademicSession, Term

from allocations.models import SubjectAllocation
from subjects.models import Subject, ClassSubject
from teachers.models import Teacher


class StudentPermissionTests(TestCase):

    def setUp(self):
        # -----------------------------------------------------
        # SCHOOLS
        # -----------------------------------------------------

        self.school_a = School.objects.create(
            name="School A",
            code="SCHA",
        )

        self.school_b = School.objects.create(
            name="School B",
            code="SCHB",
        )

        # -----------------------------------------------------
        # PERMISSIONS
        # -----------------------------------------------------

        self.students_view = Permission.objects.create(
            code="students.view",
            name="View Students",
            module="Students",
        )

        self.students_add = Permission.objects.create(
            code="students.add",
            name="Add Students",
            module="Students",
        )

        self.students_change = Permission.objects.create(
            code="students.change",
            name="Edit Students",
            module="Students",
        )

        self.classes_view = Permission.objects.create(
            code="classes.view",
            name="View Classes",
            module="Classes",
        )

        self.classes_manage = Permission.objects.create(
            code="classes.manage",
            name="Manage Classes",
            module="Classes",
        )

        self.classes_promote = Permission.objects.create(
            code="classes.promote",
            name="Promote Students",
            module="Classes",
        )

        # -----------------------------------------------------
        # SCHOOL ROLES
        # -----------------------------------------------------

        self.role_a = SchoolRole.objects.create(
            school=self.school_a,
            name="Test Role A",
        )

        self.role_b = SchoolRole.objects.create(
            school=self.school_b,
            name="Test Role B",
        )

        # -----------------------------------------------------
        # USERS
        # -----------------------------------------------------

        self.user_a = User.objects.create_user(
            username="school_a_user",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.TEACHER,
            school_role=self.role_a,
        )

        self.user_b = User.objects.create_user(
            username="school_b_user",
            password="testpassword123",
            school=self.school_b,
            role=User.Role.TEACHER,
            school_role=self.role_b,
        )

    # =========================================================
    # STUDENTS
    # =========================================================

    def test_user_with_students_view_can_access_student_list(self):
        self.role_a.permissions.add(self.students_view)

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("student_list")
        )

        self.assertEqual(response.status_code, 200)

    def test_user_without_students_view_cannot_access_student_list(self):
        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("student_list")
        )

        self.assertEqual(response.status_code, 403)

    def test_user_with_students_add_can_access_registration(self):
        self.role_a.permissions.add(self.students_add)

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("register_student")
        )

        self.assertEqual(response.status_code, 200)

    def test_user_without_students_add_cannot_access_registration(self):
        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("register_student")
        )

        self.assertEqual(response.status_code, 403)

    # =========================================================
    # CLASSES
    # =========================================================

    def test_user_with_classes_view_can_access_class_management(self):
        self.role_a.permissions.add(self.classes_view)

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("class_management")
        )

        self.assertEqual(response.status_code, 200)

    def test_user_without_classes_view_cannot_access_class_management(self):
        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("class_management")
        )

        self.assertEqual(response.status_code, 403)

    def test_user_with_classes_manage_can_access_add_class(self):
        self.role_a.permissions.add(self.classes_manage)

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("add_class")
        )

        self.assertEqual(response.status_code, 200)

    def test_user_without_classes_manage_cannot_access_add_class(self):
        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("add_class")
        )

        self.assertEqual(response.status_code, 403)

    def test_user_with_classes_promote_can_access_promote_class(self):
        self.role_a.permissions.add(self.classes_promote)

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("promote_class")
        )

        self.assertEqual(response.status_code, 200)

    def test_user_without_classes_promote_cannot_access_promote_class(self):
        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("promote_class")
        )

        self.assertEqual(response.status_code, 403)

    # =========================================================
    # SCHOOL ISOLATION
    # =========================================================

    def test_school_a_permission_does_not_work_for_school_b(self):
        """
        A permission assigned to School A's role must not
        automatically give access to a School B user.
        """

        self.role_a.permissions.add(self.students_view)

        self.client.force_login(self.user_b)

        response = self.client.get(
            reverse("student_list")
        )

        self.assertEqual(response.status_code, 403)

    def test_role_from_another_school_cannot_authorize_user(self):
        """
        Even if a user from School A is manually assigned
        a School B role, user_has_permission() must reject it.
        """

        self.role_b.permissions.add(self.students_view)

        self.user_a.school_role = self.role_b
        self.user_a.save(update_fields=["school_role"])

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse("student_list")
        )

        self.assertEqual(response.status_code, 403)
    
    def test_user_with_classes_manage_can_toggle_class_status(self):
        self.role_a.permissions.add(
            self.classes_manage,
            self.classes_view,
        )

        school_class = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse(
                "toggle_class_status",
                args=[school_class.id]
            )
        )

        self.assertRedirects(
            response,
            reverse("class_management")
        )

        school_class.refresh_from_db()

        self.assertFalse(school_class.is_active)

        # Toggle back to active
        response = self.client.post(
            reverse(
                "toggle_class_status",
                args=[school_class.id]
            )
        )

        self.assertRedirects(
            response,
            reverse("class_management")
        )

        school_class.refresh_from_db()

        self.assertTrue(school_class.is_active)
        
    def test_toggle_class_status_rejects_get_request(self):
        self.role_a.permissions.add(
            self.classes_manage,
            self.classes_view,
        )

        school_class = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

        self.client.force_login(self.user_a)

        response = self.client.get(
            reverse(
                "toggle_class_status",
                args=[school_class.id]
            )
        )

        self.assertEqual(response.status_code, 405)

        school_class.refresh_from_db()

        self.assertTrue(school_class.is_active)


    def test_user_cannot_toggle_class_from_another_school(self):
        self.role_a.permissions.add(self.classes_manage)

        school_b_class = SchoolClass.objects.create(
            school=self.school_b,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

        self.client.force_login(self.user_a)

        response = self.client.post(
            reverse(
                "toggle_class_status",
                args=[school_b_class.id]
            )
        )

        self.assertEqual(response.status_code, 404)

        school_b_class.refresh_from_db()

        self.assertTrue(school_b_class.is_active)
        
    def test_inactive_class_is_excluded_from_student_registration(self):
        active_class = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

        inactive_class = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS2",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=False,
        )

        form = StudentRegistrationForm(
            user=self.user_a
        )

        available_classes = list(
            form.fields["school_class"].queryset
        )

        self.assertIn(
            active_class,
            available_classes
        )

        self.assertNotIn(
            inactive_class,
            available_classes
        )

class StudentPassportOptimizationTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Image Test School",
            code="IMG-001",
        )

        self.role = SchoolRole.objects.create(
            school=self.school,
            name="Student Manager",
        )

        self.user = User.objects.create_user(
            username="image_manager",
            password="password123",
            school=self.school,
            role=User.Role.ADMIN,
            school_role=self.role,
        )
        
        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

    def create_large_jpeg(self):
        image = Image.new("RGB", (2400, 1800), "white")
        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=95,
        )

        return SimpleUploadedFile(
            "large-passport.jpg",
            output.getvalue(),
            content_type="image/jpeg",
        )

    def test_student_form_optimizes_passport_before_validation(self):
        uploaded_file = self.create_large_jpeg()

        form = StudentRegistrationForm(
            data={
                "username": "image_student",
                "first_name": "Image",
                "last_name": "Student",
                "school_class": self.school_class.pk,
                "admission_status": "ACTIVE",
            },
            files={
                "passport": uploaded_file,
            },
            user=self.user,
        )

        self.assertTrue(form.is_valid(), form.errors)

        optimized = form.cleaned_data["passport"]

        optimized.seek(0)
        image = Image.open(optimized)

        self.assertLessEqual(image.width, 1600)
        self.assertLessEqual(image.height, 1600)
        self.assertLessEqual(
            optimized.size,
            2 * 1024 * 1024,
        )
        

class StudentPassportEditOptimizationTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Image Edit Test School",
            code="IMG-EDIT-001",
        )

        self.role = SchoolRole.objects.create(
            school=self.school,
            name="Student Manager",
        )
        
        self.students_change = Permission.objects.create(
            code="students.change",
            name="Edit Students",
            module="Students",
        )

        self.role.permissions.add(self.students_change)

        self.user = User.objects.create_user(
            username="image_edit_manager",
            password="password123",
            school=self.school,
            role=User.Role.ADMIN,
            school_role=self.role,
        )

        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )
        
        self.destination_class = SchoolClass.objects.create(
            school=self.school,
            name="JSS2",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
            is_active=True,
        )

        self.student_user = User.objects.create_user(
            username="edit_image_student",
            password="password123",
            school=self.school,
        )

        self.student = Student.objects.create(
            user=self.student_user,
            school_class=self.school_class,
            admission_status="ACTIVE",
            is_active=True,
        )
        
    def test_student_profile_displays_class_history_and_enforces_school_boundary(self):
        students_view = Permission.objects.create(
            code="students.view",
            name="View Students",
            module="Students",
        )
        self.role.permissions.add(students_view)

        # Give the student a recorded class change.
        self.student.school_class = self.destination_class
        self.student.save(update_fields=["school_class"])

        StudentClassHistory.objects.create(
            student=self.student,
            previous_class=self.school_class,
            new_class=self.destination_class,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
            reason="End-of-session promotion",
            changed_by=self.user,
        )

        self.client.force_login(self.user)

        # The user's own school profile should display its history.
        response = self.client.get(
            reverse(
                "student_profile",
                kwargs={"student_id": self.student.id},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Class History")
        self.assertContains(response, "JSS1")
        self.assertContains(response, "JSS2")
        self.assertContains(response, "End-of-session promotion")

        # A student belonging to another school must remain inaccessible.
        another_school = School.objects.create(
            name="Another Test School",
            code="OTHER-001",
        )

        another_class = SchoolClass.objects.create(
            school=another_school,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
        )

        another_student_user = User.objects.create_user(
            username="another_school_student",
            password="password123",
            school=another_school,
        )

        another_student = Student.objects.create(
            user=another_student_user,
            school_class=another_class,
        )

        foreign_response = self.client.get(
            reverse(
                "student_profile",
                kwargs={"student_id": another_student.id},
            )
        )

        self.assertEqual(foreign_response.status_code, 404)

    def create_large_jpeg(self):
        image = Image.new("RGB", (2400, 1800), "white")
        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=95,
        )

        return SimpleUploadedFile(
            "large-edit-passport.jpg",
            output.getvalue(),
            content_type="image/jpeg",
        )

    def test_student_edit_optimizes_passport_before_save(self):
        self.client.force_login(self.user)

        uploaded_file = self.create_large_jpeg()

        response = self.client.post(
            reverse(
                "edit_student",
                kwargs={"student_id": self.student.id},
            ),
            data={
                "first_name": "Edited",
                "other_name": "",
                "last_name": "Student",
                "email": "",
                "phone_number": "",
                "school_class": self.school_class.id,
                "department": "",
                "lin": "",
                "date_of_birth": "",
                "gender": "",
                "state_of_origin": "",
                "local_government": "",
                "nationality": "Nigerian",
                "religion": "Christianity",
                "home_address": "",
                "blood_group": "",
                "genotype": "",
                "medical_condition": "",
                "guardian_name": "",
                "guardian_relationship": "",
                "guardian_phone": "",
                "guardian_email": "",
                "emergency_contact_name": "",
                "emergency_contact_phone": "",
                "admission_date": "",
                "previous_school": "",
                "admission_status": "ACTIVE",
                "is_active": "on",
                "passport": uploaded_file,
            },
        )

        self.assertEqual(response.status_code, 302)

        self.student.refresh_from_db()

        self.assertTrue(self.student.passport)

        with self.student.passport.open("rb") as passport_file:
            image = Image.open(passport_file)

            self.assertLessEqual(image.width, 1600)
            self.assertLessEqual(image.height, 1600)
            self.assertLessEqual(
                passport_file.size,
                2 * 1024 * 1024,
            )
            
    def test_student_edit_records_class_change(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                "edit_student",
                kwargs={"student_id": self.student.id},
            ),
            data={
                "first_name": "Updated",
                "last_name": "Student",
                "school_class": self.destination_class.id,
                "department": "",
                "admission_status": "ACTIVE",
                "is_active": "on",
                "class_change_reason": "Promotion to JSS2",
            },
        )

        self.assertEqual(response.status_code, 302)

        self.student.refresh_from_db()

        self.assertEqual(
            self.student.school_class,
            self.destination_class,
        )

        self.assertEqual(
            self.student.user.first_name,
            "Updated",
        )

        history = StudentClassHistory.objects.get(
            student=self.student
        )

        self.assertEqual(
            history.previous_class,
            self.school_class,
        )

        self.assertEqual(
            history.new_class,
            self.destination_class,
        )

        self.assertEqual(
            history.change_type,
            StudentClassHistory.ChangeType.REASSIGNMENT,
        )

        self.assertEqual(
            history.reason,
            "Promotion to JSS2",
        )

        self.assertEqual(history.changed_by, self.user)
        
    
    def test_failed_class_change_rolls_back_profile_updates(self):
        self.client.force_login(self.user)

        with patch(
            "students.views.change_student_class",
            side_effect=ValidationError("Simulated class-change failure"),
        ):
            with self.assertRaises(ValidationError):
                self.client.post(
                    reverse(
                        "edit_student",
                        kwargs={"student_id": self.student.id},
                    ),
                    data={
                        "first_name": "Should Not Be Saved",
                        "last_name": "Student",
                        "school_class": self.destination_class.id,
                        "department": "",
                        "admission_status": "ACTIVE",
                        "is_active": "on",
                    },
                )

        self.student.refresh_from_db()
        self.student.user.refresh_from_db()

        self.assertEqual(
            self.student.user.first_name,
            "",
        )

        self.assertEqual(
            self.student.school_class,
            self.school_class,
        )

        self.assertEqual(
            StudentClassHistory.objects.filter(
                student=self.student
            ).count(),
            0,
        )
            
class AdmissionNumberGenerationTests(TestCase):

    def setUp(self):
        self.school_a = School.objects.create(
            name="Admission Test School A",
            code="SCHA",
        )

        self.school_b = School.objects.create(
            name="Admission Test School B",
            code="SCHB",
        )

    def test_first_admission_number_includes_year(self):
        from django.utils import timezone

        year = timezone.localdate().year

        admission_number = generate_admission_number(
            self.school_a
        )

        self.assertEqual(
            admission_number,
            f"SCHA-{year}-STU-001",
        )

    def test_sequence_continues_for_same_school_and_year(self):
        from django.utils import timezone

        year = timezone.localdate().year

        user = User.objects.create_user(
            username="admission_test_student",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.STUDENT,
        )

        school_class = SchoolClass.objects.create(
            school=self.school_a,
            name="Test Primary 1",
        )

        Student.objects.create(
            user=user,
            school_class=school_class,
            admission_number=f"SCHA-{year}-STU-007",
        )

        admission_number = generate_admission_number(
            self.school_a
        )

        self.assertEqual(
            admission_number,
            f"SCHA-{year}-STU-008",
        )

    def test_each_school_has_its_own_sequence(self):
        from django.utils import timezone

        year = timezone.localdate().year

        admission_number = generate_admission_number(
            self.school_b
        )

        self.assertEqual(
            admission_number,
            f"SCHB-{year}-STU-001",
        )

class AdmissionNumberUpdateCommandTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Admission Update Test School",
            code="SCHA",
        )

        self.school_class = SchoolClass.objects.create(
            school=self.school,
            name="Test Class",
        )

        self.user_counter = 0

    def create_student(self, admission_number, school=None):
        school = school or self.school
        self.user_counter += 1

        user = User.objects.create_user(
            username=f"admission_update_test_{self.user_counter}",
            password="testpassword123",
            school=school,
            role=User.Role.STUDENT,
        )

        return Student.objects.create(
            user=user,
            school_class=self.school_class,
            admission_number=admission_number,
        )

    def test_preview_does_not_change_admission_numbers(self):
        student = self.create_student("SCHA-STU-001")
        output = StringIO()

        call_command(
            "update_admission_numbers",
            year=2026,
            stdout=output,
        )

        student.refresh_from_db()

        self.assertEqual(student.admission_number, "SCHA-STU-001")
        self.assertIn("PREVIEW ONLY", output.getvalue())
        self.assertIn(
            "SCHA-STU-001 -> SCHA-2026-STU-001",
            output.getvalue(),
        )

    def test_apply_updates_eligible_admission_numbers(self):
        student = self.create_student("SCHA-STU-015")

        call_command(
            "update_admission_numbers",
            year=2026,
            apply=True,
            stdout=StringIO(),
        )

        student.refresh_from_db()

        self.assertEqual(
            student.admission_number,
            "SCHA-2026-STU-015",
        )

    def test_existing_year_based_number_is_skipped(self):
        student = self.create_student("SCHA-2026-STU-004")
        output = StringIO()

        call_command(
            "update_admission_numbers",
            year=2026,
            apply=True,
            stdout=output,
        )

        student.refresh_from_db()

        self.assertEqual(
            student.admission_number,
            "SCHA-2026-STU-004",
        )
        self.assertIn("already contains a year", output.getvalue())

    def test_conflict_prevents_all_updates(self):
        eligible_student = self.create_student("SCHA-STU-001")
        self.create_student("SCHA-2026-STU-001")
        output = StringIO()

        with self.assertRaises(CommandError):
            call_command(
                "update_admission_numbers",
                year=2026,
                apply=True,
                stdout=output,
            )

        eligible_student.refresh_from_db()

        self.assertEqual(
            eligible_student.admission_number,
            "SCHA-STU-001",
        )
        self.assertIn("Conflicts found", output.getvalue())

    def test_overlength_proposed_number_is_skipped(self):
        long_code = "ABCDEFGHIJKL"

        long_school = School.objects.create(
            name="Long Code Test School",
            code=long_code,
        )

        long_class = SchoolClass.objects.create(
            school=long_school,
            name="Long Code Class",
        )

        user = User.objects.create_user(
            username="admission_update_long_code",
            password="testpassword123",
            school=long_school,
            role=User.Role.STUDENT,
        )

        student = Student.objects.create(
            user=user,
            school_class=long_class,
            admission_number=f"{long_code}-STU-001",
        )

        output = StringIO()

        call_command(
            "update_admission_numbers",
            year=2026,
            apply=True,
            stdout=output,
        )

        student.refresh_from_db()

        self.assertEqual(
            student.admission_number,
            f"{long_code}-STU-001",
        )
        self.assertIn("TOO LONG", output.getvalue())
        self.assertIn(
            "proposed number exceeds field length",
            output.getvalue(),
        )

    def test_unrecognized_format_is_left_unchanged(self):
        student = self.create_student("ADM001")
        output = StringIO()

        call_command(
            "update_admission_numbers",
            year=2026,
            apply=True,
            stdout=output,
        )

        student.refresh_from_db()

        self.assertEqual(student.admission_number, "ADM001")
        self.assertIn(
            "does not match the expected format",
            output.getvalue(),
        )


class StudentClassChangeServiceTests(TestCase):

    def setUp(self):
        self.school_a = School.objects.create(
            name="Class History School A",
            code="CHSA",
        )

        self.school_b = School.objects.create(
            name="Class History School B",
            code="CHSB",
        )
        
        self.promote_role = SchoolRole.objects.create(
            school=self.school_a,
            name="Class Promotion Manager",
        )

        self.promote_permission = Permission.objects.create(
            code="classes.promote",
            name="Promote Students",
            module="Classes",
        )

        self.promote_role.permissions.add(
            self.promote_permission
        )

        self.staff_a = User.objects.create_user(
            username="class_history_staff_a",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.TEACHER,
            school_role=self.promote_role,
        )

        self.staff_b = User.objects.create_user(
            username="class_history_staff_b",
            password="testpassword123",
            school=self.school_b,
            role=User.Role.TEACHER,
        )

        self.student_user = User.objects.create_user(
            username="class_history_student",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.STUDENT,
        )

        self.class_a = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
        )

        self.class_b = SchoolClass.objects.create(
            school=self.school_a,
            name="JSS2",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
        )

        self.school_b_class = SchoolClass.objects.create(
            school=self.school_b,
            name="JSS1",
            section=SchoolClass.Section.JUNIOR_SECONDARY,
        )
        
        self.class_c = SchoolClass.objects.create(
            school=self.school_a,
            name="SS1",
            section=SchoolClass.Section.SENIOR_SECONDARY,
        )

        self.student = Student.objects.create(
            user=self.student_user,
            school_class=self.class_a,
            admission_number="CHSA-001",
            admission_status="ACTIVE",
            is_active=True,
        )
        
        self.second_student_user = User.objects.create_user(
            username="class_history_student_2",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.STUDENT,
        )

        self.second_student = Student.objects.create(
            user=self.second_student_user,
            school_class=self.class_a,
            admission_number="CHSA-002",
            admission_status="ACTIVE",
            is_active=True,
        )
        
        self.teacher_user = User.objects.create_user(
            username="class_history_subject_teacher",
            password="testpassword123",
            school=self.school_a,
            role=User.Role.TEACHER,
        )

        self.teacher = Teacher.objects.create(
            user=self.teacher_user,
            staff_id="CHSA-T001",
        )

        self.subject_a = Subject.objects.create(
            school=self.school_a,
            name="Mathematics",
            code="CHSA-MATH",
        )

        self.subject_b = Subject.objects.create(
            school=self.school_a,
            name="English",
            code="CHSA-ENG",
        )
        
        ClassSubject.objects.create(
            school_class=self.class_a,
            subject=self.subject_a,
        )

        ClassSubject.objects.create(
            school_class=self.class_a,
            subject=self.subject_b,
        )
        
        self.session = AcademicSession.objects.create(
            school=self.school_a,
            name="2026/2027",
        )

        self.term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 22),
        )

    def test_performance_trend_is_improving(self):
        result = classify_performance_trend([60, 65, 72])
        self.assertEqual(result, "IMPROVING")

    def test_performance_trend_is_declining(self):
        result = classify_performance_trend([80, 75, 68])
        self.assertEqual(result, "DECLINING")

    def test_performance_trend_is_stable(self):
        result = classify_performance_trend([70, 71, 69])
        self.assertEqual(result, "STABLE")

    def test_performance_trend_is_fluctuating(self):
        result = classify_performance_trend([60, 68, 62])
        self.assertEqual(result, "FLUCTUATING")

    def test_performance_trend_requires_two_values(self):
        result = classify_performance_trend([70])
        self.assertEqual(result, "INSUFFICIENT_DATA")

    def test_performance_trend_ignores_missing_values(self):
        result = classify_performance_trend([60, None, 65])
        self.assertEqual(result, "IMPROVING")

    def test_performance_trend_uses_three_point_threshold(self):
        result = classify_performance_trend([60, 62, 63])
        self.assertEqual(result, "STABLE")
        
    def test_fully_published_allocations_return_eligible(self):
        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        self.create_performance_allocation(
            self.subject_a,
            status=SubjectAllocation.Status.PUBLISHED,
        )

        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.PUBLISHED,
        )
        
        
    def set_history_timestamp(self, history, timestamp):
        StudentClassHistory.objects.filter(
            pk=history.pk
        ).update(
            changed_at=timezone.make_aware(
                timestamp,
                timezone.get_current_timezone(),
            )
        )
        
    def test_term_end_class_is_current_class_when_no_changes_exist(self):
        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_a)
        
    def test_term_end_class_reverses_changes_after_term_end(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
        )

        self.set_history_timestamp(
            history,
            datetime(2026, 11, 23, 12, 0),
        )

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_a)
        
    def test_term_end_class_keeps_changes_before_term_end(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
        )

        self.set_history_timestamp(
            history,
            datetime(2026, 11, 21, 12, 0),
        )

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_b)

    def test_term_end_class_keeps_change_made_on_term_end_date(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
        )

        self.set_history_timestamp(
            history,
            datetime(2026, 11, 22, 12, 0),
        )

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_b)
    
    def test_term_end_class_reverses_multiple_later_changes(self):
        first_history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
        )

        second_history = change_student_class(
            student=self.student,
            new_class=self.class_c,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
        )

        self.set_history_timestamp(
            first_history,
            datetime(2026, 11, 23, 10, 0),
        )

        self.set_history_timestamp(
            second_history,
            datetime(2026, 11, 23, 11, 0),
        )

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_a)
    
    def test_broken_class_history_chain_returns_none(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
        )

        self.set_history_timestamp(
            history,
            datetime(2026, 11, 23, 12, 0),
        )

        StudentClassHistory.objects.filter(
            pk=history.pk
        ).update(
            new_class=self.class_c,
        )

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertIsNone(result)
    
    def test_earlier_term_is_verifiable_without_migration_date(self):
        self.term.end_date = date(2026, 10, 31)
        self.term.save(update_fields=["end_date"])

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertEqual(result, self.class_a)
       
    def test_term_without_end_date_is_unverifiable(self):
        self.term.end_date = None
        self.term.save(update_fields=["end_date"])

        result = get_student_class_at_term_end(
            self.student,
            self.term,
        )

        self.assertIsNone(result)
        
    
    def test_term_from_another_school_returns_none(self):
        other_session = AcademicSession.objects.create(
            school=self.school_b,
            name="2026/2027",
        )

        other_term = Term.objects.create(
            session=other_session,
            name=Term.TermName.FIRST,
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 22),
        )

        result = get_student_class_at_term_end(
            self.student,
            other_term,
        )

        self.assertIsNone(result)
    
    def test_bulk_promotion_records_history_for_each_student(self):
        self.client.force_login(self.staff_a)

        response = self.client.post(
            reverse("promote_class"),
            {
                "action": "promote",
                "from_class": self.class_a.id,
                "to_class": self.class_b.id,
                "class_change_reason": "End of academic session",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 2)

        self.student.refresh_from_db()
        self.second_student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_b)
        self.assertEqual(self.second_student.school_class, self.class_b)

        self.assertEqual(
            StudentClassHistory.objects.filter(
                student__in=[self.student, self.second_student],
                change_type=StudentClassHistory.ChangeType.PROMOTION,
                reason="End of academic session",
                changed_by=self.staff_a,
            ).count(),
            2,
        )

    def test_graduation_does_not_create_class_history(self):
        self.client.force_login(self.staff_a)

        response = self.client.post(
            reverse("promote_class"),
            {
                "action": "graduate",
                "from_class": self.class_a.id,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["count"], 2)

        for student in [self.student, self.second_student]:
            student.refresh_from_db()

            self.assertEqual(student.school_class, self.class_a)
            self.assertEqual(student.admission_status, "GRADUATED")
            self.assertFalse(student.is_active)

        self.assertEqual(
            StudentClassHistory.objects.filter(
                student__in=[self.student, self.second_student]
            ).count(),
            0,
        )
    
    def test_failed_bulk_promotion_rolls_back_entire_batch(self):
        original_service = change_student_class
        call_count = 0

        def fail_on_second_student(**kwargs):
            nonlocal call_count
            call_count += 1

            if call_count == 2:
                raise ValidationError("Simulated promotion failure.")

            return original_service(**kwargs)

        self.client.force_login(self.staff_a)

        with patch(
            "students.views.change_student_class",
            side_effect=fail_on_second_student,
        ):
            with self.assertRaises(ValidationError):
                self.client.post(
                    reverse("promote_class"),
                    {
                        "action": "promote",
                        "from_class": self.class_a.id,
                        "to_class": self.class_b.id,
                        "class_change_reason": "End of academic session",
                    },
                )

        for student in [self.student, self.second_student]:
            student.refresh_from_db()

            self.assertEqual(student.school_class, self.class_a)
            self.assertEqual(student.admission_status, "ACTIVE")
            self.assertTrue(student.is_active)

        self.assertEqual(
            StudentClassHistory.objects.filter(
                student__in=[self.student, self.second_student]
            ).count(),
            0,
        )
    
    def test_class_change_creates_history_record(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.PROMOTION,
            reason="End of academic session promotion",
        )

        self.student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_b)
        self.assertIsNotNone(history)
        self.assertEqual(history.previous_class, self.class_a)
        self.assertEqual(history.new_class, self.class_b)
        self.assertEqual(history.changed_by, self.staff_a)
        self.assertEqual(
            history.reason,
            "End of academic session promotion",
        )
        self.assertEqual(
            StudentClassHistory.objects.filter(
                student=self.student
            ).count(),
            1,
        )

    def test_same_class_request_creates_no_history(self):
        history = change_student_class(
            student=self.student,
            new_class=self.class_a,
            changed_by=self.staff_a,
            change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
        )

        self.student.refresh_from_db()

        self.assertIsNone(history)
        self.assertEqual(self.student.school_class, self.class_a)
        self.assertEqual(
            StudentClassHistory.objects.filter(
                student=self.student
            ).count(),
            0,
        )

    def test_cross_school_destination_is_rejected(self):
        with self.assertRaises(ValidationError):
            change_student_class(
                student=self.student,
                new_class=self.school_b_class,
                changed_by=self.staff_a,
                change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
            )

        self.student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_a)
        self.assertEqual(
            StudentClassHistory.objects.filter(
                student=self.student
            ).count(),
            0,
        )

    def test_staff_cannot_change_another_schools_student(self):
        with self.assertRaises(ValidationError):
            change_student_class(
                student=self.student,
                new_class=self.class_b,
                changed_by=self.staff_b,
                change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
            )

        self.student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_a)
        self.assertEqual(
            StudentClassHistory.objects.filter(
                student=self.student
            ).count(),
            0,
        )

    def test_platform_admin_can_change_student_class(self):
        platform_admin = User.objects.create_user(
            username="class_history_platform_admin",
            password="testpassword123",
            role=User.Role.PLATFORM_ADMIN,
        )

        history = change_student_class(
            student=self.student,
            new_class=self.class_b,
            changed_by=platform_admin,
            change_type=StudentClassHistory.ChangeType.CORRECTION,
            reason="Administrative correction",
        )

        self.student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_b)
        self.assertIsNotNone(history)
        self.assertEqual(history.changed_by, platform_admin)
        
    def test_admin_class_change_records_history(self):
        request = RequestFactory().post("/admin/students/student/")
        request.user = self.staff_a

        student = Student.objects.get(pk=self.student.pk)
        student.school_class = self.class_b

        student_admin = StudentAdmin(Student, admin.site)

        student_admin.save_model(
            request,
            student,
            None,
            change=True,
        )

        self.student.refresh_from_db()

        self.assertEqual(self.student.school_class, self.class_b)

        history = StudentClassHistory.objects.get(
            student=self.student
        )

        self.assertEqual(history.previous_class, self.class_a)
        self.assertEqual(history.new_class, self.class_b)
        self.assertEqual(history.changed_by, self.staff_a)
        self.assertEqual(
            history.change_type,
            StudentClassHistory.ChangeType.REASSIGNMENT,
        )
        
    def create_performance_allocation(
        self,
        subject,
        status=SubjectAllocation.Status.DRAFT,
        term=None,
    ):
        return SubjectAllocation.objects.create(
            teacher=self.teacher,
            subject=subject,
            school_class=self.class_a,
            term=term or self.term,
            status=status,
        )
        
    def test_unpublished_term_returns_unpublished_without_allocations(self):
        result = get_student_term_performance_eligibility(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertEqual(result["school_class"], self.class_a)
        self.assertTrue(result["reason"])


    def test_unpublished_term_returns_unpublished_with_draft_allocation(self):
        self.create_performance_allocation(self.subject_a)

        result = get_student_term_performance_eligibility(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertEqual(result["school_class"], self.class_a)


    def test_unpublished_term_returns_unpublished_with_partially_published_allocations(self):
        self.create_performance_allocation(
            self.subject_a,
            status=SubjectAllocation.Status.PUBLISHED,
        )

        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.DRAFT,
        )

        result = get_student_term_performance_eligibility(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertEqual(result["school_class"], self.class_a)


    def test_fully_published_allocations_return_eligible(self):
        
        self.term.is_published = True
        self.term.save(update_fields=["is_published"])
    
        self.create_performance_allocation(
            self.subject_a,
            status=SubjectAllocation.Status.PUBLISHED,
        )

        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.PUBLISHED,
        )

        result = get_student_term_performance_eligibility(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "ELIGIBLE")
        self.assertEqual(result["school_class"], self.class_a)
        self.assertEqual(result["reason"], "")
        
    def create_two_performance_terms(self):
        self.term.name = Term.TermName.SECOND
        self.term.save(update_fields=["name"])

        first_term = Term.objects.create(
            session=self.session,
            name=Term.TermName.FIRST,
            start_date=date(2026, 10, 1),
            end_date=date(2026, 10, 31),
        )

        return first_term
    
    def create_performance_scores(self, term):
        from scores.models import Score

        Score.objects.create(
            student=self.student,
            subject=self.subject_a,
            term=term,
            ca_score=20,
            exam_score=40,
            recorded_by=self.teacher,
        )

        Score.objects.create(
            student=self.student,
            subject=self.subject_b,
            term=term,
            ca_score=30,
            exam_score=50,
            recorded_by=self.teacher,
        )
        
    def create_published_performance_allocations(self, term):
        for subject in (self.subject_a, self.subject_b):
            self.create_performance_allocation(
                subject,
                status=SubjectAllocation.Status.PUBLISHED,
                term=term,
            )


    def test_cumulative_performance_returns_percentage_when_all_terms_eligible(self):
        first_term = self.create_two_performance_terms()
        
        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        self.create_performance_scores(first_term)
        self.create_performance_scores(self.term)

        self.create_published_performance_allocations(first_term)
        self.create_published_performance_allocations(self.term)

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "ELIGIBLE")
        self.assertEqual(result["percentage"], 70.0)
        self.assertEqual(
            result["relevant_terms"],
            [first_term, self.term],
        )
        self.assertIsNone(result["ineligible_term"])
        
    
    def test_cumulative_performance_returns_insufficient_data_when_no_scores_exist(self):
        first_term = self.create_two_performance_terms()

        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        # Both contributing terms are published, but no scores exist.
        self.create_published_performance_allocations(first_term)
        self.create_published_performance_allocations(self.term)

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        self.assertIsNone(result["percentage"])
        self.assertEqual(
            result["relevant_terms"],
            [first_term, self.term],
        )
        self.assertIsNone(result["ineligible_term"])
        self.assertIn("No recorded scores", result["reason"])


    def test_cumulative_performance_is_withheld_when_earlier_term_is_unpublished(self):
        first_term = self.create_two_performance_terms()

        self.create_performance_scores(first_term)
        self.create_performance_scores(self.term)

        self.create_performance_allocation(
            self.subject_a,
            term=first_term,
        )
        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.PUBLISHED,
            term=first_term,
        )

        self.create_published_performance_allocations(self.term)

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertIsNone(result["percentage"])
        self.assertEqual(result["ineligible_term"], first_term)


    def test_cumulative_performance_is_withheld_when_earlier_term_is_unverifiable(self):
        first_term = self.create_two_performance_terms()
        first_term.end_date = None
        first_term.save(update_fields=["end_date"])
        
        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        self.create_performance_scores(first_term)
        self.create_performance_scores(self.term)

        self.create_published_performance_allocations(first_term)
        self.create_published_performance_allocations(self.term)

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNVERIFIABLE")
        self.assertIsNone(result["percentage"])
        self.assertEqual(result["ineligible_term"], first_term)


    def test_cumulative_performance_is_withheld_when_target_term_is_unpublished(self):
        first_term = self.create_two_performance_terms()
        
        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.create_performance_scores(first_term)
        self.create_performance_scores(self.term)

        self.create_published_performance_allocations(first_term)

        self.create_performance_allocation(
            self.subject_a,
            term=self.term,
        )
        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.PUBLISHED,
            term=self.term,
        )

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertIsNone(result["percentage"])
        self.assertEqual(result["ineligible_term"], self.term)
        
    def test_cumulative_performance_is_withheld_when_target_term_is_unverifiable(self):
        first_term = self.create_two_performance_terms()
        
        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        # The earlier term is verifiable, but the target term has no end date.
        self.term.end_date = None
        self.term.save(update_fields=["end_date"])

        self.create_performance_scores(first_term)
        self.create_performance_scores(self.term)

        self.create_published_performance_allocations(first_term)
        self.create_published_performance_allocations(self.term)

        result = get_student_cumulative_performance(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "UNVERIFIABLE")
        self.assertIsNone(result["percentage"])
        self.assertEqual(result["ineligible_term"], self.term)
        
    def test_term_subject_performance_returns_report_card_subject_scores(self):
        first_term = self.create_two_performance_terms()
        
        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.create_published_performance_allocations(first_term)
        self.create_performance_scores(first_term)

        result = get_student_term_subject_performance(
            self.student,
            first_term,
        )

        self.assertEqual(result["status"], "ELIGIBLE")
        self.assertEqual(result["term"], first_term)

        subjects = {
            subject["subject_name"]: subject["percentage"]
            for subject in result["subjects"]
        }

        self.assertEqual(
            subjects,
            {
                self.subject_a.name: 60.0,
                self.subject_b.name: 80.0,
            },
        )
        
    def test_published_term_does_not_include_draft_allocation_subject_scores(self):
        first_term = self.create_two_performance_terms()

        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.create_performance_allocation(
            self.subject_a,
            status=SubjectAllocation.Status.PUBLISHED,
            term=first_term,
        )

        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.DRAFT,
            term=first_term,
        )

        self.create_performance_scores(first_term)

        result = get_student_term_subject_performance(
            self.student,
            first_term,
        )

        self.assertEqual(result["status"], "ELIGIBLE")

        self.assertEqual(
            [subject["subject_name"] for subject in result["subjects"]],
            [self.subject_a.name],
        )


    def test_term_subject_performance_rejects_unpublished_term(self):
        first_term = self.create_two_performance_terms()

        self.create_performance_allocation(
            self.subject_a,
            status="PUBLISHED",
            term=first_term,
        )
        self.create_performance_allocation(
            self.subject_b,
            status="DRAFT",
            term=first_term,
        )
        self.create_performance_scores(first_term)

        result = get_student_term_subject_performance(
            self.student,
            first_term,
        )

        self.assertEqual(result["status"], "UNPUBLISHED")
        self.assertEqual(result["subjects"], [])


    def test_term_subject_performance_returns_insufficient_data_without_scores(self):
        first_term = self.create_two_performance_terms()

        first_term.is_published = True
        first_term.save(update_fields=["is_published"])

        self.create_published_performance_allocations(first_term)

        result = get_student_term_subject_performance(
            self.student,
            first_term,
        )

        self.assertEqual(result["status"], "INSUFFICIENT_DATA")
        self.assertEqual(result["subjects"], [])
        
    def test_published_term_is_eligible_with_draft_allocations(self):
        self.term.is_published = True
        self.term.save(update_fields=["is_published"])

        self.create_performance_allocation(
            self.subject_a,
            status=SubjectAllocation.Status.PUBLISHED,
        )

        self.create_performance_allocation(
            self.subject_b,
            status=SubjectAllocation.Status.DRAFT,
        )

        result = get_student_term_performance_eligibility(
            self.student,
            self.term,
        )

        self.assertEqual(result["status"], "ELIGIBLE")
        self.assertEqual(result["school_class"], self.class_a)
        self.assertEqual(result["reason"], "")