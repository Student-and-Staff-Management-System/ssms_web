from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.http import JsonResponse, HttpResponse
from django.utils import timezone
from django.contrib import messages
from django.db.models import Q, Count, F
from django.db import transaction
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.contrib.auth.decorators import login_required
from functools import wraps
import datetime
import csv
import json
import logging
from django.views.decorators.http import require_http_methods, require_POST

logger = logging.getLogger(__name__)

from .models import (
    Student, PersonalInfo, BankDetails, AcademicHistory, DiplomaDetails, UGDetails, PGDetails, PhDDetails,
    ScholarshipInfo, StudentDocuments, OtherDetails, Caste, StudentMarks, StudentAttendance,
    StudentSkill, StudentProject, StudentNPTELCertificate, LeaveRequest, StudentGPA, BonafideRequest, DocumentRequest, ScholarshipApplication
)
from . import ai_utils
from django.template.loader import get_template
from xhtml2pdf import pisa
# Import the caste data for the API
from .caste_data import CASTE_DATA
from .forms import (
    StudentForm, PersonalInfoForm, BankDetailsForm, AcademicHistoryForm,
    DiplomaDetailsForm, UGDetailsForm, PGDetailsForm, PhDDetailsForm,
    ScholarshipInfoForm, StudentDocumentsForm, OtherDetailsForm,
    StudentSkillForm, StudentProjectForm, LeaveRequestForm
)
from django.template.loader import get_template
from xhtml2pdf import pisa
from django.conf import settings
import os


