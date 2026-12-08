import os
from django.conf import settings
from django.utils import timezone
from django.core.mail import send_mail



def log_audit(request, action, actor_type, actor_id, actor_name=None, object_type=None, object_id=None, message=None):
    """
    Logs an audit trail entry.
    """
    from .models import AuditLog

    # Get Client IP
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip_address = x_forwarded_for.split(',')[0]
    else:
        ip_address = request.META.get('REMOTE_ADDR')

    # Get User Agent
    user_agent = request.META.get('HTTP_USER_AGENT', '')

    AuditLog.objects.create(
        action=action,
        actor_type=actor_type,
        actor_id=actor_id or '',
        actor_name=actor_name or '',
        object_type=object_type or '',
        object_id=object_id or '',
        ip_address=ip_address,
        user_agent=user_agent,
        message=message or '',
        timestamp=timezone.now()
    )


def send_parent_notification_email(student, remark_types, staff_name):
    """
    Send email notification to parent about student discipline remarks.
    
    Args:
        student: Student object
        remark_types: List of remark type display names
        staff_name: Name of staff who recorded the remarks
    
    Returns:
        bool: True if email sent successfully, False otherwise
    """
    import logging
    from django.template.loader import render_to_string
    from django.utils.html import strip_tags
    from django.core.mail import EmailMultiAlternatives

    logger = logging.getLogger(__name__)

    try:
        # Get parent email from student's personal info
        parent_email = None
        if hasattr(student, 'personalinfo') and student.personalinfo:
            parent_email = student.personalinfo.parent_email
        
        if not parent_email:
            logger.warning(f"No parent email found for student {student.roll_number}")
            return False
        
        # Prepare email content
        subject = f"Student Discipline Notification - {student.student_name}"
        
        # Context for the template
        context = {
            'student_name': student.student_name,
            'roll_number': student.roll_number,
            'program': student.program_level,
            'semester': student.current_semester,
            'remark_types': remark_types,
            'date': timezone.now().strftime('%d-%m-%Y'),
            'staff_name': staff_name,
        }

        # Render HTML content
        html_content = render_to_string('emails/student_remark_notification.html', context)
        # Create plain text alternative
        text_content = strip_tags(html_content)
        
        # Create Email object
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[parent_email]
        )
        email.attach_alternative(html_content, "text/html")
        
        # Send
        email.send(fail_silently=False)
        
        logger.info(f"Email sent successfully to {parent_email}")
        return True
        
    except Exception as e:
        logger.error(f"Error sending email: {e}")
        return False

def send_staff_email_notification(staff, subject, message):
    """
    Send a simple email notification to a staff member.
    """
    import logging
    from django.core.mail import send_mail
    from django.conf import settings

    logger = logging.getLogger(__name__)

    if not staff.email:
        logger.warning(f"No email found for staff {staff.staff_id}")
        return False

    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[staff.email],
            fail_silently=False,
        )
        logger.info(f"Email sent successfully to {staff.email}")
        return True
    except Exception as e:
        logger.error(f"Error sending staff email to {staff.email}: {e}")
        return False

def send_attendance_deficit_email(student, month_name, percentage, total_hours, attended_hours, staff_name):
    """
    Send low attendance alert email.
    """
    import logging
    from django.template.loader import render_to_string
    from django.utils.html import strip_tags
    from django.core.mail import EmailMultiAlternatives

    logger = logging.getLogger(__name__)

    try:
        parent_email = None
        if hasattr(student, 'personalinfo') and student.personalinfo:
            parent_email = student.personalinfo.parent_email
        
        if not parent_email:
            return False

        subject = f"Low Attendance Alert - {student.student_name} - {month_name}"
        
        context = {
            'student_name': student.student_name,
            'roll_number': student.roll_number,
            'program': student.program_level,
            'semester': student.current_semester,
            'month_name': month_name,
            'percentage': percentage,
            'total_hours': total_hours,
            'attended_hours': attended_hours,
            'staff_name': staff_name,
        }

        html_content = render_to_string('emails/attendance_deficit_notification.html', context)
        text_content = strip_tags(html_content)

        email = EmailMultiAlternatives(
            subject=subject,
            body=text_content,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[parent_email]
        )
        email.attach_alternative(html_content, "text/html")
        email.send(fail_silently=False)
        return True

    except Exception as e:
        logger.error(f"Error sending attendance email: {e}")
        return False

