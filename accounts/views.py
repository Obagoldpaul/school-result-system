from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect
from django import forms

from schools.models import School, PlatformSettings
from academics.models import SchoolSettings

from django.contrib.auth import get_user_model
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError

from registrations.models import RegistrationApplication

from .permissions import is_platform_admin
from .utils import school_subscription_access_allowed
from django.views.decorators.cache import never_cache
from django.utils.decorators import method_decorator

from django.contrib.auth.views import PasswordResetConfirmView
from django.contrib.auth.tokens import default_token_generator
from django.urls import reverse, reverse_lazy
from urllib.parse import urlencode

from django.contrib.auth.forms import PasswordResetForm
from django.contrib.auth.views import (
    LoginView,
    PasswordResetView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
)

from django.core.mail import EmailMultiAlternatives
from django.template import loader

from django.http import JsonResponse
from django.views.decorators.http import require_GET

from .permissions import user_has_permission
from .duplicate_names import find_possible_duplicate_names

def get_school_login_context(school):
    """
    Build school-branding context for authentication pages.
    """

    school_settings = None

    if school:
        try:
            school_settings = SchoolSettings.load(school)
        except SchoolSettings.DoesNotExist:
            pass

    return {
        "login_school": school,
        "login_school_settings": school_settings,
    }

@require_GET
def duplicate_name_check(request, school_id=None):
    """
    Return the number of possible same-name matches
    within the relevant school.

    Public applicants use the school resolved from their domain.
    Authenticated school users use their own school.
    Platform administrators must supply an existing school ID.
    """

    name_type = request.GET.get("type", "").strip().lower()

    if name_type not in {"student", "teacher", "admin"}:
        return JsonResponse(
            {"error": "Invalid registration type."},
            status=400,
        )

    # Platform administrator workflow
    if school_id is not None:
        if not is_platform_admin(request.user):
            return JsonResponse(
                {"error": "Permission denied."},
                status=403,
            )

        if name_type != "admin":
            return JsonResponse(
                {"error": "Invalid registration type for this school."},
                status=400,
            )

        school = get_object_or_404(School, pk=school_id)

    # Authenticated school-user workflow
    elif request.user.is_authenticated:
        if is_platform_admin(request.user):
            return JsonResponse(
                {"error": "A school must be specified."},
                status=400,
            )

        school = request.user.school

        if not school:
            return JsonResponse(
                {"error": "No school is associated with this account."},
                status=403,
            )

        if request.school and request.school.pk != school.pk:
            return JsonResponse(
                {"error": "School access mismatch."},
                status=403,
            )

        required_permission = {
            "student": "students.add",
            "teacher": "teachers.add",
        }.get(name_type)

        if not required_permission or not user_has_permission(
            request.user,
            required_permission,
        ):
            return JsonResponse(
                {"error": "Permission denied."},
                status=403,
            )

    # Public registration application workflow
    else:
        school = getattr(request, "school", None)

        if not school or name_type == "admin":
            return JsonResponse(
                {"error": "School registration is unavailable."},
                status=403,
            )

        try:
            school_settings = SchoolSettings.load(school)
        except SchoolSettings.DoesNotExist:
            return JsonResponse(
                {"error": "School registration is unavailable."},
                status=403,
            )

        registration_enabled = (
            school_settings.student_registration_enabled
            if name_type == "student"
            else school_settings.teacher_registration_enabled
        )

        if not registration_enabled:
            return JsonResponse(
                {"error": "Registration is currently unavailable."},
                status=403,
            )

    first_name = request.GET.get("first_name", "").strip()
    last_name = request.GET.get("last_name", "").strip()

    if len(first_name) > 150 or len(last_name) > 150:
        return JsonResponse(
            {"error": "Name is too long."},
            status=400,
        )

    matches = find_possible_duplicate_names(
        school=school,
        first_name=first_name,
        last_name=last_name,
    )

    user_count = len(matches["users"])
    application_count = len(matches["applications"])

    return JsonResponse({
        "has_duplicates": bool(user_count or application_count),
        "user_count": user_count,
        "application_count": application_count,
        "total_count": user_count + application_count,
    })