# --- Custom Decorator for Session-Based Login ---
def student_login_required(view_func):
    """
    Custom decorator to check if a student is logged in via session.
    If not, redirects to the login page.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if 'student_roll_number' not in request.session:
            return redirect('student_login')
        return view_func(request, *args, **kwargs)
    return _wrapped_view


from staffs.models import News

def prevhome(request): 
    # Redirect logged-in students directly to dashboard
    # if 'student_roll_number' in request.session:
    #    return redirect('student_dashboard')
    
    
    # Redirect logged-in staff directly to dashboard
    # if 'staff_id' in request.session:
    #    return redirect('staffs:staff_dashboard')

    # --- Mobile App Redirection Logic ---
    # 1. Detect if coming from TWA (Mobile App)
    if request.GET.get('source') == 'twa':
        request.session['is_mobile_app'] = True

    # 2. If valid mobile app session AND not explicitly asking for landing page
    if request.session.get('is_mobile_app') and not request.GET.get('show_landing'):
        # If logged in as student -> Dashboard
        if 'student_roll_number' in request.session:
            return redirect('student_dashboard')
        # If logged in as staff -> Staff Dashboard
        elif 'staff_id' in request.session:
            return redirect('staffs:staff_dashboard')
        # Else -> Login
        else:
            return redirect('student_login')
    # ------------------------------------
    
    # Fetch public news for the home page
    today = timezone.now().date()
    news_list = News.objects.filter(
        Q(is_active=True) & 
        (Q(start_date__isnull=True) | Q(start_date__lte=today)) & 
        (Q(end_date__isnull=True) | Q(end_date__gte=today))
    ).order_by('-date', '-id')
    return render(request, 'prevhome.html', {'news_list': news_list})



def registration_success(request): 
    return render(request, 'success.html')

def help_and_support(request):
    return render(request, 'studhelp.html')

from staffs.models import ExamSchedule, Timetable

def exam_timetable(request):
    if 'student_roll_number' not in request.session:
        return redirect('student_login')
    
    student = Student.objects.get(roll_number=request.session['student_roll_number'])
    schedule = ExamSchedule.objects.filter(semester=student.current_semester).order_by('date', 'session')
    
    return render(request, 'student_exam_schedule.html', {
        'student': student,
        'schedule': schedule
    })

def class_timetable(request):
    if 'student_roll_number' not in request.session:
        return redirect('student_login')
        
    student = Student.objects.get(roll_number=request.session['student_roll_number'])
    from staffs.models import SemesterSetting, PublishedTimetableVersion
    from staffs.utils import filter_active_timetable_qs
    from django.utils import timezone

    today_date = timezone.localtime(timezone.now()).date()
    semester_disabled = not SemesterSetting.is_semester_enabled(student.current_semester)

    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    timetable_data = {day: [None]*7 for day in days}
    effective_from_date = None
    effective_to_date = None

    if not semester_disabled:
        base_qs = filter_active_timetable_qs(
            Timetable.objects.filter(semester=student.current_semester),
            target_date=today_date,
            require_published=True,
            check_dates=True,
            check_semester_enabled=True,
        ).select_related('subject', 'staff')

        # Choose a single active academic year to avoid mixing entries across years
        active_ver = PublishedTimetableVersion.objects.filter(
            semester=student.current_semester,
            is_active=True
        ).order_by('-academic_year', '-published_at').first()
        selected_ay = None
        if active_ver and base_qs.filter(academic_year=active_ver.academic_year).exists():
            selected_ay = active_ver.academic_year
        else:
            selected_ay = base_qs.order_by('-academic_year').values_list('academic_year', flat=True).first()

        entries = base_qs.filter(academic_year=selected_ay) if selected_ay else Timetable.objects.none()

        for entry in entries:
            if not effective_from_date and entry.from_date:
                effective_from_date = entry.from_date
            if not effective_to_date and entry.to_date:
                effective_to_date = entry.to_date
            if 1 <= entry.period <= 7:
                if entry.batch == 'All' or entry.batch == student.lab_batch:
                    curr = timetable_data[entry.day][entry.period - 1]
                    # Prefer batch-specific entry over 'All' if both exist
                    if curr is None or (curr.batch == 'All' and entry.batch == student.lab_batch):
                        timetable_data[entry.day][entry.period-1] = entry

    def build_row_cells(periods):
        """
        Converts 7-slot period list into a list of cell dicts with colspan info.
        Each cell dict has: entry, colspan, skip (True = absorbed into previous colspan).
        The visual columns are: P1 | P2 | TEA | P3 | P4 | LUNCH | P5 | P6 | P7
        Period indices (0-based): 0   1    -    2    3    -      4    5    6
        Column positions:         0   1    2    3    4    5      6    7    8   (9 total)
        period_to_col maps period index to column position.
        """
        # Map: period index (0-6) -> visual column position (skipping break columns)
        period_to_col = {0: 0, 1: 1, 2: 3, 3: 4, 4: 6, 5: 7, 6: 8}
        col_to_period = {v: k for k, v in period_to_col.items()}
        # TEA is col 2 (between P2 and P3), LUNCH is col 5 (between P4 and P5)
        break_cols = {2: 'B', 5: 'L'}
        total_cols = 9  # P1 P2 TEA P3 P4 LUNCH P5 P6 P7

        # Build base cell list - one per column
        cells = []
        for col in range(total_cols):
            if col in break_cols:
                cells.append({'type': 'break', 'label': break_cols[col], 'skip': False})
            else:
                p_idx = col_to_period[col]
                cells.append({'type': 'period', 'entry': periods[p_idx], 'colspan': 1, 'skip': False})

        # Merge consecutive period cells with the same non-empty subject
        i = 0
        while i < total_cols:
            if cells[i].get('type') == 'period' and not cells[i].get('skip'):
                entry = cells[i]['entry']
                if entry and entry.subject:
                    j = i + 1
                    span = 1
                    while j < total_cols:
                        c = cells[j]
                        if c['type'] == 'break':
                            # Look ahead past the break to see if the lab continues
                            if j + 1 < total_cols and cells[j+1].get('type') == 'period':
                                next_e = cells[j+1]['entry']
                                if next_e and next_e.subject and next_e.subject.id == entry.subject.id:
                                    # Absorb the break column AND the next period into the span
                                    c['skip'] = True
                                    cells[j+1]['skip'] = True
                                    span += 2  # break + next period
                                    j += 2
                                    continue
                            break
                        elif c['type'] == 'period':
                            next_e = c['entry']
                            if next_e and next_e.subject and next_e.subject.id == entry.subject.id:
                                c['skip'] = True
                                span += 1
                                j += 1
                                continue
                            break
                        j += 1
                    cells[i]['colspan'] = span
            i += 1

        return cells

    timetable_rows = [(day, timetable_data[day]) for day in days]

    processed_rows = []
    for day, periods in timetable_rows:
        processed_rows.append((day, build_row_cells(periods)))
    
    return render(request, 'student_class_timetable.html', {
        'student': student,
        'timetable_rows': processed_rows,
        'semester_disabled': semester_disabled,
        'effective_from_date': effective_from_date,
        'effective_to_date': effective_to_date,
    })
def service_unavailable(request):
    return render(request, 'service.html')


# --- API Views ---
def get_caste_data_api(request):
    """API to provide the initial caste data to the registration form."""
    return JsonResponse(CASTE_DATA)

@csrf_exempt
def register_student(request):
    """API view to handle the student profile completion (registration) form submission."""
    # Strict Session Check
    if 'student_roll_number' not in request.session:
         return JsonResponse({'error': 'Authentication required. Please log in.'}, status=401)

    if request.method != 'POST':
        return JsonResponse({'error': 'Only POST method is allowed'}, status=405)

    try:
        roll_number = request.session['student_roll_number']
        student = Student.objects.get(roll_number=roll_number)
        
        data = request.POST
        files = request.FILES
        
        # Pre-compress all incoming files before form validation runs
        from ssm.validators import compress_file
        for fkey in files:
            uploaded_file = files[fkey]
            if uploaded_file:
                compress_file(uploaded_file)
        
        # Helper to get instance or None (or create empty if OneToOne is strictly required to exist, but Forms handle None/New fine)
        # However, for Updates, we MUST pass instance if we want to update.
        # Since we use OneToOne, we can check if related obj exists.
        
        def get_instance(model_class):
            try:
                return model_class.objects.get(student=student)
            except model_class.DoesNotExist:
                return None

        # 1. Initialize all forms with instances
        student_form = StudentForm(data, instance=student)
        
        # Special check for password match is inside StudentForm.clean()
        # StudentForm expects 'password' field.

        personal_form = PersonalInfoForm(data, instance=get_instance(PersonalInfo))
        bank_form = BankDetailsForm(data, instance=get_instance(BankDetails))
        docs_form = StudentDocumentsForm(data, files, instance=get_instance(StudentDocuments))
        other_form = OtherDetailsForm(data, instance=get_instance(OtherDetails))

        # Conditional forms
        scholarship_form = ScholarshipInfoForm(data, instance=get_instance(ScholarshipInfo))
        academic_form = AcademicHistoryForm(data, instance=get_instance(AcademicHistory))
        diploma_form = DiplomaDetailsForm(data, instance=get_instance(DiplomaDetails))
        ug_form = UGDetailsForm(data, instance=get_instance(UGDetails))
        pg_form = PGDetailsForm(data, instance=get_instance(PGDetails))
        phd_form = PhDDetailsForm(data, instance=get_instance(PhDDetails))

        # 2. Collect forms to validate
        forms_to_validate = [student_form, personal_form, bank_form, docs_form, other_form, academic_form]
        
        # Add conditional forms based on logic
        if data.get('has_scholarship') == 'yes':
             forms_to_validate.append(scholarship_form)
        
        program_level = data.get('program_level')
        ug_entry_type = data.get('ug_entry_type')
        
        if program_level == 'UG' and ug_entry_type == 'Lateral':
            forms_to_validate.append(diploma_form)
        
        if program_level in ['PG', 'PHD']:
            forms_to_validate.append(ug_form) 
            if program_level == 'PHD':
                forms_to_validate.append(pg_form) 
        
        if program_level == 'PHD':
             forms_to_validate.append(phd_form)

        # 3. Check validity
        if all(f.is_valid() for f in forms_to_validate):
            with transaction.atomic():
                # Save Student (Updates existing)
                s = student_form.save() # This also sets the new password
                s.is_profile_complete = True
                s.is_password_changed = True
                s.save()

                # Handle Caste Logic
                caste_name = data.get('caste')
                if caste_name == 'Other':
                    caste_name = data.get('caste_other')
                
                caste_obj = None
                if caste_name and caste_name not in ['Not Applicable', '']:
                     caste_obj, _ = Caste.objects.get_or_create(name=caste_name)

                # Save Personal Info
                personal = personal_form.save(commit=False)
                personal.student = s
                personal.caste = caste_obj
                # Fix: radio buttons send 'yes'/'no' strings; BooleanField treats any
                # non-empty string as True, so 'no' would incorrectly save as True.
                personal.has_scholarship = (data.get('has_scholarship') == 'yes')
                personal.save()

                # Save others
                def save_related(form_instance):
                    obj = form_instance.save(commit=False)
                    obj.student = s
                    if form_instance == docs_form:
                        for field in ['student_photo', 'student_id_card', 'community_certificate', 'aadhaar_card', 
                                      'first_graduate_certificate', 'sslc_marksheet', 'hsc_marksheet', 
                                      'income_certificate', 'bank_passbook', 'driving_license']:
                            if data.get(f'clear_{field}') == 'true':
                                file_field = getattr(obj, field, None)
                                if file_field:
                                    file_field.delete(save=False)
                                setattr(obj, field, None)
                    obj.save()

                save_related(bank_form)
                save_related(docs_form)
                save_related(other_form)
                save_related(academic_form)

                if data.get('has_scholarship') == 'yes':
                    save_related(scholarship_form)
                
                if program_level == 'UG' and ug_entry_type == 'Lateral':
                    save_related(diploma_form)
                
                if program_level in ['PG', 'PHD']:
                    save_related(ug_form)
                    if program_level == 'PHD':
                        save_related(pg_form)
                
                if program_level == 'PHD':
                    save_related(phd_form)
            
            from staffs.utils import log_audit
            log_audit(request, 'update', actor_type='student', actor_id=student.roll_number, actor_name=student.student_name, object_type='Student', object_id=student.roll_number, message=f'Profile completed and password updated')

            print(f"DEBUG: Saved student {s.roll_number}. is_profile_complete={s.is_profile_complete}")
            return JsonResponse({'message': 'Profile Completed Successfully! Redirecting to Dashboard...'})
        
        else:
            # Collect and format errors
            error_messages = []
            for f in forms_to_validate:
                for field, errors in f.errors.items():
                    # For student form, we might get 'Roll Number already exists' if logic wasn't fixed, but we fixed forms.py
                    for error in errors:
                        error_messages.append(f"{field}: {error}")
            
            return JsonResponse({'error': " | ".join(error_messages)}, status=400)

    except Exception as e:
        print(f"Error during registration: {e}")
        import traceback
        traceback.print_exc()
        return JsonResponse({'error': f'An error occurred: {str(e)}'}, status=400)


# --- Authentication and Dashboard Views ---
# --- Authentication and Dashboard Views ---
def stdlogin(request):
    if request.method == 'POST':
        roll_number = request.POST.get('roll_number')
        password_from_form = request.POST.get('password')
        try:
            student = Student.objects.get(roll_number=roll_number)
            # Use the secure check_password method from your model
            if student.check_password(password_from_form):
                # Clear any existing staff session to prevent dual login
                if 'staff_id' in request.session:
                    del request.session['staff_id']
                
                request.session['student_roll_number'] = student.roll_number
                from staffs.utils import log_audit
                
                # Check if profile is complete - DEPRECATED: Redirecting inside dashboard now
                # if not student.is_profile_complete:
                #      return redirect('stdregister')
                
                log_audit(request, 'login', actor_type='student', actor_id=student.roll_number, actor_name=student.student_name, message='Student logged in')
                return redirect('student_dashboard')
            else:
                error = "Invalid credentials."
        except Student.DoesNotExist:
            error = "Invalid credentials."
        return render(request, 'stdlogin.html', {'error': error})
    return render(request, 'stdlogin.html')

@student_login_required
def stdregister(request): 
    # This is now the "Complete Profile" page
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)
    
    # Helper to safely get related objects
    def get_related_or_none(model_class, student_obj):
        try:
            return model_class.objects.get(student=student_obj)
        except model_class.DoesNotExist:
            return None

    context = {
        'student': student,
        'personal': get_related_or_none(PersonalInfo, student),
        'bank': get_related_or_none(BankDetails, student),
        'docs': get_related_or_none(StudentDocuments, student),
        'other': get_related_or_none(OtherDetails, student),
        'scholarship': get_related_or_none(ScholarshipInfo, student),
        'academic': get_related_or_none(AcademicHistory, student),
        'diploma': get_related_or_none(DiplomaDetails, student),
        'ug': get_related_or_none(UGDetails, student),
        'pg': get_related_or_none(PGDetails, student),
        'phd': get_related_or_none(PhDDetails, student),
    }

    return render(request, 'stdregister.html', context)

from django.views.decorators.cache import never_cache
from django.contrib.auth.decorators import login_required

#@never_cache
#@login_required#(login_url='student_login')
@student_login_required
def student_dashboard(request):
    roll_number = request.session.get('student_roll_number')
    try:
        student = Student.objects.get(roll_number=roll_number)
    except Student.DoesNotExist:
        # Session could be stale or invalid
        request.session.flush()
        return redirect('student_login')
    
    if student.program_level == 'PHD':
        return redirect('scholar_dashboard')
    
    # helper to safely get related objects
    from staffs.models import News
    def get_related_or_none(model_class, student_obj):
        try:
            return model_class.objects.get(student=student_obj)
        except model_class.DoesNotExist:
            return None

    # Fetch News
    # Fetch News
    today = timezone.now().date()
    news_list = News.objects.filter(
        Q(is_active=True) & 
        Q(target__in=['All', 'Student']) &
        (Q(start_date__isnull=True) | Q(start_date__lte=today)) & 
        (Q(end_date__isnull=True) | Q(end_date__gte=today))
    ).order_by('-date', '-id')

    # Calculate Attendance (Current Semester Only, excluding Holidays & Academic Calendar holidays)
    from staffs.utils import get_calendar_holiday_dates
    cal_holiday_dates = get_calendar_holiday_dates()
    cur_att_qs = StudentAttendance.objects.filter(
        student=student, subject__semester=student.current_semester
    ).exclude(status='Holiday')
    if cal_holiday_dates:
        cur_att_qs = cur_att_qs.exclude(date__in=cal_holiday_dates)
    total_classes = cur_att_qs.count()
    present_classes = cur_att_qs.filter(status__in=['Present', 'OD']).count()
    attendance_percentage = 0
    if total_classes > 0:
        attendance_percentage = round((present_classes / total_classes) * 100, 1)

    # Fetch GPA Data for Chart
    gpa_records = list(StudentGPA.objects.filter(student=student).order_by('semester'))
    
    # Check if current semester is in gpa_records
    existing_sems = [r.semester for r in gpa_records]
    if student.current_semester not in existing_sems:
        # Fetch current semester data manually
        from staffs.models import Subject
        from students.models import StudentMarks
        
        current_subs = Subject.objects.filter(semester=student.current_semester)
        subject_data = []
        for sub in current_subs:
            # Calculate Subject Attendance
            sub_qs = StudentAttendance.objects.filter(student=student, subject=sub).exclude(status='Holiday')
            if cal_holiday_dates:
                sub_qs = sub_qs.exclude(date__in=cal_holiday_dates)
            sub_total = sub_qs.count()
            sub_present = sub_qs.filter(status__in=['Present', 'OD']).count()
            sub_attn = round((sub_present / sub_total) * 100, 1) if sub_total > 0 else 0

            try:
                marks = StudentMarks.objects.get(student=student, subject=sub)
                subject_data.append({
                    'code': sub.code,
                    'name': sub.name,
                    'credits': sub.credits,
                    'test1_marks': marks.test1_marks,
                    'test2_marks': marks.test2_marks,
                    'internal_marks': marks.internal_marks,
                    'attendance_percentage': sub_attn,
                    'grade': 'N/A' # Not generated yet
                })
            except StudentMarks.DoesNotExist:
                subject_data.append({
                    'code': sub.code,
                    'name': sub.name,
                    'credits': sub.credits,
                    'attendance_percentage': sub_attn, 
                    'grade': 'N/A'
                })
        
        if subject_data:
            # Append a dict that mimics the structure needed by the template
            gpa_records.append({
                'semester': student.current_semester,
                'gpa': 0.0, # Placeholder
                'subject_data': subject_data
            })

    gpa_labels = [f"Sem {r.semester if isinstance(r, StudentGPA) else r.get('semester')}" for r in gpa_records]
    gpa_data = [r.gpa if isinstance(r, StudentGPA) else 0.0 for r in gpa_records]
    
    # Calculate CGPA
    # Filter only actual StudentGPA objects for calculation
    real_records = [r for r in gpa_records if isinstance(r, StudentGPA)]
    total_points = sum(r.gpa * r.total_credits for r in real_records)
    total_credits = sum(r.total_credits for r in real_records)
    cgpa = round(total_points / total_credits, 2) if total_credits > 0 else 0.0

    # Skills & Projects (New)
    skills = student.skills.all()
    projects = student.projects.all()

    # Leave Requests (New Widget)
    from students.models import LeaveRequest
    recent_leaves = LeaveRequest.objects.filter(student=student).order_by('-created_at')[:5]

    # Fetch Class Representatives for the student's batch
    class_representatives = []
    if student.lab_batch:
        class_representatives = Student.objects.filter(
            current_semester=student.current_semester,
            lab_batch=student.lab_batch,
            is_class_representative=True
        ).only('student_name', 'roll_number')

    # Fetch Class Contacts and Officers
    from staffs.models import Staff
    timetable_incharges = Staff.objects.filter(is_timetable_incharge=True).only('name', 'mobile_number')
    scholarship_officers = Staff.objects.filter(is_scholarship_officer=True).only('name', 'mobile_number')
    class_incharge = None
    if student.current_semester:
        ci_qs = Staff.objects.filter(
            assigned_semester=student.current_semester
        ).filter(
            Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')
        )
        if student.lab_batch:
            class_incharge = ci_qs.filter(assigned_batch=student.lab_batch).first()
        if not class_incharge:
            class_incharge = ci_qs.filter(Q(assigned_batch='All') | Q(assigned_batch__isnull=True) | Q(assigned_batch='')).first()
        if not class_incharge:
            class_incharge = ci_qs.first()

    # Extracurricular Clubs Data
    from students.models import ClubMembership, ClubAttendance
    coordinated_clubs = list(student.coordinated_clubs.filter(is_active=True))
    memberships = ClubMembership.objects.filter(student=student).select_related('club')
    
    # Collect all unique clubs (both coordinated and memberships)
    club_dict = {}
    for c in coordinated_clubs:
        club_dict[c.id] = {
            'club': c,
            'is_coordinator': True,
            'joined_date': None,
        }
        
    for m in memberships:
        c = m.club
        if c.id not in club_dict:
            club_dict[c.id] = {
                'club': c,
                'is_coordinator': False,
                'joined_date': m.joined_date,
            }
        else:
            club_dict[c.id]['joined_date'] = m.joined_date
            
    my_club_list = []
    for cid, item in club_dict.items():
        c = item['club']
        total_events = c.events.count()
        attended = ClubAttendance.objects.filter(event__club=c, student=student, is_present=True).count()
        pct = round((attended / total_events * 100), 1) if total_events > 0 else None
        item['total_events'] = total_events
        item['attended_events'] = attended
        item['attendance_pct'] = pct
        my_club_list.append(item)

    # Helper for calendar data
    calendar_data = get_attendance_calendar_data(student)

    # Fetch Sports Team Allocation
    from students.models import SportsTeam, SportsTeamAllocation
    SportsTeam.ensure_defaults()
    sports_allocation = SportsTeamAllocation.objects.filter(student=student).order_by('-academic_year').first()
    sports_team_obj = sports_allocation.get_team_obj() if sports_allocation else student.get_sports_team_obj()

    _completion_data = get_profile_completion_data(student)
    context = {
        'student': student,
        'recent_leaves': recent_leaves,
        'news_list': news_list,
        'attendance_percentage': attendance_percentage,
        'gpa_labels': gpa_labels,
        'gpa_data': gpa_data,
        'cgpa': cgpa,
        'gpa_records': gpa_records,  # Added for History View
        'skills': skills,
        'projects': projects,
        'class_representatives': class_representatives,
        'timetable_incharges': timetable_incharges,
        'scholarship_officers': scholarship_officers,
        'class_incharge': class_incharge,
        'my_club_list': my_club_list,
        'coordinated_clubs': coordinated_clubs,

        'today': timezone.now().strftime('%A'),
        'calendar_data': calendar_data,
        'profile_completion_percentage': _completion_data['percentage'],
        'profile_missing_fields': _completion_data['missing_fields'],
        'is_profile_complete': student.is_profile_complete,
        'sports_allocation': sports_allocation,
        'sports_team_obj': sports_team_obj,
        'nptel_certificates': student.nptel_certificates.all(),
    }
    
    # New Logic: If profile is incomplete, show the status page instead of dashboard
    print(f"DEBUG: Dashboard access for {student.roll_number}. is_profile_complete={student.is_profile_complete}")
    if not student.is_profile_complete:
         return render(request, 'student_profile_status.html', context)

    return render(request, 'stddash.html', context)

def get_profile_completion_data(student):
    """
    Returns a dict with:
      - 'percentage': int (0-100)
      - 'missing_fields': list of human-readable field names that are empty
    """
    total_fields = 0
    filled_fields = 0
    missing_fields = []

    FIELD_LABELS = {
        # Student model
        'student_name': 'Full Name',
        'student_email': 'Email Address',
        'register_number': 'Register Number',
        'program_level': 'Program Level',
        'current_semester': 'Current Semester',
        # PersonalInfo
        'date_of_birth': 'Date of Birth',
        'gender': 'Gender',
        'blood_group': 'Blood Group',
        'community': 'Community',
        'religion': 'Religion',
        'aadhaar_number': 'Aadhaar Number',
        'permanent_address': 'Permanent Address',
        'present_address': 'Present Address',
        'student_mobile': 'Mobile Number',
        'father_name': "Father's Name",
        'father_occupation': "Father's Occupation",
        'father_mobile': "Father's Mobile",
        'mother_name': "Mother's Name",
        'mother_occupation': "Mother's Occupation",
        'mother_mobile': "Mother's Mobile",
        'parent_annual_income': 'Parent Annual Income',
        # BankDetails
        'account_holder_name': 'Bank Account Holder Name',
        'account_number': 'Bank Account Number',
        'bank_name': 'Bank Name',
        'branch_name': 'Bank Branch Name',
        'ifsc_code': 'Bank IFSC Code',
        # AcademicHistory
        'sslc_register_number': 'SSLC Register Number',
        'sslc_percentage': 'SSLC Percentage',
        'sslc_year_of_passing': 'SSLC Year of Passing',
        'sslc_school_name': 'SSLC School Name',
        'sslc_school_address': 'SSLC School Address',
        'hsc_register_number': 'HSC Register Number',
        'hsc_percentage': 'HSC Percentage',
        'hsc_year_of_passing': 'HSC Year of Passing',
        'hsc_school_name': 'HSC School Name',
        'hsc_school_address': 'HSC School Address',
        # DiplomaDetails
        'diploma_register_number': 'Diploma Register Number',
        'diploma_percentage': 'Diploma Percentage',
        'diploma_year_of_passing': 'Diploma Year of Passing',
        'diploma_college_name': 'Diploma College Name',
        'diploma_college_address': 'Diploma College Address',
        # UGDetails
        'ug_course': 'UG Course',
        'ug_college_name': 'UG College Name',
        'ug_college_address': 'UG College Address',
        'ug_university': 'UG University',
        'ug_ogpa': 'UG OGPA / Percentage',
        'ug_year_of_passing': 'UG Year of Passing',
        # PGDetails
        'pg_course': 'PG Course',
        'pg_college_name': 'PG College Name',
        'pg_college_address': 'PG College Address',
        'pg_university': 'PG University',
        'pg_ogpa': 'PG OGPA / Percentage',
        'pg_year_of_passing': 'PG Year of Passing',
        # StudentDocuments
        'student_photo': 'Photo',
        'student_id_card': 'ID Card',
        'community_certificate': 'Community Certificate',
        'aadhaar_card': 'Aadhaar Card',
        'sslc_marksheet': 'SSLC Marksheet',
        'hsc_marksheet': 'HSC Marksheet',
        'ug_marksheet': 'UG Marksheet',
        'pg_marksheet': 'PG Marksheet',
        'income_certificate': 'Income Certificate',
        'bank_passbook': 'Bank Passbook',
    }

    def check_fields(model_instance, fields_to_check):
        nonlocal total_fields, filled_fields
        if not model_instance:
            total_fields += len(fields_to_check)
            for f in fields_to_check:
                missing_fields.append(FIELD_LABELS.get(f, f.replace('_', ' ').title()))
            return
        for field in fields_to_check:
            total_fields += 1
            val = getattr(model_instance, field, None)
            if val and str(val).strip():
                filled_fields += 1
            else:
                missing_fields.append(FIELD_LABELS.get(field, field.replace('_', ' ').title()))

    # 1. Student core fields
    check_fields(student, ['student_name', 'student_email', 'register_number', 'program_level', 'current_semester'])

    # 2. Personal Info
    from students.models import PersonalInfo, BankDetails, AcademicHistory, DiplomaDetails, UGDetails, PGDetails, StudentDocuments
    try:
        p_info = getattr(student, 'personalinfo', None)
        if not p_info:
            p_info = PersonalInfo.objects.filter(student=student).first()
        check_fields(p_info, [
            'date_of_birth', 'gender', 'blood_group', 'community', 'religion', 'aadhaar_number',
            'permanent_address', 'present_address', 'student_mobile', 'father_name', 'father_occupation',
            'father_mobile', 'mother_name', 'mother_occupation', 'mother_mobile', 'parent_annual_income'
        ])
    except Exception:
        check_fields(None, [
            'date_of_birth', 'gender', 'blood_group', 'community', 'religion', 'aadhaar_number',
            'permanent_address', 'present_address', 'student_mobile', 'father_name', 'father_occupation',
            'father_mobile', 'mother_name', 'mother_occupation', 'mother_mobile', 'parent_annual_income'
        ])

    # 3. Bank Details
    try:
        bank = getattr(student, 'bankdetails', None)
        if not bank:
            bank = BankDetails.objects.filter(student=student).first()
        check_fields(bank, ['account_holder_name', 'account_number', 'bank_name', 'branch_name', 'ifsc_code'])
    except Exception:
        check_fields(None, ['account_holder_name', 'account_number', 'bank_name', 'branch_name', 'ifsc_code'])

    # 4. Academic Details (SSLC required for all)
    try:
        acad = getattr(student, 'academichistory', None)
        if not acad:
            acad = AcademicHistory.objects.filter(student=student).first()
        check_fields(acad, ['sslc_register_number', 'sslc_percentage', 'sslc_year_of_passing', 'sslc_school_name', 'sslc_school_address'])
    except Exception:
        check_fields(None, ['sslc_register_number', 'sslc_percentage', 'sslc_year_of_passing', 'sslc_school_name', 'sslc_school_address'])

    # 5. HSC or Diploma
    is_lateral = (student.program_level == 'UG' and student.ug_entry_type == 'Lateral')
    if is_lateral:
        try:
            diploma = getattr(student, 'diplomadetails', None)
            if not diploma:
                diploma = DiplomaDetails.objects.filter(student=student).first()
            check_fields(diploma, ['diploma_register_number', 'diploma_percentage', 'diploma_year_of_passing', 'diploma_college_name', 'diploma_college_address'])
        except Exception:
            check_fields(None, ['diploma_register_number', 'diploma_percentage', 'diploma_year_of_passing', 'diploma_college_name', 'diploma_college_address'])
    else:
        try:
            acad = getattr(student, 'academichistory', None)
            if not acad:
                acad = AcademicHistory.objects.filter(student=student).first()
            check_fields(acad, ['hsc_register_number', 'hsc_percentage', 'hsc_year_of_passing', 'hsc_school_name', 'hsc_school_address'])
        except Exception:
            check_fields(None, ['hsc_register_number', 'hsc_percentage', 'hsc_year_of_passing', 'hsc_school_name', 'hsc_school_address'])

    # 6. UG Details (for PG / PHD)
    is_pg_or_phd = (student.program_level in ['PG', 'PHD'])
    if is_pg_or_phd:
        try:
            ug = getattr(student, 'ugdetails', None)
            if not ug:
                ug = UGDetails.objects.filter(student=student).first()
            check_fields(ug, ['ug_course', 'ug_college_name', 'ug_college_address', 'ug_university', 'ug_ogpa', 'ug_year_of_passing'])
        except Exception:
            check_fields(None, ['ug_course', 'ug_college_name', 'ug_college_address', 'ug_university', 'ug_ogpa', 'ug_year_of_passing'])

    # 7. PG Details (for PHD)
    is_phd = (student.program_level == 'PHD')
    if is_phd:
        try:
            pg = getattr(student, 'pgdetails', None)
            if not pg:
                pg = PGDetails.objects.filter(student=student).first()
            check_fields(pg, ['pg_course', 'pg_college_name', 'pg_college_address', 'pg_university', 'pg_ogpa', 'pg_year_of_passing'])
        except Exception:
            check_fields(None, ['pg_course', 'pg_college_name', 'pg_college_address', 'pg_university', 'pg_ogpa', 'pg_year_of_passing'])

    # 8. Student Documents
    try:
        docs = getattr(student, 'studentdocuments', None)
        if not docs:
            docs = StudentDocuments.objects.filter(student=student).first()
        
        doc_fields = ['student_photo', 'student_id_card', 'community_certificate', 'aadhaar_card', 'sslc_marksheet', 'bank_passbook']
        if not is_lateral:
            doc_fields.append('hsc_marksheet')
        if is_pg_or_phd:
            doc_fields.append('ug_marksheet')
        if is_phd:
            doc_fields.append('pg_marksheet')
            
        check_fields(docs, doc_fields)
    except Exception:
        doc_fields = ['student_photo', 'student_id_card', 'community_certificate', 'aadhaar_card', 'sslc_marksheet', 'bank_passbook']
        if not is_lateral:
            doc_fields.append('hsc_marksheet')
        if is_pg_or_phd:
            doc_fields.append('ug_marksheet')
        if is_phd:
            doc_fields.append('pg_marksheet')
        check_fields(None, doc_fields)

    percentage = int((filled_fields / total_fields) * 100) if total_fields > 0 else 0
    return {
        'percentage': min(percentage, 100),
        'missing_fields': missing_fields,
    }


def calculate_profile_completion(student):
    """
    Calculates the percentage of the profile that is complete.
    Based on key fields in Student and related models.
    Returns an integer (0-100). Use get_profile_completion_data() for full details.
    """
    return get_profile_completion_data(student)['percentage']

def get_attendance_calendar_data(student):
    """Helper to prepare attendance data for calendar, reflecting Academic Calendar Holidays."""
    from .models import StudentAttendance
    from staffs.models import AcademicCalendarOverride

    cal_holidays = {
        ov.date: (ov.title or 'Holiday')
        for ov in AcademicCalendarOverride.objects.filter(day_type='Holiday')
    }

    all_attendance = StudentAttendance.objects.filter(student=student).select_related('subject')
    calendar_data = {}

    for record in all_attendance:
        date_key = record.date.strftime('%Y-%m-%d')
        if date_key not in calendar_data:
            calendar_data[date_key] = {
                'present_count': 0,
                'absent_count': 0,
                'holiday_count': 0,
                'is_cal_holiday': record.date in cal_holidays,
                'holiday_title': cal_holidays.get(record.date, ''),
                'classes': []
            }

        eff_status = 'Holiday' if record.date in cal_holidays else record.status
        calendar_data[date_key]['classes'].append({
            'subject': record.subject.code if record.subject else 'General',
            'status': eff_status
        })

        if eff_status in ('Present', 'OD'):
            calendar_data[date_key]['present_count'] += 1
        elif eff_status == 'Holiday':
            calendar_data[date_key]['holiday_count'] += 1
        else:
            calendar_data[date_key]['absent_count'] += 1

    # Ensure every Academic Calendar Holiday appears on the student's calendar cleanly
    for h_date, h_title in cal_holidays.items():
        date_key = h_date.strftime('%Y-%m-%d')
        if date_key not in calendar_data:
            calendar_data[date_key] = {
                'present_count': 0,
                'absent_count': 0,
                'holiday_count': 1,
                'is_cal_holiday': True,
                'holiday_title': h_title,
                'classes': [{
                    'subject': 'Academic Calendar',
                    'status': f'Holiday ({h_title})' if h_title and h_title != 'Holiday' else 'Holiday',
                }],
            }

    # Finalize colors
    final_calendar_data = {}
    for d, info in calendar_data.items():
        if info['is_cal_holiday'] or (info['holiday_count'] > 0 and info['present_count'] == 0 and info['absent_count'] == 0):
            dot_color = 'holiday'
        elif info['present_count'] == 0 and info['absent_count'] > 0:
            dot_color = 'red'  # Fully Absent
        elif info['present_count'] > 0 and info['absent_count'] > 0:
            dot_color = 'orange'  # Partial
        else:
            dot_color = 'green'  # All Present

        final_calendar_data[d] = {
            'color': dot_color,
            'details': info['classes']
        }
    return final_calendar_data

@student_login_required
def student_profile(request):
    """
    Displays the full profile (bio-data) of the student.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)
    if student.program_level == 'PHD':
        return redirect('scholar_profile')
    
    # Copy of the fetching logic from old dashboard
    from staffs.models import News
    from students.models import SportsTeam, SportsTeamAllocation
    SportsTeam.ensure_defaults()
    def get_related_or_none(model_class, student_obj):
        try:
            return model_class.objects.get(student=student_obj)
        except model_class.DoesNotExist:
            return None

    _completion_data = get_profile_completion_data(student)
    sports_allocation = SportsTeamAllocation.objects.filter(student=student).order_by('-academic_year').first()
    sports_team_obj = sports_allocation.get_team_obj() if sports_allocation else student.get_sports_team_obj()
    context = {
        'student': student,
        'diploma': get_related_or_none(DiplomaDetails, student),
        'ug': get_related_or_none(UGDetails, student),
        'pg': get_related_or_none(PGDetails, student),
        'phd': get_related_or_none(PhDDetails, student),
        'other_details': get_related_or_none(OtherDetails, student),
        'profile_completion_percentage': _completion_data['percentage'],
        'profile_missing_fields': _completion_data['missing_fields'],
        'sports_allocation': sports_allocation,
        'sports_team_obj': sports_team_obj,
        'nptel_certificates': student.nptel_certificates.all(),
    }
    return render(request, 'student_profile.html', context)