# --- Push Notification Helper ---
def send_push_notification(student, title, body, url=None):
    """
    Sends a web push notification to a specific student using their roll number group.
    """
    try:
        from webpush import send_group_notification
        
        group_name = f"student_{student.roll_number}"
        payload = {
            "head": title,
            "title": title, # Redundant key for compatibility with some Service Workers
            "body": body,
            "icon": "/static/imgs/annamalai.png", 
            "badge": "/static/imgs/annamalai.png",
            "url": url if url else "/students/dashboard/"
        }
        # TTL 86400 = 24 hours
        send_group_notification(group_name=group_name, payload=payload, ttl=86400)
        return True
    except Exception as e:
        print(f"Push Notification Failed for {student.roll_number}: {e}")
        return False

def send_staff_notification(staff, title, body, url=None, notification_type='general'):
    """
    Saves an in-app notification in the database and sends a web push notification to the staff member.
    """
    if not staff:
        return False

    try:
        from .models import StaffNotification
        StaffNotification.objects.create(
            staff=staff,
            title=title,
            message=body,
            url=url or '/staffs/',
            notification_type=notification_type
        )
    except Exception as e:
        print(f"Error saving StaffNotification for {staff.staff_id}: {e}")

    try:
        from webpush import send_group_notification
        
        group_name = f"staff_{staff.staff_id}"
        payload = {
            "head": title,
            "title": title,
            "body": body,
            "icon": "/static/imgs/annamalai.png",
            "badge": "/static/imgs/aublack.png",
            "url": url if url else "/staffs/"
        }
        send_group_notification(group_name=group_name, payload=payload, ttl=86400)
    except Exception as e:
        print(f"Push Notification Failed for Staff {staff.staff_id}: {e}")

    return True

def get_risk_metrics(subject):
    """
    Returns a list of students considered 'at risk' for a given subject.
    Risk factors include Low Attendance (<75%) and Low Internal Marks (<25).
    """
    from students.models import Student, StudentAttendance, StudentMarks

    # Get students in the current semester for the subject
    students = Student.objects.filter(current_semester=subject.semester)
    holiday_dates = get_calendar_holiday_dates()
    risk_list = []

    for student in students:
        risk_factors = []
        
        # Calculate Attendance (excluding Holidays and Academic Calendar holiday dates)
        attendances = StudentAttendance.objects.filter(student=student, subject=subject).exclude(status='Holiday')
        if holiday_dates:
            attendances = attendances.exclude(date__in=holiday_dates)
        total_classes = attendances.count()
        if total_classes > 0:
            presents = attendances.filter(status__in=['Present', 'OD']).count()
            attendance_percentage = round((presents / total_classes) * 100, 2)
        else:
            attendance_percentage = 100.0  # Safe default if no classes held

        if attendance_percentage < 75.0 and total_classes > 0:
            risk_factors.append("Low Attendance (<75%)")

        # Check Marks
        internal_marks = "N/A"
        marks_obj = StudentMarks.objects.filter(student=student, subject=subject).first()
        if marks_obj:
            if marks_obj.internal_marks is not None:
                internal_marks = marks_obj.internal_marks
                # Flag if internals are low (e.g. < 25)
                if marks_obj.internal_marks < 25:
                    risk_factors.append("Low Internal Marks")
            else:
                # Check mid-term tests as indicators if internals aren't finalized
                if marks_obj.test1_marks is not None and marks_obj.test1_marks < 25:
                    risk_factors.append("Low Test 1 Marks")
                if marks_obj.test2_marks is not None and marks_obj.test2_marks < 25:
                    risk_factors.append("Low Test 2 Marks")

        # If any risk factors are found, add to the risk list
        if risk_factors:
            risk_list.append({
                'name': student.student_name,
                'roll_number': student.roll_number,
                'current_semester': student.current_semester,
                'attendance_percentage': attendance_percentage,
                'internal_marks': internal_marks,
                'risk_factors': risk_factors
            })

    return risk_list


