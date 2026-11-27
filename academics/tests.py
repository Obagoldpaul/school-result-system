from django.test import TestCase

# Create your tests here.
from io import BytesIO

from django.core.exceptions import ValidationError
from academics.models import AcademicSession, Term

from academics.utils import (
    get_term_order,
    get_term_chronology_key,
    sort_terms_chronologically,
    sort_sessions_chronologically,
)

from PIL import Image
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase

from academics.forms import SchoolSettingsForm
from schools.models import School, SubscriptionPackage, SchoolSubscription
from django.utils import timezone


class SchoolLogoOptimizationTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Logo Test School",
            code="LOGO-001",
        )

        self.package = SubscriptionPackage.objects.get(
            name=SubscriptionPackage.PackageType.PREMIUM,
        )

        SchoolSubscription.objects.create(
            school=self.school,
            package=self.package,
            start_date=timezone.now().date(),
        )

    def create_large_logo(self):
        image = Image.new(
            "RGB",
            (2400, 1800),
            "white",
        )

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=95,
        )

        return SimpleUploadedFile(
            "large-school-logo.jpg",
            output.getvalue(),
            content_type="image/jpeg",
        )

    def test_school_logo_is_optimized_before_validation(self):
        uploaded_logo = self.create_large_logo()

        form = SchoolSettingsForm(
            data={
                "school_name": "Logo Test School",
                "school_address": "Test Address",
                "school_phone": "08000000000",
                "school_email": "school@example.com",
                "primary_color": "#ffc837",
                "secondary_color": "#201e1e",
                "report_card_heading": "School Report",
            },
            files={
                "school_logo": uploaded_logo,
            },
            school=self.school,
        )

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        optimized = form.cleaned_data["school_logo"]

        optimized.seek(0)

        image = Image.open(optimized)

        self.assertLessEqual(
            image.width,
            1600,
        )

        self.assertLessEqual(
            image.height,
            1600,
        )

        self.assertLessEqual(
            optimized.size,
            2 * 1024 * 1024,
        )
        
class PrincipalSignatureOptimizationTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Signature Test School",
            code="SIGN-001",
        )

        self.package = SubscriptionPackage.objects.get(
            name=SubscriptionPackage.PackageType.PREMIUM,
        )

        SchoolSubscription.objects.create(
            school=self.school,
            package=self.package,
            start_date=timezone.now().date(),
        )

    def create_large_signature(self):
        image = Image.new(
            "RGB",
            (2400, 1800),
            "white",
        )

        output = BytesIO()

        image.save(
            output,
            format="JPEG",
            quality=95,
        )

        return SimpleUploadedFile(
            "large-principal-signature.jpg",
            output.getvalue(),
            content_type="image/jpeg",
        )

    def test_principal_signature_is_optimized_before_validation(self):
        uploaded_signature = self.create_large_signature()

        form = SchoolSettingsForm(
            data={
                "school_name": "Signature Test School",
                "school_address": "Test Address",
                "school_phone": "08000000000",
                "school_email": "school@example.com",
                "primary_color": "#ffc837",
                "secondary_color": "#201e1e",
                "report_card_heading": "School Report",
            },
            files={
                "principal_signature": uploaded_signature,
            },
            school=self.school,
        )

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        optimized = form.cleaned_data["principal_signature"]

        optimized.seek(0)

        image = Image.open(optimized)

        self.assertLessEqual(
            image.width,
            1600,
        )

        self.assertLessEqual(
            image.height,
            1600,
        )

        self.assertLessEqual(
            optimized.size,
            2 * 1024 * 1024,
        )
        

class TermChronologyValidationTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Chronology Test School",
            code="CHRONO-001",
        )

        self.first_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        self.second_session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

    def test_new_term_requires_both_dates(self):
        term = Term(
            session=self.first_session,
            name=Term.TermName.FIRST,
        )

        with self.assertRaises(ValidationError):
            term.full_clean()

    def test_end_date_cannot_precede_start_date(self):
        term = Term(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-08-31",
        )

        with self.assertRaises(ValidationError):
            term.full_clean()

    def test_overlapping_dates_across_sessions_are_rejected(self):
        Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        overlapping_term = Term(
            session=self.second_session,
            name=Term.TermName.FIRST,
            start_date="2025-12-01",
            end_date="2026-03-30",
        )

        with self.assertRaises(ValidationError):
            overlapping_term.full_clean()

    def test_non_overlapping_dates_across_sessions_are_allowed(self):
        Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        next_term = Term(
            session=self.second_session,
            name=Term.TermName.FIRST,
            start_date="2025-12-16",
            end_date="2026-03-30",
        )

        next_term.full_clean()

    def test_existing_incomplete_term_can_remain_unchanged(self):
        legacy_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
        )

        legacy_term.full_clean()
        
