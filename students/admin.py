from django.contrib import admin

from .models import Department, SchoolClass, Student, StudentClassHistory
from .services import change_student_class


admin.site.register(Department)
admin.site.register(SchoolClass)


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):

    def save_model(self, request, obj, form, change):

        if not change:
            super().save_model(request, obj, form, change)
            return

        existing_student = Student.objects.get(pk=obj.pk)
        previous_class_id = existing_student.school_class_id
        requested_class = obj.school_class

        if previous_class_id == requested_class.pk:
            super().save_model(request, obj, form, change)
            return

        obj.school_class_id = previous_class_id

        super().save_model(request, obj, form, change)

        change_student_class(
            student=obj,
            new_class=requested_class,
            changed_by=request.user,
            change_type=StudentClassHistory.ChangeType.REASSIGNMENT,
            reason="Class reassignment through Django Admin.",
        )