def get_calendar_holiday_dates():
    """Return a set of all dates marked as Holiday in the Academic Calendar."""
    from .models import AcademicCalendarOverride
    return set(
        AcademicCalendarOverride.objects.filter(day_type='Holiday').values_list('date', flat=True)
    )


def get_effective_day_order(date_obj):
    """
    Returns (day_name, is_holiday, is_working_override, override_obj) for a given date.
    Checks AcademicCalendarOverride for declared Holidays or Working Days (with optional Day Order).
    """
    import datetime
    from .models import AcademicCalendarOverride

    if isinstance(date_obj, str):
        try:
            date_obj = datetime.datetime.strptime(date_obj, '%Y-%m-%d').date()
        except ValueError:
            date_obj = datetime.date.today()
    elif hasattr(date_obj, 'date') and callable(date_obj.date):
        date_obj = date_obj.date()

    override = AcademicCalendarOverride.objects.filter(date=date_obj).first()
    standard_day_name = date_obj.strftime('%A')

    if override:
        if override.day_type == 'Holiday':
            return standard_day_name, True, False, override
        elif override.day_type == 'WorkingDay':
            if override.day_order:
                return override.day_order, False, True, override
            return standard_day_name, False, (date_obj.weekday() >= 5), override

    return standard_day_name, False, False, None


def sync_calendar_holiday_attendance(dates, mark_scheduled_slots=True):
    """
    Synchronizes StudentAttendance when dates are declared as Holiday in the Academic Calendar:
    1. Converts any existing non-Holiday StudentAttendance records on `dates` to status='Holiday'.
    2. When `mark_scheduled_slots` is True, for each date <= today, marks scheduled timetable
       slots as 'Holiday' for enrolled students in that semester/batch so reports and calendars
       explicitly reflect 'Holiday'.
    Returns (updated_count, created_count).
    """
    import datetime
    from django.db.models import Q
    from students.models import Student, StudentAttendance
    from .models import Timetable

    if not dates:
        return 0, 0

    date_list = sorted(set(dates))
    today = timezone.localtime(timezone.now()).date()

    updated_count = (
        StudentAttendance.objects.filter(date__in=date_list)
        .exclude(status='Holiday')
        .update(status='Holiday')
    )

    created_count = 0
    if not mark_scheduled_slots:
        return updated_count, created_count

    PERIOD_TIMES = {
        1: (datetime.time(8, 30), datetime.time(9, 30)),
        2: (datetime.time(9, 30), datetime.time(10, 30)),
        3: (datetime.time(10, 40), datetime.time(11, 40)),
        4: (datetime.time(11, 40), datetime.time(12, 40)),
        5: (datetime.time(13, 30), datetime.time(14, 30)),
        6: (datetime.time(14, 30), datetime.time(15, 30)),
        7: (datetime.time(15, 30), datetime.time(16, 30)),
    }

    eligible_dates = [d for d in date_list if d <= today]
    if not eligible_dates:
        return updated_count, created_count

    students_by_sem = {}
    for st in Student.objects.filter(current_semester__gte=1, current_semester__lte=8).only('roll_number', 'current_semester', 'lab_batch'):
        students_by_sem.setdefault(st.current_semester, []).append(st)

    for d in eligible_dates:
        day_name = d.strftime('%A')
        if day_name not in ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'):
            continue

        tt_slots = filter_active_timetable_qs(
            Timetable.objects.filter(day=day_name, subject__isnull=False).select_related('subject'),
            target_date=d,
        )
        seen_slot = set()
        for slot in tt_slots:
            start_t, end_t = PERIOD_TIMES.get(slot.period, (None, None))
            slot_key = (slot.subject_id, slot.batch, start_t)
            if slot_key in seen_slot:
                continue
            seen_slot.add(slot_key)

            sem_students = students_by_sem.get(slot.semester, [])
            for st in sem_students:
                if slot.batch in ('A', 'B') and st.lab_batch != slot.batch:
                    continue
                if slot.subject.assigned_batch in ('A', 'B') and st.lab_batch != slot.subject.assigned_batch:
                    continue
                if StudentAttendance.objects.filter(student=st, subject=slot.subject, date=d).exists():
                    continue
                StudentAttendance.objects.create(
                    student=st,
                    subject=slot.subject,
                    date=d,
                    time=start_t,
                    end_time=end_t,
                    status='Holiday',
                )
                created_count += 1

    return updated_count, created_count


