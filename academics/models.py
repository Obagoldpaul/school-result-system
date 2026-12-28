from django.db import models
from django.core.exceptions import PermissionDenied, ValidationError


class AcademicSession(models.Model):
    """e.g. 2025/2026"""

    school = models.ForeignKey(
    'schools.School',
    on_delete=models.PROTECT,
    related_name='academic_sessions'
    )

    name = models.CharField(max_length=20)

    is_current = models.BooleanField(
        default=False
    )
    
    class Meta:
        unique_together = ('school', 'name')

    def save(self, *args, **kwargs):
        if self.is_current:
            AcademicSession.objects.filter(
                school=self.school
            ).exclude(
                pk=self.pk
            ).update(
                is_current=False
            )

        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Term(models.Model):

    class TermName(models.TextChoices):
        FIRST = 'FIRST', 'First Term'
        SECOND = 'SECOND', 'Second Term'
        THIRD = 'THIRD', 'Third Term'

    session = models.ForeignKey(
        AcademicSession,
        on_delete=models.CASCADE,
        related_name='terms'
    )

    name = models.CharField(
        max_length=10,
        choices=TermName.choices
    )

    is_current = models.BooleanField(
        default=False
    )

    is_published = models.BooleanField(
        default=False,
        help_text="Check this when results are ready for students to view."
    )

    start_date = models.DateField(
        null=True,
        blank=True
    )

    end_date = models.DateField(
        null=True,
        blank=True
    )

    class Meta:
        unique_together = ('session', 'name')
        
    def clean(self):
        super().clean()

        errors = {}

        if not self.session_id:
            raise ValidationError(
                "An academic term must belong to an academic session."
            )

        # Preserve existing legacy terms whose dates have not
        # been changed, even if their dates are incomplete.
        dates_unchanged = False

        if self.pk:
            original = (
                Term.objects
                .filter(pk=self.pk)
                .values("start_date", "end_date")
                .first()
            )

            if original:
                dates_unchanged = (
                    original["start_date"] == self.start_date
                    and original["end_date"] == self.end_date
                )

        # New terms must have both dates.
        # Existing incomplete terms may remain unchanged.
        if not self.start_date or not self.end_date:
            if self._state.adding or not dates_unchanged:
                errors["start_date"] = (
                    "Both the start date and end date are required."
                )

        else:
            if self.end_date < self.start_date:
                errors["end_date"] = (
                    "The end date cannot be earlier than the start date."
                )

            else:
                overlapping_terms = Term.objects.filter(
                    session__school_id=self.session.school_id,
                    start_date__isnull=False,
                    end_date__isnull=False,
                    start_date__lte=self.end_date,
                    end_date__gte=self.start_date,
                ).exclude(pk=self.pk)

                if overlapping_terms.exists():
                    errors["start_date"] = (
                        "These dates overlap with another academic term "
                        "in this school. Choose a different date range."
                    )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):

        if self.is_current:

        # Deactivate every other current term
        # belonging to the same school.
            Term.objects.filter(
                session__school=self.session.school,
                is_current=True
            ).exclude(
                pk=self.pk
            ).update(
                is_current=False
            )

        # Make this term's session the current session
        # for this school only.
            AcademicSession.objects.filter(
                school=self.session.school
            ).exclude(
                pk=self.session_id
            ).update(
                is_current=False
            )

            AcademicSession.objects.filter(
                pk=self.session_id
            ).update(
                is_current=True
            )

        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_name_display()} - {self.session}"


class SchoolSettings(models.Model):
    """
    Settings belonging to one specific school.
    """

    school = models.OneToOneField(
        'schools.School',
        on_delete=models.CASCADE,
        related_name='settings',
    )

    school_name = models.CharField(
        max_length=200
    )

    school_logo = models.ImageField(
        upload_to="school/",
        blank=True,
        null=True,
    )

    school_address = models.TextField(
        blank=True
    )

    school_phone = models.CharField(
        max_length=30,
        blank=True,
    )

    school_email = models.EmailField(
        blank=True
    )
    
    bank_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Bank where school payments should be made.",
    )

    account_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Name on the school payment account.",
    )

    account_number = models.CharField(
        max_length=20,
        blank=True,
        help_text="School bank account number for payments.",
    )

    principal_name = models.CharField(
        max_length=100,
        blank=True,
    )

    principal_signature = models.ImageField(
        upload_to="signatures/",
        blank=True,
        null=True,
    )
    
    head_teacher_name = models.CharField(
        max_length=100,
        blank=True,
    )

    head_teacher_signature = models.ImageField(
        upload_to="signatures/",
        blank=True,
        null=True,
    )
    
    primary_color = models.CharField(
        max_length=7,
        default="#1F4E79",
        help_text="Primary school colour in HEX format, e.g. #1F4E79.",
    )

    secondary_color = models.CharField(
        max_length=7,
        default="#D9EAF7",
        help_text="Secondary/accent school colour in HEX format.",
    )

    report_card_heading = models.CharField(
        max_length=200,
        default="STUDENT REPORT CARD",
    )

    school_motto = models.CharField(
        max_length=300,
        blank=True,
    )
    
    show_class_position = models.BooleanField(
        default=True,
        help_text="Show the student's class position on the report card.",
    )
    
    student_registration_enabled = models.BooleanField(
        default=True,
        help_text="Allow students to submit public registration applications.",
    )

    teacher_registration_enabled = models.BooleanField(
        default=True,
        help_text="Allow teachers to submit public registration applications.",
    )
    
    @classmethod
    def load(cls, school):
        """
        Return the settings belonging to the specified school.
        """

        if school is None:
            raise ValueError(
                "A school is required to load SchoolSettings."
            )

        return cls.objects.get(school=school)

    def delete(self, *args, **kwargs):
        raise PermissionDenied(
            "School settings cannot be deleted."
        )

    def __str__(self):
        return self.school_name