@student_login_required
def student_logout(request):
    roll_number = request.session.get('student_roll_number')
    if roll_number:
        from staffs.utils import log_audit
        log_audit(request, 'logout', actor_type='student', actor_id=roll_number, message='Student logged out')

    request.session.flush()
    try:
        del request.session['student_roll_number']
    except KeyError:
        pass
    return redirect('student_login')

from django.contrib import messages

@student_login_required
def student_editprofile(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    if student.program_level == 'PHD':
        return redirect('scholar_edit_profile')
    
    personal_info, _ = PersonalInfo.objects.get_or_create(student=student)
    student_docs, _ = StudentDocuments.objects.get_or_create(student=student)
    bank_details, _ = BankDetails.objects.get_or_create(student=student)
    other_details, _ = OtherDetails.objects.get_or_create(student=student)
    scholarship_info, _ = ScholarshipInfo.objects.get_or_create(student=student)

    if request.method == 'POST':
        # Update student details
        student.student_email = request.POST.get('student_email')
        student.save()
        
        # Update personal info - contact numbers and addresses
        personal_info.student_mobile = request.POST.get('student_mobile')
        personal_info.father_mobile = request.POST.get('father_mobile')
        personal_info.mother_mobile = request.POST.get('mother_mobile')
        personal_info.parent_email = request.POST.get('parent_email')
        personal_info.present_address = request.POST.get('present_address')
        personal_info.permanent_address = request.POST.get('permanent_address')
        personal_info.is_hosteler = (request.POST.get('is_hosteler') == 'yes')
        personal_info.save()
        
        # Update bank details
        bank_details.account_holder_name = request.POST.get('account_holder_name')
        bank_details.account_number = request.POST.get('account_number')
        bank_details.bank_name = request.POST.get('bank_name')
        bank_details.branch_name = request.POST.get('branch_name')
        bank_details.ifsc_code = request.POST.get('ifsc_code')
        bank_details.save()

        # Update Scholarship Info
        scholarship_info.is_first_graduate = (request.POST.get('is_first_graduate') == 'yes')
        scholarship_info.is_7_5_reservation = (request.POST.get('is_7_5_reservation') == 'yes')
        scholarship_info.save()
        
        # Update document uploads
        for field in ['student_photo', 'student_id_card', 'community_certificate', 'aadhaar_card', 
                      'first_graduate_certificate', 'sslc_marksheet', 'hsc_marksheet', 
                      'income_certificate', 'bank_passbook', 'driving_license',
                      'tuition_fee_challan', 'hostel_fee_challan']:
            if request.POST.get(f'clear_{field}') == 'true':
                file_field = getattr(student_docs, field, None)
                if file_field:
                    file_field.delete(save=False)
                setattr(student_docs, field, None)
            elif field in request.FILES:
                setattr(student_docs, field, request.FILES[field])
        
        student_docs.save()
        
        from staffs.utils import log_audit
        log_audit(request, 'update', actor_type='student', actor_id=student.roll_number, actor_name=student.student_name, object_type='Student', object_id=student.roll_number, message='Updated profile/personal details')

        messages.success(request, 'Your profile has been updated successfully!')
        return redirect('student_dashboard')

    context = {
        'student': student,
        'personalinfo': personal_info,
        'studentdocuments': student_docs,
        'bankdetails': bank_details,
        'scholarshipinfo': scholarship_info,
        'otherdetails': other_details,
        'skills': student.skills.all(),
        'projects': student.projects.all(),
        'nptel_certificates': student.nptel_certificates.all(),
    }
    return render(request, 'studedit.html', context)

# --- NEW PASSWORD RESET WORKFLOW (MOBILE & AADHAAR) ---

def password_reset_identify(request):
    """Step 1: User provides their Roll Number."""
    student = None
    if request.method == 'POST':
        roll_number = request.POST.get('roll_number')
        try:
            student = Student.objects.get(roll_number=roll_number)
            request.session['reset_student_pk'] = student.pk
            return redirect('password_reset_verify')
        except Student.DoesNotExist:
            messages.error(request, 'No student found with that Roll Number.')

    return render(request, 'p1.html', {'student': student})


def password_reset_verify(request):
    """Step 2: User verifies with Mobile and Aadhaar numbers OR requests OTP."""
    student_pk = request.session.get('reset_student_pk')
    if not student_pk:
        return redirect('password_reset_identify')

    try:
        student = Student.objects.get(pk=student_pk)
    except Student.DoesNotExist:
        return redirect('password_reset_identify')

    if request.method == 'POST':
        action = request.POST.get('action')
        mobile_number = request.POST.get('student_mobile')

        # --- OPTION 1: Email OTP (Requires Mobile + Email) ---
        if action == 'send_otp':
            email_address = request.POST.get('student_email')
            
            # Validation: Check if Mobile AND Email match
            if (hasattr(student, 'personalinfo') and
                student.personalinfo.student_mobile == mobile_number and 
                student.student_email == email_address):
                
                # Generate OTP
                import random
                otp = str(random.randint(100000, 999999))
                
                # Store in session with expiry
                request.session['reset_otp'] = otp
                request.session['reset_otp_expiry'] = (timezone.now() + datetime.timedelta(minutes=10)).isoformat()
                
                # Send Email
                from django.core.mail import send_mail
                from django.template.loader import render_to_string
                from django.utils.html import strip_tags
                
                # Render HTML content
                html_content = render_to_string('emails/password_reset_email.html', {
                    'otp': otp,
                    'student_name': student.student_name
                })
                plain_message = strip_tags(html_content) # Create text fallback

                try:
                    send_mail(
                            subject = "Password Reset OTP – Annamalai University - IT Department Student Portal",
                            message = plain_message,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[student.student_email],
                        html_message=html_content,
                        fail_silently=False,
                    )
                    messages.success(request, f'OTP sent to registered email.')
                except Exception as e:
                    messages.error(request, f'Failed to send email: {str(e)}')
                
                return render(request, 'p2_otp.html', {
                    'email_mask': student.student_email
                })
            else:
                 messages.error(request, 'Mobile Number or Email Address does not match our records.')

        # --- OPTION 2: Legacy Mobile/Aadhaar (Requires Mobile + Aadhaar) ---
        elif action == 'verify_details':
            aadhaar_number = request.POST.get('aadhaar_number')

            if (hasattr(student, 'personalinfo') and
                student.personalinfo.student_mobile == mobile_number and 
                student.personalinfo.aadhaar_number == aadhaar_number):
                
                request.session['reset_verified'] = True
                return redirect('password_reset_confirm')
            else:
                messages.error(request, 'Mobile Number or Aadhaar Number does not match our records.')

    # Pass student to template to display their name
    return render(request, 'p2.html', {'student': student})


def password_reset_otp_verify(request):
    """Step 2.5: Verify the entered OTP."""
    if request.method == 'POST':
        entered_otp = request.POST.get('otp')
        session_otp = request.session.get('reset_otp')
        expiry_str = request.session.get('reset_otp_expiry')
        
        if not session_otp or not expiry_str:
            messages.error(request, 'No OTP found or session expired. Please request a new one.')
            return redirect('password_reset_verify') # Redirects back effectively re-rendering p2 or needing logic

        # Check expiry
        expiry_time = datetime.datetime.fromisoformat(expiry_str)       
        if timezone.now() > expiry_time:
            messages.error(request, 'OTP has expired. Please request a new one.')
            return redirect('password_reset_identify') # Or handle better re-flow

        if entered_otp == session_otp:
            # Success
            request.session['reset_verified'] = True
            # clear OTP session
            del request.session['reset_otp']
            del request.session['reset_otp_expiry']
            return redirect('password_reset_confirm')
        else:
            messages.error(request, 'Invalid OTP. Please try again.')
            # Re-render the OTP page
            # We need student email mask again, but student obj is in session PK
            student_pk = request.session.get('reset_student_pk')
            student = Student.objects.get(pk=student_pk)
            return render(request, 'p2_otp.html', {
                 'email_mask': student.student_email
            })
            
    return redirect('password_reset_identify')


def password_reset_confirm(request):
    """Step 3: If verified, the user sets a new password."""
    student_pk = request.session.get('reset_student_pk')
    is_verified = request.session.get('reset_verified')

    if not student_pk or not is_verified:
        return redirect('password_reset_identify')

    try:
        student = Student.objects.get(pk=student_pk)
    except Student.DoesNotExist:
        return redirect('password_reset_identify')

    if request.method == 'POST':
        password = request.POST.get('password')
        confirm_password = request.POST.get('confirm_password')

        if not password or password != confirm_password:
            messages.error(request, 'Passwords do not match or are empty.')
            return render(request, 'p3.html', {'student': student})

        student.set_password(password)
        student.save()

        # Cleanup Session
        keys_to_delete = ['reset_student_pk', 'reset_verified', 'reset_otp', 'reset_otp_expiry', 'student_roll_number']
        for key in keys_to_delete:
            if key in request.session:
                del request.session[key]
        
        # Log them in? Or make them log in again.
        # User requested manual login usually safer after reset, but previous code logged them in. 
        # Requirement: "Log them in manually" was in previous code.
        request.session['student_roll_number'] = student.roll_number
        
        messages.success(request, 'Your password has been reset successfully!')
        return redirect('student_login')
        
    return render(request, 'p3.html', {'student': student})


@student_login_required
def student_attendance(request):
    """Displays student's attendance data course-wise."""
    roll_number = request.session.get('student_roll_number')
    try:
        student = Student.objects.get(roll_number=roll_number)
    except Student.DoesNotExist:
        request.session.flush()
        return redirect('student_login')
    
    from staffs.models import Subject
    from staffs.utils import get_calendar_holiday_dates
    from .models import StudentAttendance, SemesterAttendanceArchive, StudentGPA

    cal_holiday_dates = get_calendar_holiday_dates()
    subjects = Subject.objects.filter(semester=student.current_semester).order_by('code')
    
    theory_data = []
    lab_data = []
    
    # Chart Data Arrays
    chart_labels = []
    chart_present = []
    chart_absent = []
    
    total_classes_overall = 0
    present_total_overall = 0
    
    for subject in subjects:
        attendance_entries = StudentAttendance.objects.filter(
            student=student,
            subject=subject
        )
        non_cal_entries = attendance_entries.exclude(date__in=cal_holiday_dates) if cal_holiday_dates else attendance_entries
        cal_hol_cnt = attendance_entries.filter(date__in=cal_holiday_dates).count() if cal_holiday_dates else 0

        total_classes = non_cal_entries.exclude(status='Holiday').count()
        present_count = non_cal_entries.filter(status__in=['Present', 'OD']).count()
        absent_count = non_cal_entries.filter(status='Absent').count()
        holiday_count = non_cal_entries.filter(status='Holiday').count() + cal_hol_cnt
        
        if total_classes > 0:
            percentage = (present_count / total_classes) * 100
        else:
            percentage = 100.0 if holiday_count > 0 else 0
            
        subject_data = {
            'subject': subject,
            'total_classes': total_classes,
            'present': present_count,
            'absent': absent_count,
            'holiday': holiday_count,
            'percentage': round(percentage, 1),
            'status_color': 'success' if percentage >= 75 else ('warning' if percentage >= 65 else 'danger')
        }
        
        if subject.subject_type == 'Theory':
            theory_data.append(subject_data)
        elif subject.subject_type == 'Lab':
            lab_data.append(subject_data)
            
        # Stats accumulation
        total_classes_overall += total_classes
        present_total_overall += present_count

        # Populate Chart Data
        chart_labels.append(subject.code)
        chart_present.append(present_count)
        chart_absent.append(absent_count)
    
    # Combined for charts/legacy support
    attendance_data = theory_data + lab_data

    # Overall Percentage
    if total_classes_overall > 0:
        overall_percentage = (present_total_overall / total_classes_overall) * 100
    else:
        overall_percentage = 0
        
    overall_stats = {
        'total_classes': total_classes_overall,
        'present_count': present_total_overall,
        'overall_percentage': round(overall_percentage, 1),
        'attendance_status': 'Great!' if overall_percentage >= 75 else ('Needs Improvement' if overall_percentage >= 65 else 'Critical')
    }

    # Use the helper for calendar data
    calendar_data = get_attendance_calendar_data(student)

    # Build previous / archived semesters attendance stats
    archive_rows = SemesterAttendanceArchive.objects.filter(
        student=student
    ).order_by('-semester', '-academic_year', 'subject_code')

    grouped_archives = {}
    archived_sem_keys = set()
    for row in archive_rows:
        key = (row.semester, row.academic_year)
        archived_sem_keys.add(row.semester)
        if key not in grouped_archives:
            grouped_archives[key] = {
                'semester': row.semester,
                'academic_year': row.academic_year,
                'total_classes': 0,
                'attended_count': 0,
                'courses': [],
            }
        pct = float(row.attendance_percentage)
        grouped_archives[key]['total_classes'] += row.total_classes
        grouped_archives[key]['attended_count'] += row.attended_count
        grouped_archives[key]['courses'].append({
            'subject_code': row.subject_code,
            'subject_name': row.subject_name,
            'subject_type': row.subject_type,
            'course_staff_name': row.course_staff_name,
            'total_classes': row.total_classes,
            'present_count': row.present_count,
            'od_count': row.od_count,
            'attended_count': row.attended_count,
            'absent_count': row.absent_count,
            'attendance_percentage': round(pct, 1),
            'status_color': 'success' if pct >= 75 else ('warning' if pct >= 65 else 'danger'),
            'archive_source': row.get_archive_source_display(),
        })

    # Fallback to StudentGPA.subject_data for any promoted semesters missing dedicated archives
    for gpa_rec in StudentGPA.objects.filter(student=student, semester__lt=student.current_semester).order_by('-semester'):
        if gpa_rec.semester in archived_sem_keys or not gpa_rec.subject_data:
            continue
        fallback_courses = []
        tot_cls = 0
        att_cls = 0
        for item in gpa_rec.subject_data:
            pct = float(item.get('attendance_percentage', 0) or 0)
            t_c = int(item.get('total_classes', 0) or 0)
            a_c = int(item.get('attended_classes', 0) or 0)
            tot_cls += t_c
            att_cls += a_c
            fallback_courses.append({
                'subject_code': item.get('code', ''),
                'subject_name': item.get('name', ''),
                'subject_type': 'Course',
                'course_staff_name': '',
                'total_classes': t_c,
                'present_count': a_c,
                'od_count': 0,
                'attended_count': a_c,
                'absent_count': max(0, t_c - a_c),
                'attendance_percentage': round(pct, 1),
                'status_color': 'success' if pct >= 75 else ('warning' if pct >= 65 else 'danger'),
                'archive_source': 'Semester Promotion',
            })
        if fallback_courses:
            grouped_archives[(gpa_rec.semester, 'Archived')] = {
                'semester': gpa_rec.semester,
                'academic_year': 'Archived',
                'total_classes': tot_cls,
                'attended_count': att_cls,
                'courses': fallback_courses,
            }

    previous_semesters_attendance = []
    for key in sorted(grouped_archives.keys(), key=lambda k: (k[0], k[1]), reverse=True):
        grp = grouped_archives[key]
        if grp['total_classes'] > 0:
            ov_pct = round((grp['attended_count'] / grp['total_classes']) * 100, 1)
        elif grp['courses']:
            ov_pct = round(sum(c['attendance_percentage'] for c in grp['courses']) / len(grp['courses']), 1)
        else:
            ov_pct = 0.0
        grp['overall_percentage'] = ov_pct
        grp['status_color'] = 'success' if ov_pct >= 75 else ('warning' if ov_pct >= 65 else 'danger')
        previous_semesters_attendance.append(grp)

    context = {
        'student': student,
        'attendance_data': attendance_data, # Restored for charts
        'theory_data': theory_data,
        'lab_data': lab_data,
        'overall_stats': overall_stats,
        'chart_data': {
            'labels': chart_labels,
            'present': chart_present,
            'absent': chart_absent
        },
        'calendar_data': calendar_data,
        'previous_semesters_attendance': previous_semesters_attendance,
    }
    
    return render(request, 'student_attendance.html', context)


@student_login_required
def student_marks(request):
    """Displays student's marks with pre-processed chart data."""
    roll_number = request.session.get('student_roll_number')
    try:
        student = Student.objects.get(roll_number=roll_number)
    except Student.DoesNotExist:
        request.session.flush()
        return redirect('student_login')
    
    from staffs.models import Subject
    from .models import StudentMarks
    
    subjects = Subject.objects.filter(semester=student.current_semester).order_by('code')
    
    marks_data = []
    
    # Chart Data Arrays
    radar_labels = []
    radar_test1 = []
    radar_test2 = []
    radar_internal = []
    
    has_any_data = False
    
    for subject in subjects:
        try:
            marks = StudentMarks.objects.get(student=student, subject=subject)
            
            # Normalize marks (None -> 0 for calculations)
            t1 = marks.test1_marks if marks.test1_marks is not None else 0
            t2 = marks.test2_marks if marks.test2_marks is not None else 0
            internal = marks.internal_marks if marks.internal_marks is not None else 0
            
            has_data = True
            has_any_data = True
            
            marks_data.append({
                'subject': {
                    'name': subject.name,
                    'code': subject.code,
                    'semester': subject.semester
                },
                'test1': marks.test1_marks, # Keep None for display as "-"
                'test2': marks.test2_marks,
                'internal': marks.internal_marks,
                'has_data': True
            })
            
            # Populate Chart Data
            radar_labels.append(subject.code)
            radar_test1.append(t1)
            radar_test2.append(t2)
            radar_internal.append(internal)
            
        except StudentMarks.DoesNotExist:
            marks_data.append({
                'subject': {
                    'name': subject.name,
                    'code': subject.code,
                    'semester': subject.semester
                },
                'test1': None,
                'test2': None,
                'internal': None,
                'has_data': False
            })
            # Still add label for radar to show missing subject gap
            radar_labels.append(subject.code)
            radar_test1.append(0)
            radar_test2.append(0)
            radar_internal.append(0)
    
    # If we have subjects, we should show the empty chart frame at least
    if radar_labels:
        has_any_data = True

    context = {
        'student': student,
        'marks_data': marks_data,
        'has_any_data': has_any_data,
        'chart_data': {
            'labels': radar_labels,
            'test1': radar_test1,
            'test2': radar_test2,
            'internal': radar_internal
        }
    }
    
    return render(request, 'student_marks.html', context)


@student_login_required
def export_student_marks_csv(request):
    """Export student marks to CSV."""
    import csv
    from django.http import HttpResponse
    from staffs.models import Subject
    from .models import StudentMarks

    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="Marks_{student.roll_number}.csv"'
    
    writer = csv.writer(response)
    writer.writerow(['Subject Code', 'Subject Name', 'Test 1', 'Test 2', 'Internal'])
    
    subjects = Subject.objects.filter(semester=student.current_semester).order_by('code')
    
    for subject in subjects:
        try:
            marks = StudentMarks.objects.get(student=student, subject=subject)
            writer.writerow([
                subject.code,
                subject.name,
                marks.test1_marks if marks.test1_marks is not None else '-',
                marks.test2_marks if marks.test2_marks is not None else '-',
                marks.internal_marks if marks.internal_marks is not None else '-'
            ])
        except StudentMarks.DoesNotExist:
            writer.writerow([subject.code, subject.name, '-', '-', '-'])
            
    return response


@student_login_required
def cgpa_history(request):
    """
    Displays the detailed CGPA history of the student with visualizations and AI insights.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    # Fetch all stored GPA records
    gpa_records = StudentGPA.objects.filter(student=student).order_by('semester')

    # Prepare data for visualizations
    semesters = []
    gpas = []
    cgpas = []
    
    cumulative_points = 0
    cumulative_credits = 0
    
    detailed_history = []
    
    
    # For Analysis
    theory_points = []
    lab_points = []
    
    grade_points_map = {
        'O': 10, 'A+': 9, 'A': 8, 'B+': 7, 'B': 6, 'C': 5, 'RA': 0, 'AB': 0
    }

    for record in gpa_records:
        semesters.append(f"Sem {record.semester}")
        gpas.append(record.gpa)
        
        # Calculate running CGPA
        cumulative_points += (record.gpa * record.total_credits)
        cumulative_credits += record.total_credits
        
        current_cgpa = round(cumulative_points / cumulative_credits, 2) if cumulative_credits > 0 else 0.0
        cgpas.append(current_cgpa)
        
        subjects = record.subject_data if record.subject_data else []
        
        # Collect detailed stats
        for sub in subjects:
            grade = sub.get('grade')
            # Assuming subject code implies type or we just blindly trust specific naming if available
            # In absence of strict type in JSON, we rely on 'subject_type' field if we had it joined.
            # Since we store JSON, let's try to infer or just collect all.
            # For this 'standout' feature, we'll try to guess based on simple heuristic or just general stats.
            
            pts = grade_points_map.get(grade, 0)
            if 'LAB' in sub.get('name', '').upper() or 'PRACTICAL' in sub.get('name', '').upper():
                lab_points.append(pts)
            else:
                theory_points.append(pts)

        detailed_history.append({
            'semester': record.semester,
            'gpa': record.gpa,
            'cgpa': current_cgpa,
            'credits': record.total_credits,
            'subjects': subjects
        })

    # Summary Stats
    if gpas:
        max_gpa = max(gpas)
        min_gpa = min(gpas)
        avg_gpa = round(sum(gpas) / len(gpas), 2)
        latest_cgpa = cgpas[-1] if cgpas else 0.0
    else:
        max_gpa = min_gpa = avg_gpa = latest_cgpa = 0.0

    # --- AI Insights Logic ---
    insights = []
    
    # 1. Trend Analysis
    if len(gpas) >= 3:
        last_3 = gpas[-3:]
        if last_3[0] < last_3[1] < last_3[2]:
            insights.append("Your performance is on a consistent upward trajectory over the last 3 semesters. Keep it up!")
        elif last_3[0] > last_3[1] > last_3[2]:
            insights.append("We've noticed a slight dip in recent semesters. Consider focusing on core subjects.")
        elif max(last_3) - min(last_3) < 0.5:
            insights.append("You demonstrate remarkable consistency in your academic performance.")
    
    # 2. Strength Area
    avg_theory = sum(theory_points)/len(theory_points) if theory_points else 0
    avg_lab = sum(lab_points)/len(lab_points) if lab_points else 0
    
    if avg_lab > avg_theory + 1:
        insights.append("You show exceptional practical skills, consistently scoring higher in Laboratory courses.")
    elif avg_theory > avg_lab + 1:
        insights.append("Your theoretical understanding is your strong suit, outpacing your practical grades.")
    
    # 3. Peak
    if gpas:
        best_sem_idx = gpas.index(max(gpas))
        insights.append(f"Semester {detailed_history[best_sem_idx]['semester']} was your peak performance era so far.")

    if not insights:
        insights.append("Maintain your focus and continue working towards your academic goals.")

    context = {
        'student': student,
        'semesters': semesters,
        'gpas': gpas,
        'cgpas': cgpas,
        'detailed_history': detailed_history,
        'detailed_history': detailed_history,
        'insights': insights,
        'summary': {
            'max_gpa': max_gpa,
            'min_gpa': min_gpa,
            'avg_gpa': avg_gpa,
            'latest_cgpa': latest_cgpa
        }
    }
    return render(request, 'cgpa_history.html', context)

@student_login_required
def export_student_attendance_csv(request):
    """Export student attendance summary to CSV."""
    import csv
    from django.http import HttpResponse
    from staffs.models import Subject
    from .models import StudentAttendance
    
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="Attendance_{student.roll_number}.csv"'
    
    writer = csv.writer(response)
    writer.writerow(['Subject Code', 'Subject Name', 'Total Classes', 'Present', 'Absent', 'Percentage', 'Status'])
    
    subjects = Subject.objects.filter(semester=student.current_semester).order_by('code')
    from staffs.utils import get_calendar_holiday_dates
    cal_holiday_dates = get_calendar_holiday_dates()

    for subject in subjects:
        attendance_entries = StudentAttendance.objects.filter(student=student, subject=subject).exclude(status='Holiday')
        if cal_holiday_dates:
            attendance_entries = attendance_entries.exclude(date__in=cal_holiday_dates)
        total = attendance_entries.count()
        present = attendance_entries.filter(status__in=['Present', 'OD']).count()
        absent = attendance_entries.filter(status='Absent').count()
        
        percentage = (present / total * 100) if total > 0 else 0
        percentage_str = f"{percentage:.2f}%"
        
        status = 'Good' if percentage >= 75 else 'Average' if percentage >= 65 else 'Low'
        
        writer.writerow([
            subject.code,
            subject.name,
            total,
            present,
            absent,
            percentage_str,
            status
        ])
            
    return response


@student_login_required
def resume_builder(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    # Forms
    skill_form = StudentSkillForm()
    project_form = StudentProjectForm()

    if request.method == 'POST':
        if 'add_skill' in request.POST:
            skill_form = StudentSkillForm(request.POST)
            if skill_form.is_valid():
                skill = skill_form.save(commit=False)
                skill.student = student
                skill.save()
                messages.success(request, 'Skill added successfully!')
                return redirect('resume_builder')
        
        elif 'add_project' in request.POST:
            project_form = StudentProjectForm(request.POST)
            if project_form.is_valid():
                project = project_form.save(commit=False)
                project.student = student
                project.save()
                messages.success(request, 'Project added successfully!')
                return redirect('resume_builder')
                
        elif 'delete_skill' in request.POST:
            skill_id = request.POST.get('skill_id')
            StudentSkill.objects.filter(id=skill_id, student=student).delete()
            messages.success(request, 'Skill deleted.')
            return redirect('resume_builder')
            
        elif 'delete_project' in request.POST:
            project_id = request.POST.get('project_id')
            StudentProject.objects.filter(id=project_id, student=student).delete()
            messages.success(request, 'Project deleted.')
            return redirect('resume_builder')

    context = {
        'student': student,
        'skills': student.skills.all(),
        'projects': student.projects.all(),
        'skill_form': skill_form,
        'project_form': project_form,
    }
    return render(request, 'resume_builder.html', context)


@student_login_required
def generate_resume_pdf(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    # Fetch subjects for coursework section
    from staffs.models import Subject
    subjects = Subject.objects.filter(semester=student.current_semester)
    
    # Check for AI Data in Session
    ai_data = request.session.get('ai_resume_data', None)
    
    # If standard type requested, force ignore AI data
    if request.GET.get('type') == 'standard':
        ai_data = None
    
    # Gather all data
    context = {
        'student': student,
        'personal': getattr(student, 'personalinfo', None),
        'academic': getattr(student, 'academichistory', None),
        'diploma': getattr(student, 'diplomadetails', None),
        'ug': getattr(student, 'ugdetails', None),
        'pg': getattr(student, 'pgdetails', None),
        'phd': getattr(student, 'phddetails', None),
        'skills': student.skills.all(),
        'projects': student.projects.all(),
        'ai_data': ai_data,
        'other': getattr(student, 'otherdetails', None), 
        'coursework': subjects,
    }
    
    # 3. Create PDF
    template_path = 'resume_template.html'
    template = get_template(template_path)
    html = template.render(context)
    
    response = HttpResponse(content_type='application/pdf')
    # Custom filename: Name_rollnumber_Resume.pdf
    filename = f"{student.student_name.replace(' ', '_')}_{student.roll_number}_Resume.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    
    pisa_status = pisa.CreatePDF(
       html, dest=response
    )
    
    if pisa_status.err:
       return HttpResponse('We had some errors <pre>' + html + '</pre>')
    return response



@require_http_methods(["POST"])
def ai_generate_resume(request):
    """
    Generate AI-enhanced resume content for the logged-in student.
    """
    # 1. Authentication check
    roll_number = request.session.get('student_roll_number')
    if not roll_number:
        return JsonResponse({
            'error': 'Authentication required',
            'message': 'Please log in to generate your resume.'
        }, status=401)
    
    try:
        student = Student.objects.select_related(
            'ugdetails', 'pgdetails', 'phddetails', 'personalinfo'
        ).prefetch_related(
            'skills', 'projects'
        ).get(roll_number=roll_number)
    except Student.DoesNotExist:
        return JsonResponse({
            'error': 'Student not found',
            'message': 'Your student profile could not be found.'
        }, status=404)
    
    # 2. Gather comprehensive student data
    try:
        student_data = _prepare_student_data(student)
    except Exception as e:
        logger.error(f"Error preparing student data for {roll_number}: {str(e)}")
        return JsonResponse({
            'error': 'Data preparation failed',
            'message': 'Unable to prepare your information. Please try again.'
        }, status=500)
    
    # 3. Check if minimum data exists
    if not student_data['department']:
        return JsonResponse({
            'error': 'Incomplete profile',
            'message': 'Please complete your academic information before generating a resume.'
        }, status=400)
    
    # 4. Call AI service
    logger.info(f"Generating AI resume for {student.student_name} ({roll_number})")
    ai_result = ai_utils.generate_resume_content(student_data)
    
    # 5. Handle AI service errors
    if 'error' in ai_result:
        logger.error(f"AI generation failed for {roll_number}: {ai_result['error']}")
        return JsonResponse({
            'error': 'AI generation failed',
            'message': ai_result['error'],
            'fallback': 'You can still download your resume with existing data.'
        }, status=500)
    
    # 6. Store in session with metadata
    request.session['ai_resume_data'] = {
        **ai_result,
        'generated_at': str(timezone.now()),
        'student_name': student.student_name,
        'version': '2.0'
    }
    request.session.modified = True
    
    # 7. Return success with preview data
    return JsonResponse({
        'success': True,
        'message': 'Resume generated successfully!',
        'data': {
            'summary_preview': ai_result.get('summary', '')[:150] + '...',
            'project_count': len(ai_result.get('projects_enhanced', [])),
            'skill_count': len(ai_result.get('hard_skills', [])),
            'generated_at': str(timezone.now())
        }
    })


def _prepare_student_data(student):
    """
    Extract and structure all relevant student data for AI processing.
    """
    # Get skills with proficiency levels
    skills = []
    for skill in student.skills.all():
        skill_str = skill.skill_name
        if skill.proficiency:
            skill_str += f" ({skill.proficiency})"
        skills.append(skill_str)
    
    # Get projects with full details
    projects = []
    for project in student.projects.all():
        projects.append({
            'title': project.title,
            'role': project.role or 'Developer',
            'description': project.description,
            'technologies': project.technologies or '',
            'link': project.link if hasattr(project, 'link') else None
        })
    
    # Determine department/specialization
    department = _get_student_department(student)
    
    return {
        'name': student.student_name,
        'email': student.student_email,
        'degree': student.program_level,
        'department': department,
        'skills': skills,
        'projects': projects,
        'joining_year': student.joining_year if hasattr(student, 'joining_year') else None
    }


def _get_student_department(student):
    """
    Extract department/specialization based on program level.
    """
    if student.program_level == 'UG' and hasattr(student, 'ugdetails'):
        return student.ugdetails.ug_course or 'Engineering'
    elif student.program_level == 'PG' and hasattr(student, 'pgdetails'):
        return student.pgdetails.pg_course or 'Postgraduate Studies'
    elif student.program_level == 'PHD' and hasattr(student, 'phddetails'):
        return student.phddetails.phd_specialization or 'Doctoral Research'
    return 'Engineering'  # Fallback


@require_http_methods(["POST"])
def clear_ai_resume(request):
    """
    Clear AI-generated resume data from session.
    """
    if 'ai_resume_data' in request.session:
        del request.session['ai_resume_data']
        request.session.modified = True
        return JsonResponse({'success': True, 'message': 'AI resume data cleared.'})
    
    return JsonResponse({'success': False, 'message': 'No AI resume data to clear.'})


@student_login_required
def bonafide_list(request):
    """Lists student's bonafide requests."""
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    requests = BonafideRequest.objects.filter(student=student).order_by('-created_at')

    # Count for visual limit display & check
    now = timezone.now()
    start_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    monthly_count = BonafideRequest.objects.filter(
        student=student,
        created_at__gte=start_month
    ).count()
    limit = 2
    
    # Handle New Request Submission (if done from this page)
    # Handle New Request Submission (if done from this page)
    if request.method == 'POST':
        reason = request.POST.get('reason')
        if not reason:
             messages.error(request, 'Reason is required.')
        else:
            # Unlimited requests
            BonafideRequest.objects.create(student=student, reason=reason)
            
            # --- EMAIL NOTIFICATION ---
            try:
                from django.core.mail import send_mail
                from django.conf import settings
                from staffs.models import Staff
                from django.template.loader import render_to_string
                from django.utils.html import strip_tags
                
                office_staff = Staff.objects.filter(role='Office Staff', is_active=True).values_list('email', flat=True)
                recipient_list = list(office_staff)
                
                if recipient_list:
                    subject = f"New Bonafide Request - {student.student_name} ({student.roll_number})"
                    message = f"A new bonafide request has been submitted by {student.student_name} (Roll No: {student.roll_number}, Semester: {student.current_semester}).\n\nReason: {reason}\n\nPlease log in to the portal to process the request."
                    html_message = render_to_string('emails/bonafide_status.html', {'student_name': 'Office Staff', 'message': message})
                    send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, recipient_list, html_message=html_message, fail_silently=True)
            except Exception as e:
                print(f"Error sending bonafide email: {e}")
            # ---------------------------

            messages.success(request, 'Bonafide Request submitted successfully to Office!')
            return redirect('bonafide_list')

    return render(request, 'bonafide_list.html', {
        'requests': requests, 
        'student': student,
        'monthly_count': monthly_count,
        'limit': limit
    })