def compute_academic_calendar_rows(entries):
    """
    Given AcademicCalendarOverride entries (in any order), sort chronologically and attach
    cumulative working day numbers (1, 2, 3, ...; None for Holidays) matching the official
    Academic Calendar format.
    """
    sorted_entries = sorted(entries, key=lambda e: e.date)
    working_counter = 0
    rows = []
    for entry in sorted_entries:
        if entry.day_type == 'Holiday':
            w_num = None
        else:
            working_counter += 1
            w_num = working_counter

        particulars = (entry.title or '').strip()
        if entry.day_type == 'Holiday' and not particulars:
            particulars = 'Holiday'
        elif entry.day_type == 'WorkingDay' and entry.day_order:
            order_label = f"{entry.day_order} Order"
            if order_label.lower() not in particulars.lower():
                particulars = f"{particulars} - {order_label}" if particulars else order_label

        rows.append({
            'entry': entry,
            'date': entry.date,
            'day_name': entry.date.strftime('%A'),
            'particulars': particulars,
            'working_day_number': w_num,
            'is_holiday': entry.day_type == 'Holiday',
        })
    return rows


def auto_unpublish_expired_timetables(today_date=None):
    """
    Automatically unpublishes timetables whose effective `to_date` has passed (`to_date < today_date`),
    so expired timetables behave identically to manually unpublished timetables everywhere.
    Preserves historical PublishedTimetableVersion rows in Version History (marks expired active ones inactive).
    """
    import datetime
    from .models import Timetable, PublishedTimetableVersion, SemesterSetting

    if today_date is None:
        today_date = timezone.localtime(timezone.now()).date()
    elif isinstance(today_date, datetime.datetime):
        today_date = today_date.date()

    expired_pairs = set(
        Timetable.objects.filter(
            is_published=True,
            to_date__isnull=False,
            to_date__lt=today_date,
        ).values_list('academic_year', 'semester')
    )

    expired_vers = PublishedTimetableVersion.objects.filter(
        is_active=True,
        to_date__isnull=False,
        to_date__lt=today_date,
    )
    if expired_vers.exists():
        expired_pairs.update(expired_vers.values_list('academic_year', 'semester'))
        expired_vers.update(is_active=False)

    expired_settings = SemesterSetting.objects.filter(
        to_date__isnull=False,
        to_date__lt=today_date,
    )
    for ss in expired_settings:
        if ss.academic_year:
            expired_pairs.add((ss.academic_year, ss.semester))

    for ay, sem in expired_pairs:
        Timetable.objects.filter(
            academic_year=ay,
            semester=sem,
            is_published=True,
        ).update(is_published=False)