@require_GET
def username_availability_check(request):
    """
    Check whether a username is valid and available
    for public student or teacher registration.

    Returns availability only; never exposes matching account details.
    """

    registration_type = request.GET.get("type", "").strip().lower()

    if registration_type not in {"student", "teacher"}:
        return JsonResponse(
            {"error": "Invalid registration type."},
            status=400,
        )

    school = getattr(request, "school", None)

    if not school:
        return JsonResponse(
            {"error": "School registration is unavailable."},
            status=403,
        )

    try:
        school_settings = SchoolSettings.load(school)
    except SchoolSettings.DoesNotExist:
        return JsonResponse(
            {"error": "School registration is unavailable."},
            status=403,
        )

    registration_enabled = (
        school_settings.student_registration_enabled
        if registration_type == "student"
        else school_settings.teacher_registration_enabled
    )

    if not registration_enabled:
        return JsonResponse(
            {"error": "Registration is currently unavailable."},
            status=403,
        )

    username = request.GET.get("username", "").strip()

    if not username:
        return JsonResponse(
            {
                "valid": False,
                "available": False,
                "message": "Enter a username.",
            }
        )

    if len(username) > 150:
        return JsonResponse({
            "valid": False,
            "available": False,
            "message": "Username cannot exceed 150 characters.",
        })

    try:
        UnicodeUsernameValidator()(username)
    except ValidationError:
        return JsonResponse({
            "valid": False,
            "available": False,
            "message": "Use only letters, numbers and @/./+/-/_ characters.",
        })

    User = get_user_model()

    username_exists = (
        User.objects.filter(username__iexact=username).exists()
        or RegistrationApplication.objects.filter(
            username__iexact=username,
            status=RegistrationApplication.Status.PENDING,
        ).exists()
    )

    if username_exists:
        return JsonResponse({
            "valid": True,
            "available": False,
            "message": "This username is already taken. Please choose another.",
        })

    return JsonResponse({
        "valid": True,
        "available": True,
        "message": "Username is available.",
    })

class SchoolHubLoginView(LoginView):
    """
    Custom login view for Paul SchoolHub school users.

    School domains automatically identify the school.

    Direct school login using ?school=CODE remains supported when
    no school domain has been resolved.
    """

    template_name = "registration/login.html"

    def dispatch(self, request, *args, **kwargs):

        if request.user.is_authenticated:

            from django.contrib.auth import logout

            logout(request)

        return super().dispatch(request, *args, **kwargs)

    def get_school(self):
        """
        Determine the school for this login request.

        A resolved school domain is authoritative and takes priority
        over any ?school=CODE parameter.

        If no school domain is resolved, the existing ?school=CODE
        mechanism remains available.
        """

        # ---------------------------------------------------------
        # SCHOOL DOMAIN
        # ---------------------------------------------------------

        domain_school = getattr(self.request, "school", None)

        if domain_school:
            return domain_school

        # ---------------------------------------------------------
        # DIRECT SCHOOL LOGIN
        # ---------------------------------------------------------

        school_code = self.request.GET.get("school")

        if not school_code:
            school_code = self.request.POST.get("school")

        if not school_code:
            return None

        return School.objects.filter(
            code__iexact=school_code.strip()
        ).first()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        school = self.get_school()

        context["login_school"] = school

        if school:
            try:
                context["login_school_settings"] = SchoolSettings.load(
                    school
                )
            except SchoolSettings.DoesNotExist:
                context["login_school_settings"] = None
        else:
            context["login_school_settings"] = None

        return context

    def form_valid(self, form):

        user = form.get_user()

        # ---------------------------------------------------------
        # PLATFORM ADMINISTRATOR
        # ---------------------------------------------------------

        if is_platform_admin(user):
            messages.error(
                self.request,
                "Platform administrators must use the Paul SchoolHub "
                "platform login."
            )
            return self.form_invalid(form)

        # ---------------------------------------------------------
        # SCHOOL USER
        # ---------------------------------------------------------

        school = getattr(user, "school", None)

        if school is None:
            messages.error(
                self.request,
                "Your account is not linked to a school."
            )
            return self.form_invalid(form)

        # ---------------------------------------------------------
        # SCHOOL STATUS
        # ---------------------------------------------------------

        if not school.is_active:
            messages.error(
                self.request,
                "Your school account is currently inactive. "
                "Please contact the platform administrator."
            )
            return self.form_invalid(form)

        # ---------------------------------------------------------
        # SUBSCRIPTION STATUS
        # ---------------------------------------------------------

        if not school_subscription_access_allowed(school):
            messages.error(
                self.request,
                "Your school's subscription has expired or is inactive. "
                "Please contact your school administrator."
            )
            return self.form_invalid(form)

        # ---------------------------------------------------------
        # SCHOOL MATCHING
        # ---------------------------------------------------------

        login_school = self.get_school()

        if login_school and login_school.id != school.id:
            messages.error(
                self.request,
                "This account does not belong to the selected school."
            )
            return self.form_invalid(form)

        return super().form_valid(form)
    
    
@method_decorator(never_cache, name="dispatch")
class PlatformLoginView(LoginView):
    """
    Dedicated login page for Paul SchoolHub platform administrators.

    Only users with the PLATFORM_ADMIN role are allowed to enter
    the platform administration area.
    """

    template_name = "registration/platform_login.html"

    def dispatch(self, request, *args, **kwargs):

        # If already logged in, only allow Platform Administrators
        # to continue to the platform login flow.
        if request.user.is_authenticated:

            if request.user.role == request.user.Role.PLATFORM_ADMIN:
                return redirect("/platform/")

            # School users must log out before using the
            # Platform Administrator login.
            from django.contrib.auth import logout

            logout(request)

        return super().dispatch(request, *args, **kwargs)

    def get_success_url(self):
        return "/platform/"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        platform_settings, created = PlatformSettings.objects.get_or_create(
            pk=1
        )

        context["platform_settings"] = platform_settings

        return context

    def form_valid(self, form):
        user = form.get_user()

        if user.role != user.Role.PLATFORM_ADMIN:
            form.add_error(
                None,
                "This login is for Paul SchoolHub platform administrators only."
            )

            return self.form_invalid(form)

        if not user.is_active:
            form.add_error(
                None,
                "This platform administrator account is inactive."
            )

            return self.form_invalid(form)

        return super().form_valid(form)