@student_login_required
def download_bonafide(request, request_id):
    """Generates PDF for approved bona fide certificate."""
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    bonafide = get_object_or_404(BonafideRequest, id=request_id, student=student)
    
    if bonafide.status not in ['Signed', 'Collected', 'Ready for Collection']:
        messages.error(request, 'Certificate is not ready for download yet.')
        return redirect('bonafide_list')
        
    template_path = 'bonafide_certificate_pdf.html'
    context = {
        'bonafide': bonafide,
        'student': student,
        'date': timezone.now()
    }
    
    response = HttpResponse(content_type='application/pdf')
    filename = f"Bonafide_{student.roll_number}_{bonafide.id}.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    
    template = get_template(template_path)
    html = template.render(context)
    
    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
       return HttpResponse('We had some errors <pre>' + html + '</pre>')
    return response
    

@require_http_methods(["GET"])
def get_ai_resume_status(request):
    """
    Check if AI-generated resume exists in session.
    """
    ai_data = request.session.get('ai_resume_data')
    
    if ai_data:
        return JsonResponse({
            'exists': True,
            'generated_at': ai_data.get('generated_at'),
            'version': ai_data.get('version'),
            'preview': {
                'summary': ai_data.get('summary', '')[:100] + '...',
                'project_count': len(ai_data.get('projects_enhanced', [])),
                'skill_count': len(ai_data.get('hard_skills', []))
            }
        })
    
    return JsonResponse({'exists': False})