def filter_active_timetable_qs(qs, target_date=None, require_published=True, check_dates=True, check_semester_enabled=True):
    """
    Filters a Timetable queryset to exclude disabled semesters, unpublished drafts,
    and entries whose effective from_date/to_date range does not cover target_date.
    """
    import datetime
    from django.db.models import Q
    from .models import SemesterSetting

    if check_dates:
        auto_unpublish_expired_timetables()

    if check_semester_enabled:
        disabled_sems = SemesterSetting.get_disabled_semesters()
        if disabled_sems:
            qs = qs.exclude(semester__in=disabled_sems)

    if require_published:
        qs = qs.filter(is_published=True)

    if check_dates:
        if target_date is None:
            target_date = timezone.localtime(timezone.now()).date()
        elif isinstance(target_date, datetime.datetime):
            target_date = target_date.date()
        qs = qs.filter(
            Q(from_date__isnull=True) | Q(from_date__lte=target_date),
            Q(to_date__isnull=True) | Q(to_date__gte=target_date),
        )

    return qs


def is_timetable_entry_active_on_date(entry, target_date=None, disabled_sems=None, require_published=True):
    """Checks whether a single Timetable row is enabled, published, and effective on target_date."""
    import datetime
    from .models import SemesterSetting

    if not entry:
        return False
    if disabled_sems is None:
        disabled_sems = SemesterSetting.get_disabled_semesters()
    if entry.semester in disabled_sems:
        return False
    if require_published and not getattr(entry, 'is_published', True):
        return False

    if target_date is None:
        target_date = timezone.localtime(timezone.now()).date()
    elif isinstance(target_date, datetime.datetime):
        target_date = target_date.date()

    if entry.from_date and target_date < entry.from_date:
        return False
    if entry.to_date and target_date > entry.to_date:
        return False
    return True


def resolve_academic_year(semester=None, explicit_ay=None):
    """Resolve the active academic year string (e.g. '2026-2027') for archival snapshots."""
    if explicit_ay and str(explicit_ay).strip():
        return str(explicit_ay).strip()

    if semester:
        from .models import SemesterSetting
        setting = SemesterSetting.objects.filter(semester=semester).first()
        if setting and setting.academic_year and setting.academic_year.strip():
            return setting.academic_year.strip()

    today = timezone.localtime(timezone.now()).date()
    if today.month >= 6:
        return f"{today.year}-{today.year + 1}"
    return f"{today.year - 1}-{today.year}"


def _resolve_class_incharge(semester, lab_batch='A'):
    """Return the designated Class Incharge Staff for a semester/batch if assigned."""
    from django.db.models import Q
    from .models import Staff

    ci_qs = Staff.objects.filter(
        Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge'),
        assigned_semester=semester,
    )
    if lab_batch in ('A', 'B'):
        exact = ci_qs.filter(assigned_batch=lab_batch).first()
        if exact:
            return exact
    return ci_qs.filter(Q(assigned_batch='All') | Q(assigned_batch__isnull=True) | Q(assigned_batch='')).first() or ci_qs.first()


