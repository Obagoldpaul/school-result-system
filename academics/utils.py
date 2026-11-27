from datetime import date


TERM_ORDER = {
    "FIRST": 1,
    "SECOND": 2,
    "THIRD": 3,
}


def get_term_order(term):
    """
    Returns the numeric order of a term within an academic session.
    """
    return TERM_ORDER.get(term.name, 0)


def _validate_same_school(items, school_id_getter):
    """
    Prevents chronology comparisons across different schools.
    """
    school_ids = {
        school_id_getter(item)
        for item in items
    }

    if len(school_ids) > 1:
        raise ValueError(
            "Academic chronology cannot mix records from different schools."
        )


def get_term_chronology_key(term):
    """
    Returns a chronological sorting key for an academic term.

    Terms with complete dates are ordered by start date.
    Terms with incomplete dates come afterwards and use
    session name and term order as a fallback.
    """
    session = term.session

    has_complete_dates = (
        term.start_date is not None
        and term.end_date is not None
    )

    if has_complete_dates:
        return (
            0,
            term.start_date,
            "",
            get_term_order(term),
            term.pk or 0,
        )

    return (
        1,
        date.max,
        session.name,
        get_term_order(term),
        term.pk or 0,
    )


def sort_terms_chronologically(terms):
    """
    Sorts academic terms from oldest to newest.

    Accepts a Django queryset or an iterable of terms.
    All terms must belong to the same school.
    """
    terms = list(terms)

    _validate_same_school(
        terms,
        lambda term: term.session.school_id,
    )

    return sorted(
        terms,
        key=get_term_chronology_key,
    )


def sort_sessions_chronologically(sessions):
    """
    Sorts academic sessions from oldest to newest using
    the earliest complete term start date in each session.

    Sessions without complete term dates come afterwards
    and are ordered by session name.

    All sessions must belong to the same school.
    """
    sessions = list(sessions)

    _validate_same_school(
        sessions,
        lambda session: session.school_id,
    )

    def session_chronology_key(session):
        complete_start_dates = [
            term.start_date
            for term in session.terms.all()
            if term.start_date is not None
            and term.end_date is not None
        ]

        if complete_start_dates:
            return (
                0,
                min(complete_start_dates),
                "",
                session.pk or 0,
            )

        return (
            1,
            date.max,
            session.name,
            session.pk or 0,
        )

    return sorted(
        sessions,
        key=session_chronology_key,
    )