# --- Leave Request Views ---

@student_login_required
def apply_leave(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    if request.method == 'POST':
        form = LeaveRequestForm(request.POST, request.FILES)
        if form.is_valid():
            leave_request = form.save(commit=False)
            leave_request.student = student
            leave_request.save()
            
            # --- EMAIL NOTIFICATION ---
            try:
                from django.core.mail import send_mail
                from django.conf import settings
                from staffs.models import Staff
                from django.template.loader import render_to_string
                from django.utils.html import strip_tags
                
                class_incharges = Staff.objects.filter(
                    role='Class Incharge', 
                    assigned_semester=student.current_semester, 
                    is_active=True
                ).values_list('email', flat=True)
                
                recipient_list = list(class_incharges)
                
                if not recipient_list:
                    hods = Staff.objects.filter(role='HOD', is_active=True).values_list('email', flat=True)
                    recipient_list = list(hods)
                
                if recipient_list:
                    subject = f"New Leave Request - {student.student_name} ({student.roll_number})"
                    message = f"A new leave request has been submitted by {student.student_name} (Roll No: {student.roll_number}, Semester: {student.current_semester}).\n\nPlease log in to the portal to review the request."
                    html_message = render_to_string('emails/student_leave.html', {'user_name': 'Staff Member', 'message': message})
                    send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, recipient_list, html_message=html_message, fail_silently=True)
            except Exception as e:
                print(f"Error sending leave email: {e}")
            # ---------------------------

            messages.success(request, 'Leave request submitted successfully!')
            return redirect('leave_history')
    else:
        form = LeaveRequestForm()
    
    return render(request, 'leave_apply.html', {'form': form, 'student': student})