def archive_student_semester_attendance(
    student,
    semester=None,
    academic_year=None,
    archived_by=None,
    source='PROMOTION',
):
    """
    Compute and persist SemesterAttendanceArchive snapshots for every course
    taken by `student` in `semester` (defaults to `student.current_semester`).
    Returns (saved_count, metrics_by_subject_id).
    """
    from .models import Subject
    from students.models import StudentAttendance, SemesterAttendanceArchive

    target_sem = int(semester or student.current_semester or 1)
    resolved_ay = resolve_academic_year(semester=target_sem, explicit_ay=academic_year)
    student_batch = getattr(student, 'lab_batch', 'A') or 'A'
    class_incharge = _resolve_class_incharge(target_sem, student_batch)
    ci_name = class_incharge.name if class_incharge else ''

    subjects = Subject.objects.filter(semester=target_sem).select_related('staff', 'staff_batch_b').order_by('code')

    saved_count = 0
    metrics_by_subject = {}
    holiday_dates = get_calendar_holiday_dates()

    for subject in subjects:
        entries = StudentAttendance.objects.filter(
            student=student,
            subject=subject,
        ).order_by('date', 'time', 'id')

        # Skip subjects exclusively mapped to the other batch unless attendance exists
        if subject.assigned_batch in ('A', 'B') and student_batch in ('A', 'B') and subject.assigned_batch != student_batch:
            if not entries.exists():
                continue

        # Any session on an Academic Calendar Holiday is classified as Holiday and excluded from conducted classes
        non_cal_holiday_entries = entries.exclude(date__in=holiday_dates) if holiday_dates else entries
        cal_holiday_rows = entries.filter(date__in=holiday_dates).count() if holiday_dates else 0

        present_count = non_cal_holiday_entries.filter(status='Present').count()
        od_count = non_cal_holiday_entries.filter(status='OD').count()
        absent_count = non_cal_holiday_entries.filter(status='Absent').count()
        holiday_count = non_cal_holiday_entries.filter(status='Holiday').count() + cal_holiday_rows
        attended_count = present_count + od_count
        total_classes = present_count + od_count + absent_count
        pct = round((attended_count / total_classes) * 100, 1) if total_classes > 0 else 0.0

        session_logs = [
            {
                'date': e.date.isoformat(),
                'time': e.time.strftime('%H:%M') if e.time else '',
                'end_time': e.end_time.strftime('%H:%M') if e.end_time else '',
                'status': e.status,
            }
            for e in entries
        ]

        first_entry = entries.first()
        last_entry = entries.last()

        if subject.staff_batch_b and student_batch == 'B':
            responsible_staff = subject.staff_batch_b
        else:
            responsible_staff = subject.staff

        staff_display = responsible_staff.name if responsible_staff else ''

        SemesterAttendanceArchive.objects.update_or_create(
            student=student,
            subject_code=subject.code,
            semester=target_sem,
            academic_year=resolved_ay,
            defaults={
                'student_roll_number': student.roll_number,
                'student_name': student.student_name,
                'student_lab_batch': student_batch,
                'subject': subject,
                'subject_name': subject.name,
                'subject_type': subject.subject_type or 'Theory',
                'course_staff': responsible_staff,
                'course_staff_name': staff_display,
                'primary_staff': subject.staff,
                'class_incharge': class_incharge,
                'class_incharge_name': ci_name,
                'total_classes': total_classes,
                'present_count': present_count,
                'od_count': od_count,
                'attended_count': attended_count,
                'absent_count': absent_count,
                'holiday_count': holiday_count,
                'attendance_percentage': pct,
                'date_from': first_entry.date if first_entry else None,
                'date_to': last_entry.date if last_entry else None,
                'session_logs': session_logs,
                'archived_by': archived_by,
                'archive_source': source,
            },
        )
        saved_count += 1
        metrics_by_subject[subject.id] = {
            'total_classes': total_classes,
            'present_count': present_count,
            'od_count': od_count,
            'attended_count': attended_count,
            'absent_count': absent_count,
            'holiday_count': holiday_count,
            'attendance_percentage': pct,
            'academic_year': resolved_ay,
        }

    return saved_count, metrics_by_subject


def archive_semester_attendance_bulk(
    semester=None,
    academic_year=None,
    archived_by=None,
    source='MANUAL_HOD',
):
    """
    Archive attendance records for all students in a given semester (or all
    active semesters 1-8 when `semester` is None). Idempotent upserts.
    """
    from students.models import Student

    students_qs = Student.objects.filter(current_semester__gte=1, current_semester__lte=8)
    if semester:
        students_qs = students_qs.filter(current_semester=int(semester))

    total_records = 0
    students_processed = 0
    semesters_touched = set()

    for student in students_qs.order_by('current_semester', 'roll_number'):
        count, _ = archive_student_semester_attendance(
            student=student,
            semester=student.current_semester,
            academic_year=academic_year,
            archived_by=archived_by,
            source=source,
        )
        total_records += count
        if count > 0:
            students_processed += 1
            semesters_touched.add(student.current_semester)

    return {
        'records_saved': total_records,
        'students_processed': students_processed,
        'semesters': sorted(semesters_touched),
        'academic_year': resolve_academic_year(semester=semester, explicit_ay=academic_year),
    }


