from academics.utils import get_term_order


def get_class_results(school_class, term):
    """
    Returns a list of dicts, one per student, with total score,
    average, and position — sorted by total score descending.
    """
    if school_class.school_id != term.session.school_id:
        return []

    from students.models import Student
    from .models import Score

    students = Student.objects.filter(
        school_class=school_class,
        is_active=True
    )

    results = []

    for student in students:
        scores = Score.objects.filter(
            student=student,
            term=term
        )

        if not scores.exists():
            continue

        total = sum(s.total_score for s in scores)
        average = total / scores.count()

        results.append({
            'student': student,
            'scores': scores,
            'total': total,
            'average': round(average, 2),
        })

    results.sort(
        key=lambda r: r['total'],
        reverse=True
    )

    for index, result in enumerate(results, start=1):
        result['position'] = index

    return results


def get_report_card_rows(student, term):
    """
    Returns report-card rows for subjects currently assigned
    to the student's class for the relevant term.
    Parent/child subjects are combined where applicable.
    """
    if student.school_class.school_id != term.session.school_id:
        return []

    from students.services import get_student_class_at_term_end
    from subjects.models import ClassSubject
    from .models import Score
    from allocations.models import SubjectAllocation

    historical_class = get_student_class_at_term_end(student, term)

    if historical_class is None:
        return []

    assigned_subject_ids = ClassSubject.objects.filter(
        school_class=historical_class,
    ).values_list("subject_id", flat=True)
    
    published_subject_ids = SubjectAllocation.objects.filter(
        school_class=historical_class,
        term=term,
        status=SubjectAllocation.Status.PUBLISHED,
    ).values_list("subject_id", flat=True)

    all_scores = Score.objects.filter(
        student=student,
        term=term,
        subject_id__in=assigned_subject_ids,
    ).filter(
        subject_id__in=published_subject_ids,
    ).select_related(
        "subject",
        "subject__parent",
    )

    standalone_rows = []
    parent_groups = {}

    for score in all_scores:
        subject = score.subject

        if subject.parent:
            parent_groups.setdefault(
                subject.parent,
                [],
            ).append(score)
        else:
            standalone_rows.append({
                "subject_name": subject.name,
                "code": subject.code,
                "ca_score": score.ca_score,
                "exam_score": score.exam_score,
                "total_score": score.total_score,
                "grade": score.grade,
            })

    combined_rows = []

    for parent_subject, child_scores in parent_groups.items():
        count = len(child_scores)

        avg_ca = sum(
            score.ca_score for score in child_scores
        ) / count

        avg_exam = sum(
            score.exam_score for score in child_scores
        ) / count

        avg_total = avg_ca + avg_exam

        combined_rows.append({
            "subject_name": parent_subject.name,
            "code": parent_subject.code,
            "ca_score": round(avg_ca, 2),
            "exam_score": round(avg_exam, 2),
            "total_score": round(avg_total, 2),
            "grade": _grade_from_total(avg_total),
        })

    return standalone_rows + combined_rows


def get_cumulative_report_rows(student, term):
    """
    Returns cumulative report rows across terms in the same session.
    """
    if student.school_class.school_id != term.session.school_id:
        return [], []
    from academics.models import Term

    current_order = get_term_order(term)

    terms_in_session = Term.objects.filter(
        session=term.session
    )

    relevant_terms = sorted(
        [
            t for t in terms_in_session
            if get_term_order(t) <= current_order
        ],
        key=get_term_order
    )
    
    from allocations.models import SubjectAllocation
    from students.services import get_student_class_at_term_end

    historical_class = get_student_class_at_term_end(student, term)

    published_subject_names = set()

    if historical_class is not None:
        published_allocations = SubjectAllocation.objects.filter(
            school_class=historical_class,
            term=term,
            status=SubjectAllocation.Status.PUBLISHED,
        ).select_related(
            "subject",
            "subject__parent",
        )

        published_subject_names = {
            allocation.subject.parent.name
            if allocation.subject.parent_id
            else allocation.subject.name
            for allocation in published_allocations
        }

    subject_totals = {}
    subject_code = {}
    current_term_detail = {}

    for t in relevant_terms:

        term_rows = get_report_card_rows(
            student,
            t
        )

        for row in term_rows:

            key = row['subject_name']

            subject_code[key] = row['code']

            subject_totals.setdefault(
                key,
                {}
            )[t.id] = row['total_score']

            if t.id == term.id:
                current_term_detail[key] = {
                    'ca_score': row['ca_score'],
                    'exam_score': row['exam_score'],
                }

    rows = []

    for subject_name, term_scores in subject_totals.items():
        
        if subject_name not in published_subject_names:
            continue

        term_values = [
            term_scores.get(t.id)
            for t in relevant_terms
        ]

        available_values = [
            value for value in term_values
            if value is not None
        ]

        cumulative_average = (
            round(
                sum(available_values) / len(available_values),
                2
            )
            if available_values
            else 0
        )

        detail = current_term_detail.get(
            subject_name,
            {}
        )

        grade = _grade_from_total(
            cumulative_average
        )

        rows.append({
            'subject_name': subject_name,
            'code': subject_code[subject_name],
            'ca_score': detail.get('ca_score', '-'),
            'exam_score': detail.get('exam_score', '-'),
            'term_scores': term_values,
            'average': cumulative_average,
            'grade': grade,
            'remark': _remark_from_grade(grade),
        })

    return rows, relevant_terms


def _grade_from_total(total):
    if total >= 75:
        return 'A1'
    elif total >= 70:
        return 'B2'
    elif total >= 65:
        return 'B3'
    elif total >= 60:
        return 'C4'
    elif total >= 55:
        return 'C5'
    elif total >= 50:
        return 'C6'
    elif total >= 45:
        return 'D7'
    elif total >= 40:
        return 'E8'
    else:
        return 'F9'


def _remark_from_grade(grade):
    remarks = {
        'A1': 'Excellent',
        'B2': 'Very Good',
        'B3': 'Very Good',
        'C4': 'Good',
        'C5': 'Good',
        'C6': 'Credit',
        'D7': 'Fair',
        'E8': 'Pass',
        'F9': 'Fail',
    }

    return remarks.get(grade, '-')