@student_login_required
def leave_history(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    # Fetch all requests ordered by latest first
    leaves = LeaveRequest.objects.filter(student=student).order_by('-created_at')
    
    return render(request, 'leave_list.html', {'student': student, 'leaves': leaves})

@student_login_required
def request_bonafide(request):
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)

    if request.method == 'POST':
        bonafide_type = request.POST.get('bonafide_type')
        
        # Construct the final reason string based on type
        final_reason = bonafide_type
        
        if bonafide_type == 'Educational Loan':
            bank = request.POST.get('bank_name', '').strip()
            branch = request.POST.get('branch_name', '').strip()
            if bank and branch:
                final_reason = f"Educational Loan - Bank: {bank}, Branch: {branch}"
            else:
                 messages.error(request, 'Bank and Branch names are required for Educational Loan.')
                 return redirect('bonafide_list')
        
        elif bonafide_type == 'Other':
            custom_reason = request.POST.get('custom_reason', '').strip()
            if custom_reason:
                final_reason = custom_reason
            else:
                messages.error(request, 'Please specify the reason.')
                return redirect('bonafide_list')
        
        if not final_reason:
             messages.error(request, 'Reason is required.')
             return redirect('bonafide_list')
        
        # Unlimited requests
        BonafideRequest.objects.create(student=student, reason=final_reason, status='Pending Office Approval')
        
        # --- EMAIL NOTIFICATION ---
        try:
            from django.core.mail import send_mail
            from django.conf import settings
            from staffs.models import Staff
            from django.template.loader import render_to_string
            from django.utils.html import strip_tags
            
            office_staff = Staff.objects.filter(role='Office Staff', is_active=True).values_list('email', flat=True)
            recipient_list = list(office_staff)
            
            if recipient_list:
                subject = f"New Bonafide Request - {student.student_name} ({student.roll_number})"
                message = f"A new bonafide request has been submitted by {student.student_name} (Roll No: {student.roll_number}, Semester: {student.current_semester}).\n\nReason: {final_reason}\n\nPlease log in to the portal to process the request."
                html_message = render_to_string('emails/bonafide_status.html', {'student_name': 'Office Staff', 'message': message})
                send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, recipient_list, html_message=html_message, fail_silently=True)
        except Exception as e:
            print(f"Error sending bonafide email: {e}")
        # ---------------------------

        messages.success(request, 'Bonafide Request submitted successfully to Office!')
        return redirect('bonafide_list')
    
    return redirect('bonafide_list')

def upload_result(request):
    """Allows students to upload result screenshots for their current semester subjects."""
    if 'student_roll_number' not in request.session:
        return redirect('student_login')
    
    student = Student.objects.get(roll_number=request.session['student_roll_number'])
    
    # Fetch subjects for the student's current semester
    from staffs.models import Subject
    from django.shortcuts import get_object_or_404
    from .models import ResultScreenshot
    from django.contrib import messages
    subjects = Subject.objects.filter(semester=student.current_semester)
    
    if request.method == 'POST':
        subject_id = request.POST.get('subject')
        screenshot = request.FILES.get('screenshot')
        
        if subject_id and screenshot:
            subject = get_object_or_404(Subject, id=subject_id)
            
            # Save the screenshot
            ResultScreenshot.objects.create(student=student, subject=subject, screenshot=screenshot)
            
            messages.success(request, 'Result screenshot uploaded successfully.')
            return redirect('upload_result')
        else:
            messages.error(request, 'Please select a subject and upload a file.')
            
    return render(request, 'student/upload_result.html', {'subjects': subjects})


# --- GPA Calculator Views ---

@student_login_required
def gpa_calculator(request):
    """Renders the GPA Calculator page."""
    roll_number = request.session.get('student_roll_number')
    student = Student.objects.get(roll_number=roll_number)
    
    # Fetch existing GPA records
    gpa_records = StudentGPA.objects.filter(student=student).order_by('semester')
    
    context = {
        'student': student,
        'gpa_records': gpa_records,
        'range_8': range(1, 9)
    }
    return render(request, 'gpa_calculator.html', context)


@student_login_required
@require_http_methods(["POST"])
def extract_grades_api(request):
    """API to extract grades from uploaded image using Gemini."""
    try:
        if 'result_image' not in request.FILES:
            return JsonResponse({'error': 'No image uploaded'}, status=400)
        
        image_file = request.FILES['result_image']
        
        # Call AI Utility (API Key handled by env)
        extraction_result = ai_utils.extract_grades_from_image(image_file)
        
        if 'error' in extraction_result:
            return JsonResponse({'error': extraction_result['error']}, status=500)
            
        return JsonResponse(extraction_result)

    except Exception as e:
        logger.error(f"GPA Extraction Error: {str(e)}")
        return JsonResponse({'error': str(e)}, status=500)


