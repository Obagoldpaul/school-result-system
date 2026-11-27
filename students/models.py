from django.db import models
from django.conf import settings

from django.db import models
from django.core.exceptions import ValidationError
from core.validators import validate_image_size

class Department(models.Model):

    school = models.ForeignKey(
        'schools.School',
        on_delete=models.PROTECT,
        related_name="departments",
        null=True,
        blank=True
    )

    name = models.CharField(
        max_length=50
    )
    
    default_electives = models.ManyToManyField(
        "subjects.Subject",
        blank=True,
        related_name="default_elective_departments",
    )

    class Meta:
        unique_together = ('school', 'name')

    def __str__(self):
        return self.name

class SchoolClass(models.Model):

    class Section(models.TextChoices):
        PRE_PRIMARY = "PRE_PRIMARY", "Pre-Primary"
        PRIMARY = "PRIMARY", "Primary"
        JUNIOR_SECONDARY = "JUNIOR_SECONDARY", "Junior Secondary"
        SENIOR_SECONDARY = "SENIOR_SECONDARY", "Senior Secondary"

    school = models.ForeignKey(
        'schools.School',
        on_delete=models.PROTECT,
        related_name="classes",
        null=True,
        blank=True
    )

    name = models.CharField(
        max_length=50
    )

    section = models.CharField(
        max_length=30,
        choices=Section.choices,
        default=Section.PRIMARY,
    )
    
    is_active = models.BooleanField(
        default=True
    )

    class Meta:
        unique_together = ('school', 'name')

    def __str__(self):
        return self.name

class Student(models.Model):
    GENDER_CHOICES = [
        ("MALE", "Male"),
        ("FEMALE", "Female"),
    ]

    BLOOD_GROUPS = [
        ("A+", "A+"),
        ("A-", "A-"),
        ("B+", "B+"),
        ("B-", "B-"),
        ("AB+", "AB+"),
        ("AB-", "AB-"),
        ("O+", "O+"),
        ("O-", "O-"),
    ]

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="student_profile"
    )

    school_class = models.ForeignKey(
        SchoolClass,
        on_delete=models.PROTECT
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )

    admission_number = models.CharField(
        max_length=20,
    )

    # Learner Identification Number
    lin = models.CharField(
        max_length=30,
        unique=True,
        blank=True,
        null=True,
        verbose_name="LIN"
    )

    passport = models.ImageField(
        upload_to="students/passports/",
        blank=True,
        null=True,
        validators=[validate_image_size]
    )

    date_of_birth = models.DateField(
        blank=True,
        null=True
    )

    gender = models.CharField(
        max_length=10,
        choices=GENDER_CHOICES,
        blank=True
    )

    state_of_origin = models.CharField(
        max_length=100,
        blank=True
    )

    local_government = models.CharField(
        max_length=100,
        blank=True
    )

    nationality = models.CharField(
        max_length=100,
        default="Nigerian"
    )

    religion = models.CharField(
        max_length=50,
        blank=True
    )

    home_address = models.TextField(
        blank=True
    )

    blood_group = models.CharField(
        max_length=5,
        choices=BLOOD_GROUPS,
        blank=True
    )

    genotype = models.CharField(
        max_length=5,
        blank=True
    )

    guardian_name = models.CharField(
        max_length=100,
        blank=True
    )

    guardian_relationship = models.CharField(
        max_length=100,
        blank=True
    )

    guardian_phone = models.CharField(
        max_length=20,
        blank=True
    )

    guardian_email = models.EmailField(
        blank=True
    )

    emergency_contact_name = models.CharField(
        max_length=100,
        blank=True
    )

    emergency_contact_phone = models.CharField(
        max_length=20,
        blank=True
    )

    medical_condition = models.TextField(
        blank=True
    )

    admission_date = models.DateField(
        blank=True,
        null=True
    )

    previous_school = models.CharField(
        max_length=200,
        blank=True
    )

    admission_status = models.CharField(
        max_length=20,
        choices=[
            ("ACTIVE", "Active"),
            ("TRANSFERRED", "Transferred"),
            ("GRADUATED", "Graduated"),
            ("WITHDRAWN", "Withdrawn"),
        ],
        default="ACTIVE",
    )

    is_active = models.BooleanField(
        default=True
    )

    elective_subjects = models.ManyToManyField(
        "subjects.Subject",
        blank=True,
        limit_choices_to={"is_elective": True},
        related_name="enrolled_students"
    )

    @property
    def school(self):
        return self.user.school

    def clean(self):
        if not self.user_id:
            return

        student_school = self.user.school

        if not student_school:
            raise ValidationError(
                "The student's user account must belong to a school."
            )

        if (
            self.school_class_id
            and self.school_class.school_id != student_school.id
        ):
            raise ValidationError(
                "The student's class must belong to the same school as the student."
            )

        if (
            self.department_id
            and self.department.school_id != student_school.id
        ):
            raise ValidationError(
                "The student's department must belong to the same school as the student."
            )

    def __str__(self):
        return (
            f"{self.user.get_full_name() or self.user.username}"
            f" - {self.school_class}"
        )
        

class StudentClassHistory(models.Model):

    class ChangeType(models.TextChoices):
        PROMOTION = "PROMOTION", "Promotion"
        REASSIGNMENT = "REASSIGNMENT", "Class Reassignment"
        CORRECTION = "CORRECTION", "Class Correction"

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="class_history",
    )

    previous_class = models.ForeignKey(
        SchoolClass,
        on_delete=models.PROTECT,
        related_name="previous_student_class_history",
    )

    new_class = models.ForeignKey(
        SchoolClass,
        on_delete=models.PROTECT,
        related_name="new_student_class_history",
    )

    change_type = models.CharField(
        max_length=20,
        choices=ChangeType.choices,
    )

    reason = models.TextField(
        blank=True,
    )

    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="student_class_changes",
    )

    changed_at = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ["-changed_at"]

    def __str__(self):
        return (
            f"{self.student} - "
            f"{self.previous_class} to {self.new_class}"
        )

    def clean(self):
        super().clean()

        if not self.student_id:
            return

        student_school_id = self.student.school_class.school_id

        if self.previous_class_id and (
            self.previous_class.school_id != student_school_id
        ):
            raise ValidationError(
                "The previous class must belong to the student's school."
            )

        if self.new_class_id and (
            self.new_class.school_id != student_school_id
        ):
            raise ValidationError(
                "The new class must belong to the student's school."
            )

        if (
            self.previous_class_id
            and self.new_class_id
            and self.previous_class_id == self.new_class_id
        ):
            raise ValidationError(
                "The previous and new classes cannot be the same."
            )