class AcademicChronologyUtilityTests(TestCase):

    def setUp(self):
        self.school = School.objects.create(
            name="Chronology Utility School",
            code="CHRONO-UTIL-001",
        )

        self.first_session = AcademicSession.objects.create(
            school=self.school,
            name="2025/2026",
        )

        self.second_session = AcademicSession.objects.create(
            school=self.school,
            name="2026/2027",
        )

    def test_terms_are_ordered_by_actual_dates_across_sessions(self):
        second_term = Term.objects.create(
            session=self.second_session,
            name=Term.TermName.FIRST,
            start_date="2026-01-05",
            end_date="2026-03-30",
        )

        first_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.SECOND,
            start_date="2025-12-16",
            end_date="2026-01-04",
        )

        terms = Term.objects.filter(
            session__school=self.school,
        )

        ordered = sort_terms_chronologically(terms)

        self.assertEqual(
            [term.pk for term in ordered],
            [first_term.pk, second_term.pk],
        )

    def test_incomplete_terms_use_session_and_term_order(self):
        third_term = Term.objects.create(
            session=self.second_session,
            name=Term.TermName.THIRD,
        )

        first_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
        )

        second_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.SECOND,
        )

        ordered = sort_terms_chronologically(
            Term.objects.filter(session__school=self.school)
        )

        self.assertEqual(
            [term.pk for term in ordered],
            [
                first_term.pk,
                second_term.pk,
                third_term.pk,
            ],
        )

    def test_incomplete_terms_come_after_complete_terms(self):
        dated_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        incomplete_term = Term.objects.create(
            session=self.second_session,
            name=Term.TermName.FIRST,
        )

        ordered = sort_terms_chronologically(
            Term.objects.filter(session__school=self.school)
        )

        self.assertEqual(
            [term.pk for term in ordered],
            [dated_term.pk, incomplete_term.pk],
        )

    def test_sessions_are_ordered_by_earliest_term_date(self):
        Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        Term.objects.create(
            session=self.second_session,
            name=Term.TermName.FIRST,
            start_date="2026-01-05",
            end_date="2026-03-30",
        )

        ordered = sort_sessions_chronologically(
            AcademicSession.objects.filter(school=self.school)
        )

        self.assertEqual(
            [session.pk for session in ordered],
            [
                self.first_session.pk,
                self.second_session.pk,
            ],
        )

    def test_sessions_without_complete_dates_come_last(self):
        Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
            start_date="2025-09-01",
            end_date="2025-12-15",
        )

        ordered = sort_sessions_chronologically(
            AcademicSession.objects.filter(school=self.school)
        )

        self.assertEqual(
            ordered[-1].pk,
            self.second_session.pk,
        )

    def test_terms_from_different_schools_are_rejected(self):
        another_school = School.objects.create(
            name="Another Chronology School",
            code="CHRONO-UTIL-002",
        )

        another_session = AcademicSession.objects.create(
            school=another_school,
            name="2025/2026",
        )

        first_term = Term.objects.create(
            session=self.first_session,
            name=Term.TermName.FIRST,
        )

        another_term = Term.objects.create(
            session=another_session,
            name=Term.TermName.FIRST,
        )

        with self.assertRaises(ValueError):
            sort_terms_chronologically(
                [first_term, another_term]
            )

    def test_sessions_from_different_schools_are_rejected(self):
        another_school = School.objects.create(
            name="Another Chronology School",
            code="CHRONO-UTIL-003",
        )

        another_session = AcademicSession.objects.create(
            school=another_school,
            name="2025/2026",
        )

        with self.assertRaises(ValueError):
            sort_sessions_chronologically(
                [self.first_session, another_session]
            )