@student_login_required
@require_http_methods(["POST"])
def save_gpa_api(request):
    """API to save calculated GPA for a semester."""
    try:
        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        
        data = json.loads(request.body)
        semester = int(data.get('semester'))
        gpa = float(data.get('gpa'))
        total_credits = float(data.get('total_credits', 0))
        subject_data = data.get('subject_data', []) # Function to store subject details

        # Update or Create Record
        record, created = StudentGPA.objects.update_or_create(
            student=student,
            semester=semester,
            defaults={
                'gpa': gpa,
                'total_credits': total_credits,
                'subject_data': subject_data
            }
        )
        
        return JsonResponse({
            'success': True, 
            'message': f"GPA for Sem {semester} saved successfully!",
            'cgpa': calculate_cgpa(student) # Return updated CGPA
        })

    except Exception as e:
        logger.error(f"Save GPA Error: {str(e)}")
        return JsonResponse({'error': str(e)}, status=500)

@student_login_required
@require_http_methods(["GET"])
def get_gpa_data(request):
    """API to fetch stored GPA and Subject Data for a specific semester."""
    try:
        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        semester = request.GET.get('semester')
        
        if not semester:
            return JsonResponse({'error': 'Semester required'}, status=400)

        record = StudentGPA.objects.filter(student=student, semester=semester).first()
        
        if record:
            return JsonResponse({
                'found': True,
                'gpa': record.gpa,
                'total_credits': record.total_credits,
                'subject_data': record.subject_data or []
            })
        else:
            return JsonResponse({'found': False})

    except Exception as e:
        logger.error(f"Fetch GPA Data Error: {str(e)}")
        return JsonResponse({'error': str(e)}, status=500)

def calculate_cgpa(student):
    """Helper to calculate CGPA from stored records."""
    records = StudentGPA.objects.filter(student=student)
    if not records.exists():
        return 0.0
        
    total_points = sum(r.gpa * r.total_credits for r in records)
    total_credits = sum(r.total_credits for r in records)
    
    if total_credits == 0:
        return 0.0
        
    return round(total_points / total_credits, 2)

# --- Skills & Projects APIs ---

@require_POST
@student_login_required
def add_skill_api(request):
    try:
        data = json.loads(request.body)
        skill_name = data.get('skill_name')
        proficiency = data.get('proficiency', 'Intermediate')
        
        if not skill_name:
             return JsonResponse({'success': False, 'error': 'Skill name is required'})

        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        
        skill = StudentSkill.objects.create(
            student=student, 
            skill_name=skill_name,
            proficiency=proficiency
        )
        return JsonResponse({'success': True, 'id': skill.id})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})

@require_POST
@student_login_required
def delete_skill_api(request):
    try:
        data = json.loads(request.body)
        skill_id = data.get('skill_id')
        
        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        
        StudentSkill.objects.filter(id=skill_id, student=student).delete()
        return JsonResponse({'success': True})
    except Exception as e:
         return JsonResponse({'success': False, 'error': str(e)})

# Force Server Reload

@require_POST
@student_login_required
def add_project_api(request):
    try:
        data = json.loads(request.body)
        title = data.get('title')
        description = data.get('description')
        role = data.get('role', '')
        link = data.get('link', '')
        
        if not title or not description:
             return JsonResponse({'success': False, 'error': 'Title and Description are required'})

        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        
        project = StudentProject.objects.create(
            student=student, 
            title=title,
            description=description,
            role=role,
            project_link=link
        )
        return JsonResponse({'success': True, 'id': project.id})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)})

@require_POST
@student_login_required
def delete_project_api(request):
    try:
        data = json.loads(request.body)
        project_id = data.get('project_id')
        
        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)
        
        StudentProject.objects.filter(id=project_id, student=student).delete()
        return JsonResponse({'success': True})
    except Exception as e:
         return JsonResponse({'success': False, 'error': str(e)})