class SetPasswordView(PasswordResetConfirmView):
    """
    Secure one-time password setup for newly created users.

    The token is generated with Django's default password-reset
    token generator. Once the user successfully sets a password,
    the token becomes invalid.
    """

    template_name = "registration/set_password.html"
    token_generator = default_token_generator
    success_url = reverse_lazy("login")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        # The password-reset confirmation view resolves the user
        # from the secure UID/token before rendering the page.
        school = getattr(self.user, "school", None)

        context["school"] = school
        context.update(get_school_login_context(school))

        return context

    def form_valid(self, form):
        response = super().form_valid(form)

        messages.success(
            self.request,
            "Your password has been created successfully. "
            "You can now log in.",
        )

        return response

class PlatformPasswordResetForm(PasswordResetForm):
    username = forms.CharField(
        label="Username",
        max_length=150,
        widget=forms.TextInput(attrs={
            "autocomplete": "username",
        }),
    )

    def get_users(self, email):
        """
        Return only the active account matching both username and email.
        """
        username = self.cleaned_data.get("username", "").strip()
        UserModel = get_user_model()

        matching_users = UserModel._default_manager.filter(
            username__iexact=username,
            email__iexact=email,
            is_active=True,
        )

        return (
            user
            for user in matching_users
            if user.has_usable_password()
        )

    def save(self, **kwargs):
        kwargs["domain_override"] = "paulschoolhub.com.ng"
        kwargs["use_https"] = True
        kwargs.setdefault(
            "from_email",
            "Paul SchoolHub <noreply@paulschoolhub.com.ng>",
        )
        return super().save(**kwargs)

    def send_mail(
        self,
        subject_template_name,
        email_template_name,
        context,
        from_email,
        to_email,
        html_email_template_name=None,
    ):
        user = context["user"]
        school = getattr(user, "school", None)
        subject = loader.render_to_string(subject_template_name, context)
        subject = "".join(subject.splitlines())
        body = loader.render_to_string(email_template_name, context)

        if school:
            sender_name = f"{school.name} via Paul SchoolHub"
        else:
            sender_name = "Paul SchoolHub"

        email_message = EmailMultiAlternatives(
            subject=subject,
            body=body,
            from_email=(
                f"{sender_name} <noreply@paulschoolhub.com.ng>"
            ),
            to=[to_email],
            cc=["noreply@paulschoolhub.com.ng"],
            headers=(
                {"Reply-To": school.email}
                if school and school.email
                else {}
            ),
        )

        if html_email_template_name is not None:
            html_email = loader.render_to_string(
                html_email_template_name,
                context,
            )
            email_message.attach_alternative(html_email, "text/html")

        try:
            email_message.send()
        except Exception:
            import logging
            logging.getLogger(__name__).exception(
                "Failed to send password reset email to user %s",
                user.pk,
            )


    


class PasswordResetRequestView(PasswordResetView):
    """
    Start the password-reset process for a user.

    Reset links always use the Paul SchoolHub platform domain,
    regardless of the school domain used to request the reset.
    """

    template_name = "registration/password_reset.html"
    email_template_name = "registration/password_reset_email.txt"
    subject_template_name = "registration/password_reset_subject.txt"
    form_class = PlatformPasswordResetForm
    
    def get_school(self):
        """
        Resolve the school using the same priority as the login view.
        """

        domain_school = getattr(self.request, "school", None)

        if domain_school:
            return domain_school

        school_code = self.request.GET.get("school")

        if not school_code:
            school_code = self.request.POST.get("school")

        if not school_code:
            return None

        return School.objects.filter(
            code__iexact=school_code.strip()
        ).first()
        
    def get_success_url(self):
        url = reverse("password_reset_done")

        school = self.get_school()

        if school:
            query_string = urlencode({"school": school.code})
            return f"{url}?{query_string}"

        return url

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        school = self.get_school()

        context.update(get_school_login_context(school))

        return context
    

class SchoolPasswordResetDoneView(PasswordResetDoneView):
    template_name = "registration/password_reset_done.html"

    def get_school(self):
        """
        Resolve the school using the same priority as the login view.
        """

        domain_school = getattr(self.request, "school", None)

        if domain_school:
            return domain_school

        school_code = self.request.GET.get("school")

        if not school_code:
            return None

        return School.objects.filter(
            code__iexact=school_code.strip()
        ).first()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)

        school = self.get_school()

        context.update(get_school_login_context(school))

        return context