@require_POST
@student_login_required
def add_nptel_api(request):
    """Upload a student NPTEL certificate with course name, mark (0-100), and certificate file."""
    from decimal import Decimal, InvalidOperation
    from django.core.exceptions import ValidationError

    try:
        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)

        course_name = (request.POST.get('course_name') or '').strip()
        mark_raw = (request.POST.get('mark') or '').strip()
        certificate_file = request.FILES.get('certificate_file')

        if not course_name:
            return JsonResponse({'success': False, 'error': 'Course / Certificate name is required.'}, status=400)

        try:
            mark = Decimal(mark_raw)
        except (InvalidOperation, TypeError):
            return JsonResponse({'success': False, 'error': 'Enter a valid numeric score between 0 and 100.'}, status=400)

        if mark < 0 or mark > 100:
            return JsonResponse({'success': False, 'error': 'Score / Mark must be between 0 and 100.'}, status=400)

        if not certificate_file:
            return JsonResponse({'success': False, 'error': 'Certificate file (PDF or Image) is required.'}, status=400)

        ext = os.path.splitext(certificate_file.name)[1].lower()
        if ext not in {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}:
            return JsonResponse({'success': False, 'error': 'Only PDF or image files (.pdf, .png, .jpg, .jpeg, .webp) are allowed.'}, status=400)

        cert = StudentNPTELCertificate(
            student=student,
            course_name=course_name,
            mark=mark,
            certificate_file=certificate_file,
        )
        try:
            cert.full_clean()
        except ValidationError as ve:
            msg = '; '.join([m for errs in ve.message_dict.values() for m in errs]) if hasattr(ve, 'message_dict') else str(ve)
            return JsonResponse({'success': False, 'error': msg}, status=400)

        cert.save()
        return JsonResponse({
            'success': True,
            'id': cert.id,
            'course_name': cert.course_name,
            'mark': f"{cert.mark:.2f}",
            'file_url': cert.certificate_file.url if cert.certificate_file else '',
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


@require_POST
@student_login_required
def delete_nptel_api(request):
    """Delete a student's NPTEL certificate record."""
    try:
        data = json.loads(request.body)
        nptel_id = data.get('nptel_id')

        roll_number = request.session.get('student_roll_number')
        student = Student.objects.get(roll_number=roll_number)

        deleted_count, _ = StudentNPTELCertificate.objects.filter(id=nptel_id, student=student).delete()
        if not deleted_count:
            return JsonResponse({'success': False, 'error': 'Certificate not found.'}, status=404)
        return JsonResponse({'success': True})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

# --- Test Notification ---
from webpush import send_group_notification

@student_login_required
def send_test_notification(request):
    if request.method == 'POST':
        try:
            # Handle both JSON and Form data
            import json
            if request.content_type == 'application/json':
                data = json.loads(request.body)
                message = data.get('message', 'Test Notification')
            else:
                message = request.POST.get('message', 'Test Notification')

            roll_number = request.session.get('student_roll_number')
            if not roll_number:
                return JsonResponse({'status': 'error', 'message': 'Not logged in'}, status=401)
            
            group_name = f'student_{roll_number}'
            
            payload = {
                "head": "Test Notification",
                "body": message,
                "icon": "/static/images/logo.png", 
                "url": request.build_absolute_uri('/dashboard/')
            }
            
            # Send to the group (which should contain this user's subscription)
            send_group_notification(group_name=group_name, payload=payload, ttl=1000)
            return JsonResponse({'status': 'success', 'message': 'Notification sent!'})
        except Exception as e:
             return JsonResponse({'status': 'error', 'message': str(e)}, status=500)
    return JsonResponse({'status': 'error', 'message': 'Invalid method'}, status=405)


@student_login_required
def upload_fee_challan(request):
    if request.method == 'POST':
        roll_number = request.session.get('student_roll_number')
        if not roll_number:
            return redirect('student_login')
        student = Student.objects.get(roll_number=roll_number)
        scholarship_info, _ = ScholarshipInfo.objects.get_or_create(student=student)
        
        is_7_5 = (request.POST.get('is_7_5_reservation') == 'yes')
        scholarship_info.is_7_5_reservation = is_7_5
        scholarship_info.save()
        
        if not is_7_5:
            from students.models import FeeChallanRecord
            academic_year = request.POST.get('academic_year')
            if academic_year:
                academic_year = int(academic_year)
                is_hosteler = (request.POST.get('is_hosteler') == 'yes')
                
                record, created = FeeChallanRecord.objects.get_or_create(
                    student=student, 
                    academic_year=academic_year,
                    defaults={'is_hosteler': is_hosteler}
                )
                
                record.is_hosteler = is_hosteler
                if 'tuition_fee_challan' in request.FILES:
                    record.tuition_fee_challan = request.FILES['tuition_fee_challan']
                if 'hostel_fee_challan' in request.FILES:
                    record.hostel_fee_challan = request.FILES['hostel_fee_challan']
                
                record.save()
                messages.success(request, f'Fee challans for Year {academic_year} uploaded successfully!')
            else:
                messages.error(request, 'Please select an academic year.')
        else:
            messages.success(request, '7.5% Category marked successfully. No challans needed.')
        
        if student.program_level == 'PHD':
            return redirect('scholar_dashboard')
        return redirect('student_dashboard')

    return redirect('student_dashboard')


def apply_document_request(request):
    """
    Student view to apply for original marksheets (X, XII), TC, or other certificates,
    and track borrowing / return status.
    """
    if 'student_id' not in request.session and 'student_roll_number' not in request.session:
        return redirect('students:student_login')

    student_id = request.session.get('student_id')
    roll_number = request.session.get('student_roll_number')

    if student_id:
        student = get_object_or_404(Student, pk=student_id)
    else:
        student = get_object_or_404(Student, roll_number=roll_number)

    if request.method == 'POST':
        document_type = request.POST.get('document_type', '').strip()
        reason = request.POST.get('reason', '').strip()
        expected_return_date = request.POST.get('expected_return_date', '').strip() or None

        if not document_type or not reason:
            messages.error(request, 'Please specify both the document type and purpose/reason.')
            return redirect('apply_document_request')

        # Check for existing active/unreturned request for the same document type
        existing = DocumentRequest.objects.filter(
            student=student,
            document_type=document_type,
            status__in=['Pending', 'Ready for Collection', 'Collected (Not Returned)']
        ).first()

        if existing:
            messages.warning(
                request,
                f"You already have an active request or borrowed instance for '{document_type}' (Status: {existing.get_status_display()}). "
                f"Please clear or return the previous document first."
            )
            return redirect('apply_document_request')

        # Create new DocumentRequest
        doc_req = DocumentRequest.objects.create(
            student=student,
            document_type=document_type,
            reason=reason,
            expected_return_date=expected_return_date,
            status='Pending'
        )

        messages.success(
            request,
            f"Your request for '{doc_req.get_document_type_display()}' has been submitted to the Department Office."
        )
        return redirect('apply_document_request')

    requests_list = DocumentRequest.objects.filter(student=student).order_by('-created_at')
    unreturned_count = requests_list.filter(status='Collected (Not Returned)').count()

    context = {
        'student': student,
        'requests_list': requests_list,
        'unreturned_count': unreturned_count,
        'document_choices': DocumentRequest.DOCUMENT_CHOICES,
    }
    return render(request, 'students/apply_document_request.html', context)


def apply_scholarship(request):
    """View for students to view and apply for various institutional and Govt scholarships."""
    student_id = request.session.get('student_id')
    roll_number = request.session.get('student_roll_number')

    if student_id:
        student = get_object_or_404(Student, pk=student_id)
    elif roll_number:
        student = get_object_or_404(Student, roll_number=roll_number)
    else:
        messages.error(request, 'Please log in to access the scholarship application portal.')
        return redirect('student_login')

    from .models import ScholarshipApplication, BankDetails, SCHOLARSHIP_TYPE_CHOICES
    from staffs.models import Staff
    from django.core.mail import send_mail
    from django.conf import settings

    if request.method == 'POST':
        action = request.POST.get('action')

        # Handle Student updating sanction/receipt status
        if action == 'update_student_status':
            app_id = request.POST.get('app_id')
            student_status = request.POST.get('student_status')
            sch_app = get_object_or_404(ScholarshipApplication, id=app_id, student=student)

            if student_status == 'received':
                sch_app.status = 'Govt Sanctioned / Amount Received'
                sch_app.disbursed_at = timezone.now()
                sch_app.save()
                messages.success(request, f"Status for '{sch_app.get_scholarship_type_display()}' updated to 'Govt Sanctioned / Amount Received' 🎉")
            elif student_status == 'not_received':
                sch_app.status = 'Not Received / Pending Govt'
                sch_app.save()
                messages.info(request, f"Status for '{sch_app.get_scholarship_type_display()}' updated to 'Not Received / Pending Govt'.")
            
            return redirect('apply_scholarship')

        scholarship_type = request.POST.get('scholarship_type', '').strip()
        academic_year = request.POST.get('academic_year', '2026-2027').strip() or '2026-2027'
        private_name = request.POST.get('private_scholarship_name', '').strip()
        application_no = request.POST.get('application_no', '').strip()
        annual_income = request.POST.get('annual_income', '').strip()
        income_cert_no = request.POST.get('income_certificate_no', '').strip()
        bank_acc = request.POST.get('bank_account_no', '').strip()
        bank_ifsc = request.POST.get('bank_ifsc', '').strip()

        if not scholarship_type:
            messages.error(request, 'Please select a scholarship scheme.')
            return redirect('apply_scholarship')

        if scholarship_type == 'PRIVATE' and not private_name:
            messages.error(request, 'Please specify the name of the Private / Endowment scholarship.')
            return redirect('apply_scholarship')

        # Check duplicate active/pending request for same scholarship type in the SAME academic year
        existing = ScholarshipApplication.objects.filter(
            student=student,
            scholarship_type=scholarship_type,
            academic_year=academic_year,
            status__in=['Pending Office Verification', 'Verified & Recommended']
        ).first()

        if existing:
            messages.warning(
                request,
                f"You already have an active declaration for '{existing.get_scholarship_type_display()}' "
                f"for Academic Year {academic_year} (Status: {existing.get_status_display()}). Simultaneous duplicate entries for the same scheme in the same academic year are not allowed."
            )
            return redirect(f"{reverse('apply_scholarship')}?academic_year={academic_year}")

        # Parse income
        income_val = None
        if annual_income:
            try:
                income_val = int(annual_income.replace(',', '').strip())
            except ValueError:
                income_val = None

        # Supporting document
        supp_doc = request.FILES.get('supporting_document')

        # Create application record for the specified academic year
        sch_app = ScholarshipApplication.objects.create(
            student=student,
            scholarship_type=scholarship_type,
            private_scholarship_name=private_name if scholarship_type == 'PRIVATE' else '',
            application_no=application_no,
            academic_year=academic_year,
            annual_income=income_val,
            income_certificate_no=income_cert_no,
            bank_account_no=bank_acc,
            bank_ifsc=bank_ifsc,
            supporting_document=supp_doc,
            status='Pending Office Verification'
        )

        # Notify Scholarship Officers & Office Staff
        officers = Staff.objects.filter(
            Q(is_scholarship_officer=True) | Q(role__in=['Scholarship Officer', 'Office Staff'])
        ).values_list('email', flat=True)

        recipient_emails = [e for e in officers if e]
        if recipient_emails:
            try:
                send_mail(
                    subject=f"New Scholarship Declaration ({academic_year}): {student.student_name} ({student.roll_number})",
                    message=(
                        f"A new scholarship application record has been declared by {student.student_name} ({student.roll_number}) for Academic Year {academic_year}.\n\n"
                        f"Scholarship Scheme: {sch_app.get_scholarship_type_display()}\n"
                        f"Academic Year: {academic_year}\n"
                        f"Application Ref No: {application_no or 'N/A'}\n"
                        f"Annual Income: ₹{income_val or 'N/A'}\n\n"
                        f"Please log in to the SSMS Scholarship Verification Manager to verify and record."
                    ),
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=recipient_emails,
                    fail_silently=True
                )
            except Exception as e:
                print(f"Failed to send email notification to scholarship officers: {e}")

        messages.success(
            request,
            f"Your scholarship declaration for '{sch_app.get_scholarship_type_display()}' (AY {academic_year}) has been recorded successfully for Office Verification!"
        )
        return redirect(f"{reverse('apply_scholarship')}?academic_year={academic_year}")

    # GET handling
    filter_ay = request.GET.get('academic_year', '').strip()
    all_apps = ScholarshipApplication.objects.filter(student=student).order_by('-applied_at')
    
    if filter_ay and filter_ay != 'all':
        applications = all_apps.filter(academic_year=filter_ay)
    else:
        applications = all_apps

    # Distinct academic years for switcher
    recorded_ays = list(all_apps.values_list('academic_year', flat=True).distinct())
    available_academic_years = ['2026-2027', '2027-2028', '2025-2026', '2024-2025']
    for y in recorded_ays:
        if y and y not in available_academic_years:
            available_academic_years.append(y)

    # Try pre-filling bank details
    bank_info = BankDetails.objects.filter(student=student).first()

    context = {
        'student': student,
        'applications': applications,
        'all_applications_count': all_apps.count(),
        'bank_info': bank_info,
        'type_choices': SCHOLARSHIP_TYPE_CHOICES,
        'available_academic_years': available_academic_years,
        'selected_academic_year': filter_ay or '',
        'default_academic_year': '2026-2027',
    }
    return render(request, 'students/apply_scholarship.html', context)


@student_login_required
def student_clubs_view(request):
    """
    Student View: Displays joined clubs with attendance stats and all active clubs to explore & request to join.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership, ClubEvent, ClubAttendance, ClubJoinRequest

    memberships = ClubMembership.objects.filter(student=student).select_related('club')
    coordinated_clubs = student.coordinated_clubs.filter(is_active=True)

    clubs_stats = []
    for m in memberships:
        c = m.club
        total_events = c.events.count()
        attended_events = ClubAttendance.objects.filter(event__club=c, student=student, is_present=True).count()
        pct = round((attended_events / total_events * 100), 1) if total_events > 0 else 0.0

        recent_events = c.events.order_by('-event_date')[:5]
        event_history = []
        for ev in recent_events:
            att = ClubAttendance.objects.filter(event=ev, student=student).first()
            event_history.append({
                'event': ev,
                'is_present': att.is_present if att else None
            })

        clubs_stats.append({
            'club': c,
            'joined_date': m.joined_date,
            'total_events': total_events,
            'attended_events': attended_events,
            'pct': pct,
            'event_history': event_history,
        })

    # Explore Active Clubs & Request Statuses
    all_clubs = Club.objects.filter(is_active=True).prefetch_related('student_coordinators', 'staff_incharge', 'staff_incharge_2')
    joined_club_ids = set(memberships.values_list('club_id', flat=True))
    coordinated_club_ids = set(coordinated_clubs.values_list('id', flat=True))
    
    user_requests = ClubJoinRequest.objects.filter(student=student)
    pending_club_ids = set(user_requests.filter(status='PENDING').values_list('club_id', flat=True))
    rejected_club_ids = set(user_requests.filter(status='REJECTED').values_list('club_id', flat=True))

    explore_clubs = []
    for c in all_clubs:
        is_coord = c.id in coordinated_club_ids
        is_member = c.id in joined_club_ids
        is_pending = c.id in pending_club_ids
        is_rejected = c.id in rejected_club_ids

        explore_clubs.append({
            'club': c,
            'is_coordinator': is_coord,
            'is_member': is_member,
            'is_pending': is_pending,
            'is_rejected': is_rejected,
            'member_count': c.memberships.count(),
        })

    return render(request, 'student/student_clubs.html', {
        'student': student,
        'clubs_stats': clubs_stats,
        'coordinated_clubs': coordinated_clubs,
        'explore_clubs': explore_clubs,
    })


@student_login_required
def student_request_club_join(request, club_id):
    """
    Student Action: Click "I'm Interested" to send join request to Student Coordinators.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership, ClubJoinRequest

    club = get_object_or_404(Club, id=club_id, is_active=True)

    if request.method == 'POST':
        academic_year = request.POST.get('academic_year', '2025-2026')
        # Check if already a member
        if ClubMembership.objects.filter(club=club, student=student, academic_year=academic_year).exists():
            messages.info(request, f"You are already a member of {club.name} for {academic_year}.")
            return redirect('student_clubs_view')

        # Check or create join request
        req, created = ClubJoinRequest.objects.get_or_create(club=club, student=student, academic_year=academic_year)
        if not created and req.status == 'REJECTED':
            req.status = 'PENDING'
            req.save()
            messages.success(request, f"Your join request for '{club.name}' has been re-submitted to the Student Coordinators.")
        elif created or req.status == 'PENDING':
            messages.success(request, f"Your join request for '{club.name}' has been sent to the Student Coordinators!")
        else:
            messages.info(request, f"Your join request status for '{club.name}' is {req.get_status_display()}.")

    return redirect('student_clubs_view')


@student_login_required
def coordinator_club_console(request, club_id):
    """
    Student Coordinator Workspace: Manage club requests, member roster, and log attendance.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership, ClubEvent, ClubAttendance, ClubJoinRequest

    club = get_object_or_404(Club, id=club_id)
    if not club.student_coordinators.filter(pk=student.pk).exists():
        messages.error(request, "Access Denied: You are not a coordinator for this club.")
        return redirect('student_clubs_view')

    memberships = ClubMembership.objects.filter(club=club).select_related('student').order_by('student__current_semester', 'student__roll_number')
    pending_requests = ClubJoinRequest.objects.filter(club=club, status='PENDING').select_related('student').order_by('-created_at')
    events = ClubEvent.objects.filter(club=club).order_by('-event_date')

    return render(request, 'student/coordinator_console.html', {
        'student': student,
        'club': club,
        'memberships': memberships,
        'pending_requests': pending_requests,
        'events': events,
    })


@student_login_required
def coordinator_approve_request(request, club_id, request_id):
    """
    Student Coordinator Action: Approve a student's join request.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership, ClubJoinRequest

    club = get_object_or_404(Club, id=club_id)
    if not club.student_coordinators.filter(pk=student.pk).exists():
        messages.error(request, "Access Denied.")
        return redirect('student_clubs_view')

    if request.method == 'POST':
        join_req = get_object_or_404(ClubJoinRequest, id=request_id, club=club)
        join_req.status = 'APPROVED'
        join_req.save()

        ClubMembership.objects.get_or_create(club=club, student=join_req.student, academic_year=join_req.academic_year)
        messages.success(request, f"Approved {join_req.student.student_name} ({join_req.student.roll_number}) to join {club.name}.")

    return redirect('coordinator_club_console', club_id=club.id)


@student_login_required
def coordinator_reject_request(request, club_id, request_id):
    """
    Student Coordinator Action: Reject a student's join request.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubJoinRequest

    club = get_object_or_404(Club, id=club_id)
    if not club.student_coordinators.filter(pk=student.pk).exists():
        messages.error(request, "Access Denied.")
        return redirect('student_clubs_view')

    if request.method == 'POST':
        join_req = get_object_or_404(ClubJoinRequest, id=request_id, club=club)
        join_req.status = 'REJECTED'
        join_req.save()
        messages.info(request, f"Rejected join request from {join_req.student.student_name}.")

    return redirect('coordinator_club_console', club_id=club.id)


@student_login_required
def coordinator_remove_member(request, club_id, student_id):
    """
    Student Coordinator Action: Remove a student from the club roster.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership

    club = get_object_or_404(Club, id=club_id)
    if not club.student_coordinators.filter(pk=student.pk).exists():
        messages.error(request, "Access Denied.")
        return redirect('student_clubs_view')

    if request.method == 'POST':
        target_student = get_object_or_404(Student, pk=student_id)
        ClubMembership.objects.filter(club=club, student=target_student).delete()
        messages.success(request, f"Removed {target_student.student_name} from {club.name}.")

    return redirect('coordinator_club_console', club_id=club.id)


@student_login_required
def coordinator_log_attendance(request, club_id):
    """
    Student Coordinator Action: Log attendance for a new club event.
    """
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)

    from students.models import Club, ClubMembership, ClubEvent, ClubAttendance

    club = get_object_or_404(Club, id=club_id)
    if not club.student_coordinators.filter(pk=student.pk).exists():
        messages.error(request, "Access Denied.")
        return redirect('student_clubs_view')

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        event_date = request.POST.get('event_date')
        description = request.POST.get('description', '').strip()
        present_student_ids = request.POST.getlist('present_students')

        if not title or not event_date:
            messages.error(request, "Event title and date are required.")
            return redirect('coordinator_club_console', club_id=club.id)

        event = ClubEvent.objects.create(
            club=club,
            title=title,
            event_date=event_date,
            description=description,
            created_by_student=student
        )

        memberships = ClubMembership.objects.filter(club=club).select_related('student')
        present_set = set(map(str, present_student_ids))

        attendances_to_create = []
        for m in memberships:
            s_pk = str(m.student.pk)
            is_p = (s_pk in present_set)
            attendances_to_create.append(ClubAttendance(
                event=event,
                student=m.student,
                is_present=is_p
            ))

        ClubAttendance.objects.bulk_create(attendances_to_create)
        messages.success(request, f"Logged attendance for event '{event.title}' on {event.event_date}.")

    return redirect('coordinator_club_console', club_id=club.id)


@student_login_required
def student_club_enrollment(request):
    roll_number = request.session.get('student_roll_number')
    student = get_object_or_404(Student, roll_number=roll_number)
    from students.models import Club, ClubTimetable, ClubMembership, ClubJoinRequest
    timetables = ClubTimetable.objects.select_related('club').filter(club__is_active=True)
    joined_club_ids = set(ClubMembership.objects.filter(student=student).values_list('club_id', flat=True))
    pending_club_ids = set(ClubJoinRequest.objects.filter(student=student, status='PENDING').values_list('club_id', flat=True))
    occupied_slots = set()
    for tt in timetables:
        if tt.club.id in joined_club_ids or tt.club.id in pending_club_ids:
            slot = (tt.day_of_week, tt.start_time, tt.end_time)
            occupied_slots.add(slot)
    day_order = {'Monday': 1, 'Tuesday': 2, 'Wednesday': 3, 'Thursday': 4, 'Friday': 5, 'Saturday': 6, 'Sunday': 7}
    sorted_timetables = sorted(timetables, key=lambda t: (day_order.get(t.day_of_week, 8), t.start_time))
    grouped_slots = {}
    for tt in sorted_timetables:
        slot = (tt.day_of_week, tt.start_time, tt.end_time)
        if slot not in grouped_slots:
            grouped_slots[slot] = []
        is_member = tt.club.id in joined_club_ids
        is_pending = tt.club.id in pending_club_ids
        is_conflict = not (is_member or is_pending) and slot in occupied_slots
        grouped_slots[slot].append({
            'club': tt.club,
            'timetable': tt,
            'is_member': is_member,
            'is_pending': is_pending,
            'is_conflict': is_conflict,
        })
    return render(request, 'student/club_enrollment.html', {
        'student': student,
        'grouped_slots': grouped_slots,
    })
