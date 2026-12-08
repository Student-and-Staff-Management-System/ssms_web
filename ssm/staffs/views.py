from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils import timezone
import random
import string

from .models import Staff, Subject, ExamSchedule, Timetable, StaffPublication, StaffAwardHonour, StaffSeminar, StaffStudentGuided, AuditLog, Lab, AdminSettings, ClassMapping
from students.models import Student, ResearchScholarProfile, ScholarAttendance
from django.db.models import Q, Case, When, Count
from django.db import transaction

def stafflogin(request):
    """Handles staff login."""
    if 'staff_id' in request.session:
        return redirect('staffs:staff_dashboard')

    if request.method == 'POST':
        staff_id = request.POST.get('staff_id')
        password = request.POST.get('password')
        if staff_id:
            staff_id = staff_id.strip().upper()
        try:
            staff = Staff.objects.get(staff_id=staff_id)
            if staff.check_password(password):
                # Clear any existing student session to prevent dual login
                if 'student_roll_number' in request.session:
                    del request.session['student_roll_number']
                
                request.session['staff_id'] = staff.staff_id
                from .utils import log_audit
                log_audit(request, 'login', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, message='Staff logged in')
                # First login / incomplete profile should go to registration page
                # with preloaded identity details for completion.
                if not staff.is_profile_complete:
                    request.session['onboarding_staff_id'] = staff.staff_id
                    messages.info(request, 'Please complete your profile before accessing dashboard.')
                    return redirect('staffs:staff_register')
                return redirect('staffs:staff_dashboard')
            else:
                messages.error(request, 'Invalid Staff ID or Password.')
        except Staff.DoesNotExist:
            messages.error(request, 'Invalid Staff ID or Password.')
            
    return render(request, 'staff/stafflogin.html')


SCHEME_ROSTER_MAP = {
    'POSTMATRIC': {
        'code': 'POSTMATRIC',
        'display': 'Post-Matric Scholarship (SC / ST / SCC)',
        'q': Q(sch_postmetric=True),
    },
    'BCMBC': {
        'code': 'BCMBC',
        'display': 'BC / MBC Welfare Scholarship',
        'q': Q(sch_bcmbc=True),
    },
    'FG': {
        'code': 'FG',
        'display': 'First Graduate Scholarship',
        'q': Q(is_first_graduate=True),
    },
    'PUDHUMAI': {
        'code': 'PUDHUMAI',
        'display': 'Pudhumai Penn Scheme (Higher Ed for Girls)',
        'q': Q(sch_pudhumai=True),
    },
    'TAMIZH': {
        'code': 'TAMIZH',
        'display': 'Tamizh Puthalvan Scheme',
        'q': Q(sch_tamizh=True),
    },
    'GOVT_7_5': {
        'code': 'GOVT_7_5',
        'display': 'Govt 7.5% School Reservation Scheme',
        'q': Q(sch_govt=True) | Q(is_7_5_reservation=True),
    },
    'PM': {
        'code': 'PM',
        'display': 'Prime Minister (PM) Central Scholarship',
        'q': Q(sch_pm=True),
    },
    'PRIVATE': {
        'code': 'PRIVATE',
        'display': 'Private / Endowment Scholarship',
        'q': Q(sch_private=True) | (~Q(private_scholarship_name='') & Q(private_scholarship_name__isnull=False)),
    },
}

class ScholarshipRegCandidate:
    """Represents a student who selected a scholarship scheme during registration but has not yet submitted a portal application."""
    def __init__(self, student, scholarship_type, academic_year='2026-2027'):
        self.student = student
        self.scholarship_type = scholarship_type
        self.private_scholarship_name = getattr(student.scholarshipinfo, 'private_scholarship_name', '') if (hasattr(student, 'scholarshipinfo') and scholarship_type == 'PRIVATE') else ''
        self.application_no = ''
        self.academic_year = academic_year or getattr(student, 'batch', '2026-2027')
        
        pi = getattr(student, 'personalinfo', None)
        self.annual_income = getattr(pi, 'parent_annual_income', None) if pi else None
        
        self.status = 'Registered in Scheme (Not Applied)'
        self.is_applied = False
        self.is_in_reg = True
        self.is_checked_in_registration = True
        self.has_application = False
        self.id = None
        self.applied_at = None

    @property
    def scheme_filter_key(self):
        mapping = {
            'POSTMATRIC': 'sch_postmetric',
            'BCMBC': 'sch_bcmbc',
            'FG': 'is_first_graduate',
            'PUDHUMAI': 'sch_pudhumai',
            'TAMIZH': 'sch_tamizh',
            'GOVT_7_5': 'sch_govt',
            'PM': 'sch_pm',
            'PRIVATE': 'sch_private',
        }
        return mapping.get(self.scholarship_type, '')

    def get_scholarship_type_display(self):
        return SCHEME_ROSTER_MAP.get(self.scholarship_type, {}).get('display', self.scholarship_type)

    def __eq__(self, other):
        if hasattr(other, 'id') and other.id is not None:
            return False
        return (
            isinstance(other, ScholarshipRegCandidate) and
            getattr(self.student, 'pk', None) == getattr(other.student, 'pk', None) and
            self.scholarship_type == other.scholarship_type
        )


class ScholarshipStudentRecord:
    """Represents a student record in the scholarship roster, grouping all their scholarships (applied and registered)."""
    def __init__(self, student):
        self.student = student
        self.scholarships = []

    def add_scholarship(self, item):
        self.scholarships.append(item)

    @property
    def scholarship_count(self):
        return len(self.scholarships)

    @property
    def has_any_applied(self):
        return any(getattr(s, 'is_applied', False) for s in self.scholarships)

    @property
    def has_application(self):
        return self.has_any_applied

    @property
    def is_applied(self):
        return self.has_any_applied

    @property
    def is_in_reg(self):
        return any(getattr(s, 'is_in_reg', False) for s in self.scholarships)

    @property
    def applied_scholarships(self):
        return [s for s in self.scholarships if getattr(s, 'is_applied', False)]

    @property
    def candidate_scholarships(self):
        return [s for s in self.scholarships if not getattr(s, 'is_applied', False)]

    @property
    def academic_year(self):
        for s in self.scholarships:
            ay = getattr(s, 'academic_year', None)
            if ay:
                return ay
        return getattr(self.student, 'batch', '2026-2027')

    @property
    def academic_years(self):
        ays = []
        for s in self.scholarships:
            ay = getattr(s, 'academic_year', None)
            if ay and ay not in ays:
                ays.append(ay)
        return ays or ['2026-2027']

    @property
    def annual_income(self):
        for s in self.scholarships:
            inc = getattr(s, 'annual_income', None)
            if inc is not None:
                return inc
        pi = getattr(self.student, 'personalinfo', None)
        return getattr(pi, 'parent_annual_income', None) if pi else None

    # Delegation properties for single-scholarship compatibility
    @property
    def id(self):
        for s in self.scholarships:
            if getattr(s, 'id', None):
                return s.id
        return None

    @property
    def scholarship_type(self):
        return self.scholarships[0].scholarship_type if self.scholarships else ''

    def get_scholarship_type_display(self):
        if not self.scholarships:
            return ''
        return self.scholarships[0].get_scholarship_type_display()

    @property
    def status(self):
        return self.scholarships[0].status if self.scholarships else ''

    @property
    def application_no(self):
        for s in self.scholarships:
            app_no = getattr(s, 'application_no', '')
            if app_no:
                return app_no
        return ''

    @property
    def scheme_filter_key(self):
        return self.scholarships[0].scheme_filter_key if self.scholarships else ''

    @property
    def private_scholarship_name(self):
        for s in self.scholarships:
            psn = getattr(s, 'private_scholarship_name', '')
            if psn:
                return psn
        return ''

    def __iter__(self):
        return iter(self.scholarships)

    def __len__(self):
        return len(self.scholarships)

    def __getitem__(self, idx):
        return self.scholarships[idx]

    def __eq__(self, other):
        if other is None:
            return False
        if hasattr(other, 'student_id') or hasattr(other, 'scholarship_type'):
            for s in self.scholarships:
                s_id = getattr(s, 'id', None)
                other_id = getattr(other, 'id', None)
                if s_id is not None and other_id is not None:
                    if s_id == other_id:
                        return True
                elif s_id is None and other_id is None:
                    if (
                        getattr(self.student, 'pk', None) == getattr(other.student, 'pk', None) and
                        getattr(s, 'scholarship_type', None) == getattr(other, 'scholarship_type', None)
                    ):
                        return True
            return False
        if isinstance(other, ScholarshipStudentRecord):
            return getattr(self.student, 'pk', None) == getattr(other.student, 'pk', None)
        return False



def staff_dashboard(request):
    """Displays the staff dashboard. Requires login."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        request.session.flush()
        return redirect('staffs:stafflogin')

    student_count = Student.objects.count()
    all_assigned_roles = staff.get_roles_list()
    req_active_role = request.GET.get('active_role')
    if req_active_role and req_active_role in all_assigned_roles:
        active_role = req_active_role
        request.session['active_role'] = active_role
    else:
        active_role = request.session.get('active_role')
        if not active_role or active_role not in all_assigned_roles:
            active_role = staff.role

    if active_role == 'Class Incharge':
        template_name = 'staff/staffdash_class.html'
        if staff.assigned_semester:
            student_qs = Student.objects.filter(current_semester=staff.assigned_semester)
            if staff.assigned_batch in ['A', 'B']:
                student_qs = student_qs.filter(lab_batch=staff.assigned_batch)
            student_count = student_qs.count()
        else:
            student_count = 0 
    elif active_role == 'Course Incharge':
        template_name = 'staff/staffdash_course.html'
    elif active_role in ['Scholarship Officer', 'Scholarship Management']:
        template_name = 'staff/staffdash_scholarship.html'
    elif active_role == 'Timetable Incharge':
        template_name = 'staff/staffdash_timetable.html'
    elif active_role == 'Student Coordinator':
        template_name = 'staff/staffdash_student_coordinator.html'
    elif active_role == 'Placement Officer':
        template_name = 'staff/staffdash_placement.html'
    elif active_role == 'Attendance Incharge':
        template_name = 'staff/staffdash_attendance_incharge.html'
    elif active_role == 'Bonafide Issuing':
        template_name = 'staff/staffdash_bonafide.html'
    elif active_role in ['Marksheet Requests', 'Marksheet & Document Requests']:
        template_name = 'staff/staffdash_marksheet.html'
    elif active_role == 'Office Staff':
        template_name = 'staff/staffdash_office.html'
    elif active_role == 'Technical Officer':
        template_name = 'staff/staffdash_technical.html'
    elif active_role == 'Other Dept Staff':
        template_name = 'staff/staffdash_other_dept.html'
    elif active_role == 'HOD' or (staff.role == 'HOD' and active_role == 'Admin'):
        template_name = 'staff/staffdash_hod.html'
    elif active_role == 'Admin':
        # Admin access granted to non-HOD staff: display their primary role's dashboard
        if staff.role == 'Class Incharge':
            template_name = 'staff/staffdash_class.html'
            if staff.assigned_semester:
                student_qs = Student.objects.filter(current_semester=staff.assigned_semester)
                if staff.assigned_batch in ['A', 'B']:
                    student_qs = student_qs.filter(lab_batch=staff.assigned_batch)
                student_count = student_qs.count()
            else:
                student_count = 0
        elif staff.role == 'Office Staff':
            template_name = 'staff/staffdash_office.html'
        elif staff.role == 'Technical Officer':
            template_name = 'staff/staffdash_technical.html'
        elif staff.role == 'Scholarship Officer':
            template_name = 'staff/staffdash_scholarship.html'
        else:
            template_name = 'staff/staffdash_course.html'
    else:
        template_name = 'staff/staffdash_course.html'
        
    print(f"DEBUG: staff_dashboard - Active Role: '{active_role}' -> Template: '{template_name}'")
        
    assigned_subjects = []
    _completion_data = get_staff_profile_completion_data(staff)
    if not staff.is_profile_complete:
        template_name = 'staff/staff_profile_status.html'

    else:
        assigned_subjects = staff.get_teaching_subjects()
        for subj in assigned_subjects:
            if subj.staff == staff:
                if not subj.staff_batch_b or subj.staff_batch_b == staff:
                    subj.dashboard_batch = 'Both'
                else:
                    subj.dashboard_batch = 'A'
            elif subj.staff_batch_b == staff:
                subj.dashboard_batch = 'B'
            else:
                subj.dashboard_batch = 'None'
        
    # Calculate pending leaves for notification badge
    from students.models import LeaveRequest, BonafideRequest, ScholarshipInfo, Club
    from staffs.models import StaffLeaveRequest, News
    pending_leaves_count = 0
    pending_staff_leaves_count = 0
    pending_bonafide_count = 0
    pending_portfolio_count = 0
    
    # Fetch News
    # Fetch News
    today = timezone.now().date()
    # Office staff usually don't need general student news unless specified, but keeping simple for now
    news_list = News.objects.filter(
        Q(is_active=True) & 
        Q(target__in=['All', 'Staff', 'Student']) &
        (Q(start_date__isnull=True) | Q(start_date__lte=today)) & 
        (Q(end_date__isnull=True) | Q(end_date__gte=today))
    ).order_by('-date', '-id')
    
    if staff.is_staff_admin:
        pending_leaves_count = LeaveRequest.objects.filter(status='Pending HOD').count()
        pending_staff_leaves_count = StaffLeaveRequest.objects.filter(status='Pending').count()
        # HOD sees requests waiting for sign
        pending_bonafide_count = BonafideRequest.objects.filter(status__in=['Pending HOD Approval', 'Waiting for HOD Sign']).count()
        from .models import StaffPastDesignation
        pending_portfolio_count = StaffPastDesignation.objects.filter(approval_status='Pending').count()
    elif staff.role == 'Office Staff' or active_role in ['Office Staff', 'Bonafide Issuing', 'Marksheet Requests', 'Marksheet & Document Requests']:
         from students.models import DocumentRequest
         # Office Staff sees all active requests not yet collected/rejected
         pending_bonafide_count = BonafideRequest.objects.filter(
             status__in=[
                 'Pending Office Approval', 
                 'Approved by HOD', 
                 'Waiting for HOD Sign', 
                 'Signed', 
                 'Ready for Collection'
             ]
         ).count()
         # Fetch recent active requests for the dashboard widget
         recent_bonafide_requests = BonafideRequest.objects.select_related('student').exclude(status__in=['Rejected', 'Collected']).order_by('-updated_at')[:5]
         
         pending_doc_count = DocumentRequest.objects.filter(status='Pending').count()
         unreturned_doc_count = DocumentRequest.objects.filter(status='Collected (Not Returned)').count()
         recent_doc_requests = DocumentRequest.objects.select_related('student').order_by('-updated_at')[:5]

         # Ensure other counts are 0
         pending_leaves_count = 0
         pending_staff_leaves_count = 0
    elif staff.has_role('Class Incharge') and staff.assigned_semester:
        leave_qs = LeaveRequest.objects.filter(
            status='Pending Class Incharge',
            student__current_semester=staff.assigned_semester
        )
        if staff.assigned_batch in ['A', 'B']:
            leave_qs = leave_qs.filter(student__lab_batch=staff.assigned_batch)
        pending_leaves_count = leave_qs.count()

    # Scholarship Officer Specific Logic
    scholarship_students = []
    selected_scholarship = request.GET.get('scholarship_type')
    
    from students.models import ScholarshipApplication, ScholarshipInfo
    sch_apps_qs = ScholarshipApplication.objects.select_related('student', 'student__scholarshipinfo', 'student__personalinfo').order_by('-applied_at')
    
    req_sch_ay = request.GET.get('academic_year', '').strip()
    available_academic_years = ['2026-2027', '2027-2028', '2025-2026', '2024-2025']
    distinct_ays = list(ScholarshipApplication.objects.values_list('academic_year', flat=True).distinct())
    for ay in distinct_ays:
        if ay and ay not in available_academic_years:
            available_academic_years.append(ay)

    if req_sch_ay and req_sch_ay != 'all':
        sch_apps_qs = sch_apps_qs.filter(academic_year=req_sch_ay)

    sch_pending_count = sch_apps_qs.filter(status='Pending Office Verification').count()
    sch_verified_count = sch_apps_qs.filter(status='Verified & Recommended').count()
    sch_sanctioned_count = sch_apps_qs.filter(status='Govt Sanctioned / Amount Received').count()
    sch_rejected_count = sch_apps_qs.filter(status='Rejected / Ineligible').count()
    sch_total_apps_count = sch_apps_qs.count()
    
    scheme_agg = sch_apps_qs.aggregate(
        POSTMATRIC=Count('id', filter=Q(scholarship_type='POSTMATRIC')),
        BCMBC=Count('id', filter=Q(scholarship_type='BCMBC')),
        FG=Count('id', filter=Q(scholarship_type='FG')),
        PUDHUMAI=Count('id', filter=Q(scholarship_type='PUDHUMAI')),
        TAMIZH=Count('id', filter=Q(scholarship_type='TAMIZH')),
        GOVT_7_5=Count('id', filter=Q(scholarship_type='GOVT_7_5')),
        PM=Count('id', filter=Q(scholarship_type='PM')),
        PRIVATE=Count('id', filter=Q(scholarship_type='PRIVATE')),
    )
    sch_scheme_counts = {
        'POSTMATRIC': scheme_agg.get('POSTMATRIC') or 0,
        'BCMBC': scheme_agg.get('BCMBC') or 0,
        'FG': scheme_agg.get('FG') or 0,
        'PUDHUMAI': scheme_agg.get('PUDHUMAI') or 0,
        'TAMIZH': scheme_agg.get('TAMIZH') or 0,
        'GOVT_7_5': scheme_agg.get('GOVT_7_5') or 0,
        'PM': scheme_agg.get('PM') or 0,
        'PRIVATE': scheme_agg.get('PRIVATE') or 0,
    }

    # Count of candidates who checked each scholarship scheme during registration
    reg_agg = ScholarshipInfo.objects.aggregate(
        POSTMATRIC=Count('student_id', filter=Q(sch_postmetric=True)),
        BCMBC=Count('student_id', filter=Q(sch_bcmbc=True)),
        FG=Count('student_id', filter=Q(is_first_graduate=True)),
        PUDHUMAI=Count('student_id', filter=Q(sch_pudhumai=True)),
        TAMIZH=Count('student_id', filter=Q(sch_tamizh=True)),
        GOVT_7_5=Count('student_id', filter=Q(sch_govt=True) | Q(is_7_5_reservation=True)),
        PM=Count('student_id', filter=Q(sch_pm=True)),
        PRIVATE=Count('student_id', filter=Q(sch_private=True) | (~Q(private_scholarship_name='') & Q(private_scholarship_name__isnull=False))),
    )
    sch_reg_counts = {
        'POSTMATRIC': reg_agg.get('POSTMATRIC') or 0,
        'BCMBC': reg_agg.get('BCMBC') or 0,
        'FG': reg_agg.get('FG') or 0,
        'PUDHUMAI': reg_agg.get('PUDHUMAI') or 0,
        'TAMIZH': reg_agg.get('TAMIZH') or 0,
        'GOVT_7_5': reg_agg.get('GOVT_7_5') or 0,
        'PM': reg_agg.get('PM') or 0,
        'PRIVATE': reg_agg.get('PRIVATE') or 0,
    }

    # Count of candidates who checked scheme in registration AND submitted an application
    both_apps_filter = Q()
    if req_sch_ay and req_sch_ay != 'all':
        both_apps_filter = Q(student__scholarship_applications__academic_year=req_sch_ay)

    both_reg_applied_agg = ScholarshipInfo.objects.aggregate(
        POSTMATRIC=Count('student_id', distinct=True, filter=Q(sch_postmetric=True, student__scholarship_applications__scholarship_type='POSTMATRIC') & both_apps_filter),
        BCMBC=Count('student_id', distinct=True, filter=Q(sch_bcmbc=True, student__scholarship_applications__scholarship_type='BCMBC') & both_apps_filter),
        FG=Count('student_id', distinct=True, filter=Q(is_first_graduate=True, student__scholarship_applications__scholarship_type='FG') & both_apps_filter),
        PUDHUMAI=Count('student_id', distinct=True, filter=Q(sch_pudhumai=True, student__scholarship_applications__scholarship_type='PUDHUMAI') & both_apps_filter),
        TAMIZH=Count('student_id', distinct=True, filter=Q(sch_tamizh=True, student__scholarship_applications__scholarship_type='TAMIZH') & both_apps_filter),
        GOVT_7_5=Count('student_id', distinct=True, filter=(Q(sch_govt=True) | Q(is_7_5_reservation=True)) & Q(student__scholarship_applications__scholarship_type='GOVT_7_5') & both_apps_filter),
        PM=Count('student_id', distinct=True, filter=Q(sch_pm=True, student__scholarship_applications__scholarship_type='PM') & both_apps_filter),
        PRIVATE=Count('student_id', distinct=True, filter=(Q(sch_private=True) | (~Q(private_scholarship_name='') & Q(private_scholarship_name__isnull=False))) & Q(student__scholarship_applications__scholarship_type='PRIVATE') & both_apps_filter),
    )
    sch_not_applied_counts = {
        code: max(0, sch_reg_counts.get(code, 0) - (both_reg_applied_agg.get(code) or 0))
        for code in ['POSTMATRIC', 'BCMBC', 'FG', 'PUDHUMAI', 'TAMIZH', 'GOVT_7_5', 'PM', 'PRIVATE']
    }
    
    req_sch_type = request.GET.get('scholarship_type', '').strip()
    req_sch_status = request.GET.get('status', '').strip()
    req_sch_sem = request.GET.get('semester', '').strip()
    req_sch_q = request.GET.get('q', '').strip()
    req_sch_tag = request.GET.get('source_tag', '').strip()
    if req_sch_tag == 'not_applied':
        req_sch_tag = 'in_reg_only'

    # 1. Filter applications
    filtered_apps_qs = sch_apps_qs
    if req_sch_type:
        filtered_apps_qs = filtered_apps_qs.filter(scholarship_type=req_sch_type)
    if req_sch_status and req_sch_status != 'Registered in Scheme (Not Applied)':
        filtered_apps_qs = filtered_apps_qs.filter(status=req_sch_status)
    elif req_sch_status == 'Registered in Scheme (Not Applied)':
        filtered_apps_qs = filtered_apps_qs.none()
    if req_sch_sem:
        filtered_apps_qs = filtered_apps_qs.filter(student__current_semester=req_sch_sem)
    if req_sch_q:
        filtered_apps_qs = filtered_apps_qs.filter(
            Q(student__student_name__icontains=req_sch_q) |
            Q(student__roll_number__icontains=req_sch_q) |
            Q(application_no__icontains=req_sch_q)
        )

    app_items = list(filtered_apps_qs)
    for app_obj in app_items:
        app_obj.is_applied = True
        app_obj.is_in_reg = app_obj.is_checked_in_registration
        app_obj.has_application = True

    # 2. In-Reg Candidates (checked in registration but have not submitted a portal application)
    in_reg_candidates = []
    if req_sch_tag != 'applied' and (not req_sch_status or req_sch_status == 'Registered in Scheme (Not Applied)'):
        existing_app_pairs = set(sch_apps_qs.values_list('student_id', 'scholarship_type'))

        info_qs = ScholarshipInfo.objects.select_related('student', 'student__personalinfo')
        if req_sch_sem:
            info_qs = info_qs.filter(student__current_semester=req_sch_sem)
        if req_sch_q:
            info_qs = info_qs.filter(
                Q(student__student_name__icontains=req_sch_q) |
                Q(student__roll_number__icontains=req_sch_q)
            )

        schemes_to_check = [req_sch_type] if (req_sch_type and req_sch_type in SCHEME_ROSTER_MAP) else list(SCHEME_ROSTER_MAP.keys())

        if req_sch_type and req_sch_type in SCHEME_ROSTER_MAP:
            info_qs = info_qs.filter(SCHEME_ROSTER_MAP[req_sch_type]['q'])
        else:
            combined_q = Q()
            for s_code in schemes_to_check:
                combined_q |= SCHEME_ROSTER_MAP[s_code]['q']
            info_qs = info_qs.filter(combined_q)

        for s_info in info_qs:
            for s_code in schemes_to_check:
                is_checked = False
                if s_code == 'POSTMATRIC': is_checked = bool(s_info.sch_postmetric)
                elif s_code == 'BCMBC': is_checked = bool(s_info.sch_bcmbc)
                elif s_code == 'FG': is_checked = bool(s_info.is_first_graduate)
                elif s_code == 'PUDHUMAI': is_checked = bool(s_info.sch_pudhumai)
                elif s_code == 'TAMIZH': is_checked = bool(s_info.sch_tamizh)
                elif s_code == 'GOVT_7_5': is_checked = bool(s_info.sch_govt or s_info.is_7_5_reservation)
                elif s_code == 'PM': is_checked = bool(s_info.sch_pm)
                elif s_code == 'PRIVATE': is_checked = bool(s_info.sch_private or s_info.private_scholarship_name)

                if is_checked and (s_info.student_id, s_code) not in existing_app_pairs:
                    cand = ScholarshipRegCandidate(s_info.student, s_code, academic_year=req_sch_ay)
                    in_reg_candidates.append(cand)

    combined_roster = app_items + in_reg_candidates

    # Compute breakdown counts for filter pills
    roster_total_count = len(combined_roster)
    roster_applied_count = sum(1 for x in combined_roster if getattr(x, 'is_applied', False))
    roster_in_reg_count = sum(1 for x in combined_roster if getattr(x, 'is_in_reg', False))
    roster_both_count = sum(1 for x in combined_roster if getattr(x, 'is_applied', False) and getattr(x, 'is_in_reg', False))
    roster_in_reg_only_count = sum(1 for x in combined_roster if getattr(x, 'is_in_reg', False) and not getattr(x, 'is_applied', False))

    # Apply tag filter
    if req_sch_tag == 'applied':
        filtered_roster = [x for x in combined_roster if getattr(x, 'is_applied', False)]
    elif req_sch_tag == 'in_reg':
        filtered_roster = [x for x in combined_roster if getattr(x, 'is_in_reg', False)]
    elif req_sch_tag == 'both':
        filtered_roster = [x for x in combined_roster if getattr(x, 'is_applied', False) and getattr(x, 'is_in_reg', False)]
    elif req_sch_tag == 'in_reg_only':
        filtered_roster = [x for x in combined_roster if getattr(x, 'is_in_reg', False) and not getattr(x, 'is_applied', False)]
    else:
        filtered_roster = combined_roster

    # Sort roster: Pending verification apps first, then other apps, then in-reg candidates; then by semester and roll number
    filtered_roster.sort(key=lambda x: (
        0 if getattr(x, 'status', '') == 'Pending Office Verification' else (
            1 if getattr(x, 'is_applied', False) else 2
        ),
        getattr(x.student, 'current_semester', 0) if getattr(x, 'student', None) else 0,
        getattr(x.student, 'roll_number', '') if getattr(x, 'student', None) else ''
    ))

    # Handle Export CSV
    if request.GET.get('export') == 'csv':
        import csv
        from django.http import HttpResponse
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        export_fname = f"scholarship_roster_{req_sch_type or 'all'}_{req_sch_tag or 'all'}.csv"
        response['Content-Disposition'] = f'attachment; filename="{export_fname}"'
        response.write('\ufeff')
        csv_w = csv.writer(response)
        csv_w.writerow([
            'Roll Number', 'Student Name', 'Program', 'Semester', 'Department',
            'Academic Year', 'Scholarship Scheme', 'Tags', 'App Ref No',
            'Annual Income', 'Stage Status'
        ])
        for item in filtered_roster:
            tag_badges = []
            if getattr(item, 'is_applied', False): tag_badges.append('Applied')
            if getattr(item, 'is_in_reg', False): tag_badges.append('In Reg')
            csv_w.writerow([
                f'="{item.student.roll_number}"' if item.student else 'N/A',
                item.student.student_name if item.student else 'N/A',
                item.student.program_level if item.student else 'N/A',
                item.student.current_semester if item.student else 'N/A',
                getattr(item.student, 'department', 'N/A'),
                getattr(item, 'academic_year', '2026-2027'),
                item.get_scholarship_type_display(),
                ' & '.join(tag_badges) if tag_badges else 'None',
                f'="{item.application_no}"' if getattr(item, 'application_no', '') else 'N/A',
                getattr(item, 'annual_income', None) or 'N/A',
                getattr(item, 'status', 'N/A')
            ])
        return response

    # Group by student so multiple scholarships appear in one list down within a single student record
    from collections import OrderedDict
    grouped_dict = OrderedDict()
    for item in filtered_roster:
        s_id = item.student.pk if item.student else None
        if s_id not in grouped_dict:
            rec = ScholarshipStudentRecord(item.student)
            grouped_dict[s_id] = rec
        grouped_dict[s_id].add_scholarship(item)

    grouped_roster = list(grouped_dict.values())
    grouped_roster.sort(key=lambda rec: (
        0 if any(getattr(s, 'status', '') == 'Pending Office Verification' for s in rec.scholarships) else (
            1 if rec.has_any_applied else 2
        ),
        getattr(rec.student, 'current_semester', 0) if rec.student else 0,
        getattr(rec.student, 'roll_number', '') if rec.student else ''
    ))

    # Pagination query string to preserve all active filter parameters across page links
    query_params = request.GET.copy()
    if 'page' in query_params:
        query_params.pop('page')
    sch_pagination_query = query_params.urlencode()

    from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
    page_num = request.GET.get('page', 1)
    paginator = Paginator(grouped_roster, 30)
    try:
        recent_sch_apps = paginator.page(page_num)
    except (PageNotAnInteger, EmptyPage):
        recent_sch_apps = paginator.page(1)


    if staff.role == 'Scholarship Officer' or staff.role == 'Office Staff' or staff.is_scholarship_officer or active_role == 'Scholarship Officer':
        scholarship_qs = ScholarshipInfo.objects.select_related('student')
        
        SCHOLARSHIP_MAPPING = {
            'First Graduate': 'is_first_graduate',
            'BC/MBC': 'sch_bcmbc',
            'Postmatric': 'sch_postmetric',
            'PM': 'sch_pm',
            'Govt': 'sch_govt',
            'Pudhumai Penn': 'sch_pudhumai',
            'Tamizh Puthalvan': 'sch_tamizh',
            'Private': 'sch_private'
        }

        if selected_scholarship and selected_scholarship in SCHOLARSHIP_MAPPING:
             field_name = SCHOLARSHIP_MAPPING[selected_scholarship]
             filter_kwargs = {field_name: True}
             scholarship_qs = scholarship_qs.filter(**filter_kwargs)
        
        # Determine strict list of scholarship students (those who have AT LEAST ONE scholarship)
        elif not selected_scholarship:
             scholarship_qs = scholarship_qs.filter(
                 Q(is_first_graduate=True) | 
                 Q(sch_bcmbc=True) | 
                 Q(sch_postmetric=True) | 
                 Q(sch_pm=True) | 
                 Q(sch_govt=True) |
                 Q(sch_pudhumai=True) |
                 Q(sch_tamizh=True) |
                 Q(sch_private=True)
             )

        scholarship_students = scholarship_qs


    # ── Research Scholar (RS) data ──────────────────────────────────────────
    from students.models import ResearchScholarProfile, ScholarAttendance, LeaveRequest, PhDProgress

    # Every staff member (including HOD) sees their own assigned scholars in their personal dashboard widget
    rs_scholars = Student.objects.filter(scholar_profile__supervisor=staff, program_level='PHD').select_related('scholar_profile', 'phd_progress', 'scholar_profile__supervisor')
    
    rs_ids = list(rs_scholars.values_list('pk', flat=True))
    rs_pending_leaves = LeaveRequest.objects.filter(student_id__in=rs_ids, status='Pending Guide').count() if rs_ids else 0
    rs_pending_attendance = ScholarAttendance.objects.filter(scholar_id__in=rs_ids, status='Pending').count() if rs_ids else 0

    # Ensure phd_progress records exist for all scholars
    for s in rs_scholars:
        if not hasattr(s, 'phd_progress') or s.phd_progress is None:
            PhDProgress.objects.get_or_create(scholar=s)

    rs_count = rs_scholars.count()
    assigned_labs = (Lab.objects.filter(Q(staff=staff) | Q(assistant_staff=staff))).distinct().select_related('staff', 'assistant_staff')
    
    # Guided Students stats
    guided_students_qs = staff.student_guided_list.all()
    guided_phd_completed = guided_students_qs.filter(degree_type='PhD', status='Completed').count()
    guided_phd_ongoing = guided_students_qs.filter(degree_type='PhD', status='Ongoing').count()
    guided_pg_completed = guided_students_qs.filter(degree_type='PG', status='Completed').count()
    guided_pg_ongoing = guided_students_qs.filter(degree_type='PG', status='Ongoing').count()
    guided_students_list = guided_students_qs.filter(status='Completed')
    
    total_completed = guided_phd_completed + guided_pg_completed
    total_ongoing = guided_phd_ongoing + guided_pg_ongoing
    total_all = total_completed + total_ongoing
    if total_all > 0:
        guided_success_rate = int((total_completed / total_all) * 100)
    else:
        guided_success_rate = 0
    guided_offset = round(150.8 - (guided_success_rate / 100) * 150.8, 1)
    
    # ── Today's Class Schedule ─────────────────────────────────────────────
    import datetime
    from students.models import StudentAttendance
    from .models import ClassSubstitutionRequest, StaffHourSwapRequest
    from .utils import get_effective_day_order

    today_date_obj = timezone.localtime(timezone.now()).date()
    today_date = today_date_obj.strftime('%Y-%m-%d')
    effective_day_name, is_today_holiday, is_working_saturday, calendar_override = get_effective_day_order(today_date_obj)
    today_weekday = effective_day_name
    today_schedule = []
    unmarked_done_count = 0
    holiday_title = calendar_override.title if (calendar_override and calendar_override.title) else "Declared Holiday"
    holiday_description = calendar_override.description if (calendar_override and calendar_override.description) else ""

    if not is_today_holiday:
        from .models import SemesterSetting
        from .utils import filter_active_timetable_qs
        disabled_sems = SemesterSetting.get_disabled_semesters()

        # Fetch approved alternate substitution requests where current staff is substitute for today
        approved_substitutions = [
            sub for sub in ClassSubstitutionRequest.objects.filter(
                substitute=staff,
                date=today_date_obj,
                status='Approved'
            ).select_related('subject', 'requester')
            if not sub.subject or sub.subject.semester not in disabled_sems
        ]

        # Fetch approved hour swap requests for today (temporary date-specific swaps only; permanent swaps update Timetable directly)
        approved_swaps_requested = list(StaffHourSwapRequest.objects.filter(
            requester=staff,
            requester_date=today_date_obj,
            swap_type='temporary',
            status='Approved'
        ).select_related('target_staff', 'requester_subject', 'target_subject'))

        approved_swaps_received = list(StaffHourSwapRequest.objects.filter(
            target_staff=staff,
            target_date=today_date_obj,
            swap_type='temporary',
            status='Approved'
        ).select_related('requester', 'requester_subject', 'target_subject'))

        approved_swaps_taking_today = [
            hs for hs in StaffHourSwapRequest.objects.filter(
                requester=staff,
                target_date=today_date_obj,
                swap_type='temporary',
                status='Approved'
            ).select_related('target_staff', 'target_subject')
            if not hs.target_subject or hs.target_subject.semester not in disabled_sems
        ]

        approved_swaps_giving_today = [
            hs for hs in StaffHourSwapRequest.objects.filter(
                target_staff=staff,
                requester_date=today_date_obj,
                swap_type='temporary',
                status='Approved'
            ).select_related('requester', 'requester_subject')
            if not hs.requester_subject or hs.requester_subject.semester not in disabled_sems
        ]

        # Periods where current staff handed off their class to an alternate or swapped out for today (approved)
        handed_off_periods = set(ClassSubstitutionRequest.objects.filter(
            requester=staff,
            date=today_date_obj,
            status='Approved'
        ).values_list('period', flat=True))

        for hs in approved_swaps_requested:
            handed_off_periods.add(hs.requester_period)
        for hs in approved_swaps_received:
            handed_off_periods.add(hs.target_period)

        today_tt_entries = []
        if today_weekday in ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']:
            # Auto-sync subject.lab for subjects matching Lab names/short_names
            for lab_obj in Lab.objects.all():
                Subject.objects.filter(
                    Q(lab__isnull=True),
                    Q(location_name__iexact=lab_obj.name) | Q(location_name__iexact=lab_obj.short_name)
                ).update(lab=lab_obj)

            asst_labs = Lab.objects.filter(Q(assistant_staff=staff) | Q(staff=staff))
            asst_lab_ids = list(asst_labs.values_list('id', flat=True))
            asst_lab_names = list(asst_labs.values_list('name', flat=True))
            asst_lab_short_names = list(asst_labs.values_list('short_name', flat=True))
            all_asst_names = [n for n in (asst_lab_names + asst_lab_short_names) if n]

            ic_entries = list(filter_active_timetable_qs(
                Timetable.objects.filter(
                    Q(staff=staff) | Q(subject__staff=staff) | Q(subject__staff_batch_b=staff),
                    day=today_weekday
                ),
                target_date=today_date_obj,
            ).select_related('subject', 'subject__lab', 'subject__lab__assistant_staff'))
            
            asst_entries = list(filter_active_timetable_qs(
                Timetable.objects.filter(
                    Q(subject__subject_type='Lab', subject__assistant_staff=staff) |
                    Q(subject__subject_type='Lab', subject__assistant_staff_batch_b=staff) |
                    Q(subject__subject_type='Lab', subject__lab__assistant_staff=staff) |
                    Q(subject__subject_type='Lab', subject__lab_id__in=asst_lab_ids) |
                    Q(subject__subject_type='Lab', subject__location_name__in=all_asst_names),
                    day=today_weekday
                ),
                target_date=today_date_obj,
            ).select_related('subject', 'subject__staff', 'subject__staff_batch_b', 'subject__assistant_staff', 'subject__assistant_staff_batch_b', 'subject__lab', 'subject__lab__assistant_staff'))
            
            ic_ids = {e.id for e in ic_entries}
            for e in asst_entries:
                if e.id not in ic_ids:
                    e.is_assistant_only = True
                    ic_entries.append(e)
                    
            today_tt_entries = ic_entries

        # Exclude periods current staff handed off to an alternate / swapped out
        effective_tt_entries = [e for e in today_tt_entries if e.period not in handed_off_periods]

        class SyntheticTTEntry:
            def __init__(self, subject, period, day, semester, attendance_option, requester_name, is_hour_swap=False, partner_name=""):
                self.subject = subject
                self.period = period
                self.day = day
                self.semester = semester
                self.batch = 'All'
                self.is_alternate = not is_hour_swap
                self.is_hour_swap = is_hour_swap
                self.attendance_option = attendance_option
                self.requester_name = requester_name
                self.partner_name = partner_name

        for sub in approved_substitutions:
            effective_tt_entries.append(SyntheticTTEntry(
                subject=sub.subject,
                period=sub.period,
                day=today_weekday,
                semester=sub.subject.semester,
                attendance_option=sub.attendance_option,
                requester_name=sub.requester.name
            ))

        # Add swapped periods gained from hour swaps for today
        for hs in approved_swaps_taking_today:
            effective_tt_entries.append(SyntheticTTEntry(
                subject=hs.target_subject,
                period=hs.target_period,
                day=today_weekday,
                semester=hs.target_subject.semester if hs.target_subject else 1,
                attendance_option='WITH_ATTENDANCE',
                requester_name=hs.target_staff.name,
                is_hour_swap=True,
                partner_name=hs.target_staff.name
            ))

        for hs in approved_swaps_giving_today:
            effective_tt_entries.append(SyntheticTTEntry(
                subject=hs.requester_subject,
                period=hs.requester_period,
                day=today_weekday,
                semester=hs.requester_subject.semester if hs.requester_subject else 1,
                attendance_option='WITH_ATTENDANCE',
                requester_name=hs.requester.name,
                is_hour_swap=True,
                partner_name=hs.requester.name
            ))

        effective_tt_entries.sort(key=lambda x: x.period if x.period else 0)

        if effective_tt_entries:
            # Pre-fetch attendance records for today to check status per subject & period
            subject_ids = [e.subject.id for e in effective_tt_entries if e.subject]
            attendance_records = StudentAttendance.objects.filter(
                date=today_date_obj,
                subject_id__in=subject_ids
            ).values('subject_id', 'time')
            
            attendance_set = set()
            for rec in attendance_records:
                attendance_set.add((rec['subject_id'], rec['time']))

            # Define period time slots matching official system timetable
            PERIOD_TIMES = {
                1: ('08:30', '09:30'),
                2: ('09:30', '10:30'),
                3: ('10:40', '11:40'),
                4: ('11:40', '12:40'),
                5: ('13:30', '14:30'),
                6: ('14:30', '15:30'),
                7: ('15:30', '16:30'),
            }
            now_time = timezone.localtime(timezone.now()).time()

            # Determine effective batch & group contiguous period sequences per (subject, batch)
            entry_data = []
            for entry in effective_tt_entries:
                if not entry.subject:
                    entry_data.append((entry, None, False))
                    continue
                
                subject = entry.subject
                s_type = getattr(subject, 'subject_type', '')
                code_upper = (subject.code or '').upper()
                name_upper = (subject.name or '').upper()
                is_lab = (s_type == 'Lab' or getattr(subject, 'lab', None) is not None or 'LAB' in name_upper or 'PRACTICAL' in name_upper or 'LAB' in code_upper or 'CP' in code_upper)

                eff_batch = getattr(entry, 'batch', 'All')
                if is_lab and not getattr(entry, 'is_alternate', False):
                    if subject.staff == staff and subject.staff_batch_b and subject.staff_batch_b != staff:
                        eff_batch = 'A'
                    elif subject.staff_batch_b == staff and subject.staff != staff:
                        eff_batch = 'B'
                    elif subject.staff == staff and (not subject.staff_batch_b or subject.staff_batch_b == staff):
                        eff_batch = None  # Teaches whole class / both batches together
                    elif subject.assigned_batch in ['A', 'B']:
                        eff_batch = subject.assigned_batch

                entry_data.append((entry, eff_batch, is_lab))

            grouped_entries = []
            for entry, eff_batch, is_lab in entry_data:
                if not entry.subject:
                    grouped_entries.append({'entries': [entry], 'batch': eff_batch, 'is_lab': is_lab})
                    continue

                # Look for an existing group with the same subject and same batch where period continues
                placed = False
                for group in grouped_entries:
                    grp_first = group['entries'][0]
                    grp_last = group['entries'][-1]
                    if grp_first.subject and grp_first.subject.id == entry.subject.id and group['batch'] == eff_batch:
                        if entry.period == grp_last.period + 1:
                            group['entries'].append(entry)
                            placed = True
                            break

                if not placed:
                    grouped_entries.append({'entries': [entry], 'batch': eff_batch, 'is_lab': is_lab})

            for item in grouped_entries:
                group = item['entries']
                first_entry = group[0]
                last_entry = group[-1]
                first_period = first_entry.period
                last_period = last_entry.period

                if len(group) == 1:
                    period_display = f"P{first_period}"
                else:
                    period_display = f"P{first_period}–P{last_period}"

                times_first = PERIOD_TIMES.get(first_period, ('--', '--'))
                times_last = PERIOD_TIMES.get(last_period, ('--', '--'))
                start_str = times_first[0]
                end_str = times_last[1]

                start_t = None
                try:
                    start_t = datetime.time(int(start_str[:2]), int(start_str[3:]))
                    end_t   = datetime.time(int(end_str[:2]), int(end_str[3:]))
                    if now_time < start_t:
                        status = 'upcoming'
                    elif start_t <= now_time <= end_t:
                        status = 'ongoing'
                    else:
                        status = 'done'
                except Exception:
                    status = 'upcoming'

                subject = first_entry.subject
                is_lab = item['is_lab']
                batch = item['batch'] or getattr(first_entry, 'batch', 'All')

                is_marked = False
                if subject:
                    if (subject.id, start_t) in attendance_set:
                        is_marked = True
                    elif (subject.id, None) in attendance_set:
                        is_marked = True
                    elif any(rec_s_id == subject.id for (rec_s_id, rec_time) in attendance_set if rec_time is None):
                        is_marked = True

                if status == 'done' and not is_marked:
                    unmarked_done_count += 1

                today_schedule.append({
                    'period': first_period,
                    'period_display': period_display,
                    'subject': subject,
                    'batch': batch,
                    'semester': getattr(first_entry, 'semester', getattr(subject, 'semester', None)),
                    'start': start_str,
                    'end': end_str,
                    'status': status,
                    'is_marked': is_marked,
                    'is_lab': is_lab,
                    'is_alternate': getattr(first_entry, 'is_alternate', False),
                    'is_assistant_only': getattr(first_entry, 'is_assistant_only', False),
                    'attendance_option': getattr(first_entry, 'attendance_option', None),
                    'requester_name': getattr(first_entry, 'requester_name', None),
                })

            # Merge duplicate lab cards for the same subject and period_display (e.g., Batch A and Batch B)
            merged_schedule = []
            for card in today_schedule:
                dup = None
                for existing in merged_schedule:
                    if (existing['subject'] and card['subject'] and 
                        existing['subject'].id == card['subject'].id and 
                        existing['period_display'] == card['period_display']):
                        dup = existing
                        break
                if dup:
                    if dup['batch'] and card['batch'] and dup['batch'] != card['batch']:
                        dup['batch'] = 'A & B'
                    elif card['batch']:
                        dup['batch'] = card['batch']
                    if card['is_marked']:
                        dup['is_marked'] = True
                else:
                    merged_schedule.append(card)

            today_schedule = merged_schedule

    has_unmarked_done = (unmarked_done_count > 0)

    # Dynamic Sarcastic / Emotional Mood Text Generator based on Class Count & Day
    import random
    class_count = len(today_schedule)
    if is_today_holiday:
        schedule_mood_text = f"🏖️ Holiday: {holiday_title}. No classes scheduled today!"
    elif today_weekday in ['Saturday', 'Sunday']:
        schedule_mood_text = random.choice([
            "Weekend vibes! Zero classes, zero stress 🌅",
            "It's the weekend! Time to recharge 🔋",
            "No alarm clocks needed today ☕"
        ])
    elif class_count == 0:
        schedule_mood_text = random.choice([
            "Zero classes today! Time to pretend you're working on research ☕",
            "No classes today! Your vocal cords send their regards 💃",
            "Empty schedule! Enjoy the quiet before the storm 🌴",
            "No teaching today! Catch up on coffee & grading ☕"
        ])
    elif class_count == 1:
        schedule_mood_text = random.choice([
            "Just 1 class! Barely a warm-up, grab another coffee ☕",
            "Only 1 hour today! Easy money 🚀",
            "1 class on duty. Light work, heavy relaxation 🎧",
            "Just 1 class! Smooth sailing today ⛵"
        ])
    elif class_count == 2:
        schedule_mood_text = random.choice([
            "2 classes today. Perfectly balanced, as all things should be ⚖️",
            "2 hours today. Light work, max energy ⚡",
            "2 classes on deck. A piece of cake 🍰"
        ])
    elif class_count == 3:
        schedule_mood_text = random.choice([
            "3 classes today. Solid shift! Stay hydrated 💧",
            "3 hours on duty. Moderate effort, maximum impact 🔥",
            "3 classes lined up. In the zone today 🎯"
        ])
    elif class_count == 4:
        schedule_mood_text = random.choice([
            "4 classes today! Throat lozenges required by 3 PM 🗣️",
            "4 hours of teaching... Stay strong, soldier! 🫡",
            "4 classes today. Coffee level: Emergency ☕⚡",
            "4 classes on deck! Deep breath, you got this 💪"
        ])
    else:  # 5+ classes
        if today_weekday == 'Monday':
            schedule_mood_text = random.choice([
                "Monday AND 5 classes?! Someone's testing your patience 😭",
                "5 classes on a Monday?! Heavy marathon day 🏃‍♂️💨",
                "5 hours straight on Monday... Coffee level: CRITICAL ☕🔥"
            ])
        elif today_weekday == 'Friday':
            schedule_mood_text = random.choice([
                "5 classes on a Friday?! Absolute cruelty! 😮‍💨",
                "5 classes today, but weekend is right after! Finish strong 🏁",
                "5 hours today... Friday boss battle unlocked 🎮"
            ])
        else:
            schedule_mood_text = random.choice([
                "5 classes?! Who scheduled this marathon?! 🏃‍♂️💨",
                "5 hours today... May the caffeine be with you 🦸",
                "5 classes today. Survival mode: ACTIVATED 🚨",
                "5 hours straight... Press F for your vocal cords 🫡",
                "5 classes today! Heavy duty shift in progress 🏋️"
            ])

    # Class Representatives (CRs) filtered for assigned course semesters
    cr_students = []
    assigned_sems = [s.semester for s in assigned_subjects if s.semester]
    cr_qs = Student.objects.filter(is_class_representative=True).select_related('personalinfo', 'studentdocuments')
    if assigned_sems:
        cr_qs = cr_qs.filter(current_semester__in=assigned_sems)
    cr_students = list(cr_qs.order_by('current_semester', 'roll_number'))

    # ────────────────────────────────────────────────────────────────────────
    dashboard_context = {
        'staff': staff, 
        'student_count': student_count,
        'subjects': assigned_subjects,
        'assigned_subjects': assigned_subjects, # For HOD dashboard compatibility
        'cr_students': cr_students,
        'pending_leaves_count': pending_leaves_count,
        'pending_staff_leaves_count': pending_staff_leaves_count,
        'pending_bonafide_count': pending_bonafide_count,
        'pending_doc_count': locals().get('pending_doc_count', 0),
        'unreturned_doc_count': locals().get('unreturned_doc_count', 0),
        'recent_doc_requests': locals().get('recent_doc_requests', []),
        'pending_portfolio_count': pending_portfolio_count,
        'recent_bonafide_requests': locals().get('recent_bonafide_requests', []),
        'news_list': news_list,
        'scholarship_students': scholarship_students,
        'selected_scholarship': selected_scholarship,
        'sch_pending_count': sch_pending_count,
        'sch_verified_count': sch_verified_count,
        'sch_sanctioned_count': sch_sanctioned_count,
        'sch_rejected_count': sch_rejected_count,
        'sch_total_apps_count': sch_total_apps_count,
        'sch_scheme_counts': sch_scheme_counts,
        'sch_reg_counts': sch_reg_counts,
        'sch_not_applied_counts': sch_not_applied_counts,
        'recent_sch_apps': recent_sch_apps,
        'selected_academic_year': req_sch_ay,
        'available_academic_years': available_academic_years,
        'req_sch_ay': req_sch_ay,
        'req_sch_type': req_sch_type,
        'req_sch_status': req_sch_status,
        'req_sch_sem': req_sch_sem,
        'req_sch_q': req_sch_q,
        'req_sch_tag': req_sch_tag,
        'sch_pagination_query': sch_pagination_query,
        'roster_total_count': roster_total_count,
        'roster_applied_count': roster_applied_count,
        'roster_in_reg_count': roster_in_reg_count,
        'roster_both_count': roster_both_count,
        'roster_in_reg_only_count': roster_in_reg_only_count,
        'roster_not_applied_count': roster_in_reg_only_count,
        'roster_student_count': len(grouped_roster),
        'profile_completion_percentage': _completion_data['percentage'],
        'profile_missing_fields': _completion_data['missing_fields'],
        # Research Scholar Context
        'rs_count': rs_count,
        'rs_pending_leaves': rs_pending_leaves,
        'rs_pending_attendance': rs_pending_attendance,
        'rs_scholars': rs_scholars,
        'assigned_labs': assigned_labs,
        'assigned_dept_tasks': staff.assigned_department_tasks.all().order_by('task_number'),
        # Guided Students
        'guided_phd_completed': guided_phd_completed,
        'guided_phd_ongoing': guided_phd_ongoing,
        'guided_pg_completed': guided_pg_completed,
        'guided_pg_ongoing': guided_pg_ongoing,
        'guided_students_list': guided_students_list,
        'guided_success_rate': guided_success_rate,
        'guided_offset': guided_offset,
        # Today's Schedule
        'today_schedule': today_schedule,
        'today_weekday': today_weekday,
        'today_date': today_date,
        'schedule_mood_text': schedule_mood_text,
        'unmarked_done_count': unmarked_done_count,
        'has_unmarked_done': has_unmarked_done,
        'is_today_holiday': is_today_holiday,
        'holiday_title': holiday_title,
        'holiday_description': holiday_description,
        'all_assigned_roles': all_assigned_roles,
        'active_role': active_role,
        'is_hod_or_admin': (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or active_role == 'HOD'),
        'my_ic_clubs': Club.objects.filter(Q(staff_incharge=staff) | Q(staff_incharge_2=staff)).distinct().prefetch_related('memberships', 'events'),
    }
    dashboard_context.update(_get_portfolio_summary_stats(staff))
    return render(request, template_name, dashboard_context)

def get_staff_profile_completion_data(staff):
    """
    Returns a dict with:
      - 'percentage': int (0-100)
      - 'missing_fields': list of human-readable field names that are empty
    """
    total_fields = 0
    filled_fields = 0
    missing_fields = []

    FIELD_LABELS = {
        'name': 'Full Name',
        'email': 'Email Address',
        'mobile_number': 'Mobile Number',
        'date_of_birth': 'Date of Birth',
        'date_of_joining': 'Date of Joining',
        'address': 'Address',
        'salutation': 'Salutation',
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

    if staff.role in ['Office Staff', 'Technical Officer', 'Other Dept Staff']:
        if not staff.is_profile_complete:
            staff.is_profile_complete = True
            staff.save(update_fields=['is_profile_complete'])
        return {
            'percentage': 100,
            'missing_fields': [],
        }

    # Check basic fields
    check_fields(staff, ['name', 'email', 'mobile_number', 'date_of_birth', 'date_of_joining', 'address', 'salutation'])

    basic_total = total_fields
    basic_filled = filled_fields
    basic_percentage = int((basic_filled / basic_total) * 100) if basic_total > 0 else 0

    # Auto-update status based ONLY on basic onboarding fields completion
    if basic_percentage == 100 and not staff.is_profile_complete:
        staff.is_profile_complete = True
        staff.save(update_fields=['is_profile_complete'])
    elif basic_percentage < 100 and staff.is_profile_complete:
        staff.is_profile_complete = False
        staff.save(update_fields=['is_profile_complete'])

    # Qualifications
    total_fields += 1
    if staff.qualifications.exists():
        filled_fields += 1
    else:
        missing_fields.append('Qualifications (At least 1)')

    # Past Designations (Optional based on typical needs, but part of profile completion)
    total_fields += 1
    if staff.past_designations.exists() or staff.designation: # Either past designation or current designation filled
        filled_fields += 1
    else:
        missing_fields.append('Designation History (At least 1)')

    percentage = int((filled_fields / total_fields) * 100) if total_fields > 0 else 0

    return {
        'percentage': min(percentage, 100),
        'missing_fields': missing_fields,
    }

def staff_logout(request):
    """Logs the staff member out."""
    staff_id = request.session.get('staff_id')
    staff_name = ''
    if staff_id:
        try:
            s = Staff.objects.get(staff_id=staff_id)
            staff_name = s.name
        except Staff.DoesNotExist:
            pass
        from .utils import log_audit
        log_audit(request, 'logout', actor_type='staff', actor_id=staff_id or '', actor_name=staff_name, message='Staff logged out')
    try:
        request.session.flush() # Securely clears the entire session
    except KeyError:
        pass
    messages.success(request, "You have been successfully logged out.")
    return redirect('staffs:stafflogin')

from .forms import StaffRegistrationForm

def staff_register(request):
    from django.shortcuts import get_object_or_404
    onboarding_staff_id = request.session.get('onboarding_staff_id')
    if not onboarding_staff_id:
        messages.error(request, "Access Denied: Please log in first.")
        return redirect('staffs:stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=onboarding_staff_id)
    
    if request.method == 'POST':
        salutation = request.POST.get('salutation')
        initial = request.POST.get('initial')
        email = request.POST.get('email')
        password = request.POST.get('password')
        photo = request.FILES.get('photo')
        
        dob_str = request.POST.get('date_of_birth')
        doj_str = request.POST.get('date_of_joining')
        mobile_number = request.POST.get('mobile_number')
        address = request.POST.get('address')
        specialization = request.POST.get('specialization')
        
        if staff.role == 'Office Staff' and not specialization:
            specialization = 'General Administration'
        elif staff.role == 'Technical Officer' and not specialization:
            specialization = 'Technical Support & Lab Management'

        # Validation
        if not email or not dob_str or not doj_str or not mobile_number or not address or (staff.role not in ['Office Staff', 'Technical Officer'] and not specialization):
            messages.error(request, "All required fields must be filled out.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        # Unique email exclusion
        if Staff.objects.filter(email=email).exclude(staff_id=staff.staff_id).exists():
            messages.error(request, "This email is already registered.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        if password and len(password) < 6:
            messages.error(request, "Password must be at least 6 characters long.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        import datetime
        try:
            dob = datetime.datetime.strptime(dob_str, '%Y-%m-%d').date()
            doj = datetime.datetime.strptime(doj_str, '%Y-%m-%d').date()
        except ValueError:
            messages.error(request, "Invalid date format.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        age = (datetime.date.today() - dob).days / 365.25
        if age < 18:
            messages.error(request, "Staff must be at least 18 years old.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        if doj < dob:
            messages.error(request, "Date of Joining cannot be before Date of Birth.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        import re
        if not re.match(r'^\d{10}$', mobile_number):
            messages.error(request, "Mobile number must be exactly 10 digits.")
            return render(request, 'staff/staffreg.html', {'staff': staff})
            
        # Update and complete profile
        staff.salutation = salutation
        staff.initial = initial
        staff.email = email
        if password:
            staff.set_password(password)
        if photo:
            staff.photo = photo
            
        staff.date_of_birth = dob
        staff.date_of_joining = doj
        staff.mobile_number = mobile_number
        staff.address = address
        staff.specialization = specialization
            
        staff.is_profile_complete = True
        staff.save()
        
        # Log audit
        from .utils import log_audit
        log_audit(
            request, 'update',
            actor_type='staff',
            actor_id=staff.staff_id,
            actor_name=staff.name,
            object_type='Staff',
            object_id=staff.staff_id,
            message='Staff onboarding profile completed'
        )
        
        # Log staff in by keeping staff_id in session and removing onboarding
        request.session['staff_id'] = staff.staff_id
        request.session.pop('onboarding_staff_id', None)
        
        messages.success(request, f"Welcome {staff.name}! Your profile is now complete.")
        return redirect('staffs:staff_dashboard')
        
    return render(request, 'staff/staffreg.html', {'staff': staff})


def generate_staff(request):
    """
    Admin-only helper: generate temporary credentials for a staff record
    using Staff ID + Name, then force profile completion on first login.
    """
    if not request.user.is_authenticated or not request.user.is_superuser:
        messages.error(request, "Access Denied: This page is available only in Admin Dashboard.")
        return redirect('/admin/')

    import csv
    from django.http import HttpResponse

    def next_temp_email(staff_id):
        base_email = f"{staff_id.lower()}@temp.staff.local"
        email_candidate = base_email
        suffix = 1
        while Staff.objects.filter(email=email_candidate).exclude(staff_id=staff_id).exists():
            suffix += 1
            email_candidate = f"{staff_id.lower()}{suffix}@temp.staff.local"
        return email_candidate

    OFFICE_DUTIES = {'Office Staff', 'Bonafide Issuing', 'Marksheet & Document Requests', 'Scholarship Management'}

    def upsert_staff_identity(staff_id, name, roles=None):
        if not roles:
            roles = ['Course Incharge']
        roles_list = list(roles) if isinstance(roles, list) else [roles]
        
        has_office_duty = any(r in OFFICE_DUTIES for r in roles_list)
        if has_office_duty:
            primary_role = 'Office Staff'
            sec_roles = [r for r in roles_list if r != 'Office Staff']
            secondary_roles_str = ", ".join(sec_roles)
        else:
            primary_role = roles_list[0]
            secondary_roles_str = ", ".join(roles_list[1:]) if len(roles_list) > 1 else ""

        roles_set = set(roles_list)
        email_candidate = next_temp_email(staff_id)
        is_office = ('Office Staff' in roles_set or has_office_duty)
        is_other_dept = ('Other Dept Staff' in roles_set or primary_role == 'Other Dept Staff')

        defaults = {
            'name': name,
            'email': email_candidate,
            'role': primary_role,
            'secondary_roles': secondary_roles_str,
            'is_scholarship_officer': ('Scholarship Officer' in roles_set or 'Scholarship Management' in roles_set),
            'is_timetable_incharge': 'Timetable Incharge' in roles_set,
            'is_admin': 'HOD' in roles_set,
            'salutation': 'Mr.' if is_office else 'Dr.',
            'designation': 'External Faculty' if is_other_dept else ('Office Assistant' if is_office else 'Assistant Professor'),
            'qualification': 'Post Graduate' if is_other_dept else ('Graduate' if is_office else 'Ph.D.'),
            'specialization': 'External Department' if is_other_dept else ('General Administration' if is_office else 'Information Technology'),
            'department': 'Other Department' if is_other_dept else 'Information Technology',
            'is_profile_complete': True if is_other_dept else False,
        }
        staff_obj, created = Staff.objects.get_or_create(staff_id=staff_id, defaults=defaults)
        if not created:
            staff_obj.role = primary_role
            staff_obj.secondary_roles = secondary_roles_str
            if 'Scholarship Officer' in roles_set or 'Scholarship Management' in roles_set:
                staff_obj.is_scholarship_officer = True
            if 'Timetable Incharge' in roles_set:
                staff_obj.is_timetable_incharge = True
            if 'HOD' in roles_set:
                staff_obj.is_admin = True
            if staff_obj.name != name:
                staff_obj.name = name
            staff_obj.save()
        return staff_obj, created

    if request.method == 'POST':
        action = request.POST.get('action', 'preview_bulk')
        staff_roles = request.POST.getlist('staff_roles')
        if not staff_roles:
            single_role = request.POST.get('staff_role', 'Course Incharge')
            staff_roles = [single_role]

        if action == 'preview_bulk':
            bulk_input = (request.POST.get('bulk_input') or '').strip()
            if not bulk_input:
                messages.error(request, "Please enter at least one 'StaffID, Name' row.")
                return render(request, 'staff/generate_staff.html', {'staff_role': staff_roles[0], 'staff_roles': staff_roles})

            preview_list = []
            lines = [line.strip() for line in bulk_input.splitlines() if line.strip()]
            for idx, line in enumerate(lines, start=1):
                if ',' not in line:
                    messages.error(request, f"Row {idx} invalid. Use format: STAFF_ID, Staff Name")
                    return render(request, 'staff/generate_staff.html', {'staff_role': staff_roles[0], 'staff_roles': staff_roles})
                raw_id, raw_name = line.split(',', 1)
                staff_id = raw_id.strip()
                name = raw_name.strip()
                if not staff_id or not name:
                    messages.error(request, f"Row {idx} invalid. Staff ID and Name are required.")
                    return render(request, 'staff/generate_staff.html', {'staff_role': staff_roles[0], 'staff_roles': staff_roles})
                exists = Staff.objects.filter(staff_id=staff_id).exists()
                preview_list.append({'staff_id': staff_id, 'name': name, 'exists': exists})

            return render(request, 'staff/generate_staff.html', {
                'show_preview': True,
                'preview_list': preview_list,
                'bulk_input': bulk_input,
                'staff_role': staff_roles[0],
                'staff_roles': staff_roles,
            })

        if action == 'generate_bulk':
            selected_entries = request.POST.getlist('selected_entries')
            if not selected_entries:
                messages.error(request, "No staff selected for generation.")
                return redirect('staffs:generate_staff')

            response = HttpResponse(content_type='text/csv')
            response['Content-Disposition'] = 'attachment; filename="generated_staff_credentials.csv"'
            writer = csv.writer(response)
            writer.writerow(['Staff ID', 'Name', 'Primary Role', 'All Roles', 'Temp Password'])

            with transaction.atomic():
                for entry in selected_entries:
                    try:
                        staff_id, name = entry.split('||', 1)
                    except ValueError:
                        continue

                    already_exists = Staff.objects.filter(staff_id=staff_id).exists()
                    staff_obj, _ = upsert_staff_identity(staff_id, name, roles=staff_roles)
                    if already_exists:
                        pass_label = "Existing Password"
                    else:
                        temp_pass = "Tmp" + ''.join(random.choices(string.digits, k=5))
                        staff_obj.set_password(temp_pass)
                        staff_obj.save(update_fields=['password'])
                        pass_label = temp_pass
                    writer.writerow([staff_id, name, staff_obj.role, ", ".join(staff_obj.get_roles_list()), pass_label])

            response.set_cookie('download_complete', 'true', max_age=20)
            return response

        if action == 'generate_single':
            staff_id = (request.POST.get('single_staff_id') or '').strip()
            name = (request.POST.get('single_name') or '').strip()
            if not staff_id or not name:
                messages.error(request, "Staff ID and Name are required.")
                return redirect('staffs:generate_staff')

            response = HttpResponse(content_type='text/csv')
            response['Content-Disposition'] = f'attachment; filename="generated_staff_{staff_id}.csv"'
            writer = csv.writer(response)
            writer.writerow(['Staff ID', 'Name', 'Primary Role', 'All Roles', 'Temp Password'])

            with transaction.atomic():
                staff_obj, _ = upsert_staff_identity(staff_id, name, roles=staff_roles)
                temp_pass = "Tmp" + ''.join(random.choices(string.digits, k=5))
                staff_obj.set_password(temp_pass)
                staff_obj.save(update_fields=['password'])
                writer.writerow([staff_id, name, staff_obj.role, ", ".join(staff_obj.get_roles_list()), temp_pass])

            response.set_cookie('download_complete', 'true', max_age=20)
            return response

    return render(request, 'staff/generate_staff.html')


def student_list(request):
    """Displays a list of students with search functionality for staff."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    query = request.GET.get('q')
    semester = request.GET.get('semester')
    batch = request.GET.get('batch')
    program_level = request.GET.get('program_level')
    start_roll = request.GET.get('start_roll')
    end_roll = request.GET.get('end_roll')
    filter_cr = request.GET.get('filter_cr') == 'true'
    
    students = Student.objects.all().select_related('studentdocuments')

    if filter_cr:
        students = students.filter(is_class_representative=True)

    # Restrict view for Class Incharge
    is_class_ic_restricted = False
    try:
        current_staff = Staff.objects.get(staff_id=request.session['staff_id'])
        active_role = request.session.get('active_role')
        if not current_staff.is_staff_admin and (current_staff.role == 'Class Incharge' or active_role == 'Class Incharge') and current_staff.assigned_semester:
            is_class_ic_restricted = True
            students = students.filter(current_semester=current_staff.assigned_semester)
            if current_staff.assigned_batch in ['A', 'B']:
                students = students.filter(lab_batch=current_staff.assigned_batch)
                batch = current_staff.assigned_batch
            semester = str(current_staff.assigned_semester) 
    except Staff.DoesNotExist:
        pass

    if query:
        students = students.filter(
            Q(student_name__icontains=query) | 
            Q(roll_number__icontains=query) |
            Q(student_email__icontains=query)
        )
    
    if semester and not is_class_ic_restricted:
        try:
            semester_num = int(semester)
            if semester_num >= 9:
                students = students.filter(current_semester__gte=9)
            else:
                students = students.filter(current_semester=semester_num)
        except ValueError:
            pass  # ignore invalid semester input

    if batch:
        if batch in ['A', 'B']:
            students = students.filter(lab_batch=batch)
        elif batch == 'Unassigned':
            students = students.filter(Q(lab_batch__isnull=True) | Q(lab_batch=''))

    if program_level:
        students = students.filter(program_level=program_level)

    if start_roll:
        students = students.filter(roll_number__gte=start_roll)
    if end_roll:
        students = students.filter(roll_number__lte=end_roll)

    sort_by = request.GET.get('sort_by', 'roll_asc')
    if sort_by == 'roll_desc':
        students = students.order_by('-roll_number')
    elif sort_by in ['name_asc', 'name']:
        students = students.order_by('student_name')
    elif sort_by == 'name_desc':
        students = students.order_by('-student_name')
    else:
        students = students.order_by('roll_number')

    # Compute profile completion for each student
    from students.views import get_profile_completion_data
    students_with_completion = []
    for s in students:
        comp = get_profile_completion_data(s)
        students_with_completion.append({
            'student': s,
            'completion_pct': comp['percentage'],
            'missing_fields': comp['missing_fields'],
        })

    if request.GET.get('export') in ['csv', 'excel', 'true']:
        import openpyxl
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
        from django.http import HttpResponse

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Student Directory"

        header_font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='1E293B', end_color='1E293B', fill_type='solid')

        # Color definitions for registration & completion status:
        # Not Registered -> Soft Red
        style_not_reg = {
            'fill': PatternFill(start_color='FEE2E2', end_color='FEE2E2', fill_type='solid'),
            'font': Font(name='Calibri', size=10, bold=True, color='991B1B'),
        }
        # Registered but < 100% complete -> Soft Yellow
        style_partial = {
            'fill': PatternFill(start_color='FEF9C3', end_color='FEF9C3', fill_type='solid'),
            'font': Font(name='Calibri', size=10, bold=True, color='854D0E'),
        }
        # Registered AND 100% complete -> Soft Green
        style_full = {
            'fill': PatternFill(start_color='DCFCE7', end_color='DCFCE7', fill_type='solid'),
            'font': Font(name='Calibri', size=10, bold=True, color='166534'),
        }
        # Placeholder not in DB -> Soft Gray
        style_not_found = {
            'fill': PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid'),
            'font': Font(name='Calibri', size=10, bold=False, color='64748B'),
        }

        thin_border = Border(
            left=Side(style='thin', color='CBD5E1'),
            right=Side(style='thin', color='CBD5E1'),
            top=Side(style='thin', color='CBD5E1'),
            bottom=Side(style='thin', color='CBD5E1')
        )

        headers = [
            'Roll Number', 
            'Register Number', 
            'Student Name', 
            'Student Email', 
            'Program Level', 
            'Current Semester', 
            'Lab Batch',
            'Joining Year', 
            'Ending Year', 
            'Registration & Completion Status',
            'Missing Profile Details'
        ]
        ws.append(headers)

        for col_num in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal='center', vertical='center')
            cell.border = thin_border

        existing_map = {}
        for item in students_with_completion:
            s = item['student']
            existing_map[s.roll_number] = item

        try:
            start_int = int(start_roll) if start_roll else None
            end_int = int(end_roll) if end_roll else None
            is_range = (start_int is not None and end_int is not None)
        except (ValueError, TypeError):
            is_range = False

        rows_data = []

        if is_range and start_int <= end_int:
            length = len(start_roll)
            sequence_rolls = [str(x).zfill(length) for x in range(start_int, end_int + 1)]
            for r_num in sequence_rolls:
                if r_num in existing_map:
                    item = existing_map[r_num]
                    s = item['student']
                    pct = item['completion_pct']

                    if not s.is_password_changed:
                        st_style = style_not_reg
                        st_str = "Not Registered (Password Generated)" if (s.password and s.password.strip() != "") else "No Password Generated"
                    elif pct < 100:
                        st_style = style_partial
                        st_str = f"Registered ({pct}% Complete)"
                    else:
                        st_style = style_full
                        st_str = "Registered (100% Complete)"

                    missing_str = ", ".join(item['missing_fields']) if item['missing_fields'] else "None"
                    rows_data.append({
                        'values': [
                            str(s.roll_number or ''),
                            str(s.register_number or ''),
                            s.student_name,
                            s.student_email or '',
                            s.program_level or '',
                            s.current_semester or '',
                            f"Batch {s.lab_batch}" if s.lab_batch else '',
                            s.joining_year or '',
                            s.ending_year or '',
                            st_str,
                            missing_str
                        ],
                        'style': st_style
                    })
                else:
                    rows_data.append({
                        'values': [
                            str(r_num),
                            '',
                            'Not Found (Not Generated)',
                            '',
                            '',
                            '',
                            '',
                            '',
                            '',
                            'No Password Generated',
                            'Not Found'
                        ],
                        'style': style_not_found
                    })
        else:
            for item in students_with_completion:
                s = item['student']
                pct = item['completion_pct']

                if not s.is_password_changed:
                    st_style = style_not_reg
                    st_str = "Not Registered (Password Generated)" if (s.password and s.password.strip() != "") else "No Password Generated"
                elif pct < 100:
                    st_style = style_partial
                    st_str = f"Registered ({pct}% Complete)"
                else:
                    st_style = style_full
                    st_str = "Registered (100% Complete)"

                missing_str = ", ".join(item['missing_fields']) if item['missing_fields'] else "None"
                rows_data.append({
                    'values': [
                        str(s.roll_number or ''),
                        str(s.register_number or ''),
                        s.student_name,
                        s.student_email or '',
                        s.program_level or '',
                        s.current_semester or '',
                        f"Batch {s.lab_batch}" if s.lab_batch else '',
                        s.joining_year or '',
                        s.ending_year or '',
                        st_str,
                        missing_str
                    ],
                    'style': st_style
                })

        for row_idx, r_data in enumerate(rows_data, start=2):
            ws.append(r_data['values'])
            st = r_data['style']

            for col_idx in range(1, 12):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.border = thin_border
                cell.number_format = '@'

                if col_idx in [1, 2, 5, 6, 7, 8, 9, 10]:
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                else:
                    cell.alignment = Alignment(horizontal='left', vertical='center')

                cell.fill = st['fill']
                if col_idx == 10:
                    cell.font = st['font']

        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 4, 14)

        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = 'attachment; filename="student_directory.xlsx"'
        wb.save(response)
        return response

    return render(request, 'studlist.html', {
        'students_with_completion': students_with_completion,
        'query': query,
        'selected_semester': semester,
        'selected_batch': batch,
        'selected_program_level': program_level,
        'start_roll': start_roll,
        'end_roll': end_roll,
        'sort_by': sort_by,
        'is_cr_filter': filter_cr,
        'is_class_ic_restricted': is_class_ic_restricted,
    })


def student_detail(request, roll_number):
    """Displays complete details of a single student."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    student = get_object_or_404(Student, roll_number=roll_number)
    
    # helper to get object or None
    def get_or_none(model, **kwargs):
        try:
            return model.objects.get(**kwargs)
        except model.DoesNotExist:
            return None

    # Importing models inside function to avoid circular imports if any, 
    # but preferably they should be at top. Let's assume they are available or import them.
    from students.models import (
        PersonalInfo, AcademicHistory, DiplomaDetails, UGDetails, PGDetails, 
        PhDDetails, ScholarshipInfo, StudentDocuments, BankDetails, OtherDetails,
        StudentGPA, SportsTeam, SportsTeamAllocation, StudentNPTELCertificate
    )

    from students.views import get_profile_completion_data
    _comp = get_profile_completion_data(student)
    SportsTeam.ensure_defaults()
    sports_allocation = SportsTeamAllocation.objects.filter(student=student).order_by('-academic_year').first()
    sports_team_obj = sports_allocation.get_team_obj() if sports_allocation else student.get_sports_team_obj()

    context = {
        'student': student,
        'personal_info': get_or_none(PersonalInfo, student=student),
        'academic_history': get_or_none(AcademicHistory, student=student),
        'gpa_records': StudentGPA.objects.filter(student=student).order_by('semester'), # Added history
        'diploma_details': get_or_none(DiplomaDetails, student=student),
        'ug_details': get_or_none(UGDetails, student=student),
        'pg_details': get_or_none(PGDetails, student=student),
        'phd_details': get_or_none(PhDDetails, student=student),
        'scholarship_info': get_or_none(ScholarshipInfo, student=student),
        'bank_details': get_or_none(BankDetails, student=student),
        'docs': get_or_none(StudentDocuments, student=student),
        'other_details': get_or_none(OtherDetails, student=student),
        'profile_completion_percentage': _comp['percentage'],
        'profile_missing_fields': _comp['missing_fields'],
        'sports_allocation': sports_allocation,
        'sports_team_obj': sports_team_obj,
        'nptel_certificates': StudentNPTELCertificate.objects.filter(student=student),
    }

    return render(request, 'staff/stud_detail.html', context)

def manage_semesters(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    selected_semester = request.GET.get('semester')
    students = []
    
    if request.method == 'POST':
        student_ids = request.POST.getlist('student_ids')
        action = request.POST.get('action')

        if student_ids and action:
            from django.db.models import F
            
            if action == 'promote':
                # Loop through students to archive data individually BEFORE promoting
                count = 0
                for roll in student_ids:
                    try:
                        student = Student.objects.get(roll_number=roll)
                        if student.current_semester <= 8:
                            # ARCHIVE DATA FIRST
                            archive_semester_data(student)
                            
                            # PROMOTE
                            student.current_semester += 1
                            student.save()
                            count += 1
                    except Student.DoesNotExist:
                        continue
                        
                messages.success(request, f"Successfully promoted {count} students and archived their semester data.")
            
            elif action == 'demote':
                # Only demote if current_semester > 1.
                Student.objects.filter(roll_number__in=student_ids, current_semester__gt=1).update(current_semester=F('current_semester') - 1)
                messages.success(request, f"Successfully demoted selected students.")
                
            return redirect(f"{request.path}?semester={selected_semester}") # Stay on same page
        else:
            messages.warning(request, "No students selected or invalid action.")

    display_semester_selector = True
    header_text = "Filter by Current Semester"

    # Restrict for Class Incharge
def manage_subjects(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    # Check if HOD
    try:
        current_staff = Staff.objects.get(staff_id=request.session['staff_id'])
        if not current_staff.is_staff_admin:
             messages.error(request, "Access Denied: Only HOD can manage courses.")
             return redirect('staffs:staff_dashboard')
    except Staff.DoesNotExist:
         return redirect('staffs:stafflogin')

    from .models import Subject, ClassMapping, Lab # Import locally to avoid circularity if any

    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'add_subject':
            name = request.POST.get('name')
            code = request.POST.get('code')
            semester = request.POST.get('semester')
            subject_type = request.POST.get('type', 'Theory')
            location_name = request.POST.get('location_name', '').strip()
            
            if name and code and semester:
                Subject.objects.create(
                    name=name, 
                    code=code, 
                    semester=semester, 
                    subject_type=subject_type,
                    location_name=location_name or None
                )
                messages.success(request, f"{subject_type} '{name}' added successfully.")
            else:
                 messages.error(request, "All fields are required to add a subject.")
                 
        elif action == 'assign_staff':
            subject_id = request.POST.get('subject_id')
            mode = request.POST.get('staff_alloc_mode', 'same')
            location_name = request.POST.get('location_name', '').strip()
            
            if mode == 'same':
                staff_id = request.POST.get('staff_id_single') or request.POST.get('staff_id')
                staff_batch_b_id = staff_id
                assistant_ids_a = request.POST.getlist('assistant_staff_ids_single')
                if not assistant_ids_a and request.POST.get('assistant_staff_id_single'):
                    assistant_ids_a = [request.POST.get('assistant_staff_id_single')]
                assistant_ids_b = assistant_ids_a
            else:
                staff_id = request.POST.get('staff_id_a') or request.POST.get('staff_id')
                staff_batch_b_id = request.POST.get('staff_batch_b_id')
                assistant_ids_a = request.POST.getlist('assistant_staff_ids_a')
                if not assistant_ids_a and request.POST.get('assistant_staff_id_a'):
                    assistant_ids_a = [request.POST.get('assistant_staff_id_a')]
                assistant_ids_b = request.POST.getlist('assistant_staff_ids_b')
                if not assistant_ids_b and request.POST.get('assistant_staff_batch_b_id'):
                    assistant_ids_b = [request.POST.get('assistant_staff_batch_b_id')]
            
            if subject_id:
                subject = get_object_or_404(Subject, id=subject_id)
                allowed = True
                staff_member = None
                staff_batch_b_member = None
                
                # Resolve Batch A / Both Staff
                if staff_id:
                    staff_member = get_object_or_404(Staff, staff_id=staff_id)
                    # Limit Check for Batch A Staff
                    existing_assignments = Subject.objects.filter(staff=staff_member, semester=subject.semester).exclude(code=subject.code)
                    existing_b_assignments = Subject.objects.filter(staff_batch_b=staff_member, semester=subject.semester).exclude(code=subject.code)
                    
                    if subject.subject_type == 'Theory':
                        existing_theory = (existing_assignments.filter(subject_type='Theory') | existing_b_assignments.filter(subject_type='Theory')).first()
                        if existing_theory:
                            messages.error(request, f"Cannot assign Batch A: {staff_member.name} already handles a Theory subject in Sem {subject.semester} ({existing_theory.code}). Limit: 1 Theory + 1 Lab.")
                            allowed = False
                    elif subject.subject_type == 'Lab':
                        existing_lab = (existing_assignments.filter(subject_type='Lab') | existing_b_assignments.filter(subject_type='Lab')).first()
                        if existing_lab:
                            messages.error(request, f"Cannot assign Batch A: {staff_member.name} already handles a Lab in Sem {subject.semester} ({existing_lab.code}). Limit: 1 Theory + 1 Lab.")
                            allowed = False
                
                # Resolve Batch B Staff (if specified and different from Batch A)
                if staff_batch_b_id and staff_batch_b_id != staff_id:
                    staff_batch_b_member = get_object_or_404(Staff, staff_id=staff_batch_b_id)
                    # Limit Check for Batch B Staff
                    existing_assignments = Subject.objects.filter(staff=staff_batch_b_member, semester=subject.semester).exclude(code=subject.code)
                    existing_b_assignments = Subject.objects.filter(staff_batch_b=staff_batch_b_member, semester=subject.semester).exclude(code=subject.code)
                    
                    if subject.subject_type == 'Theory':
                        existing_theory = (existing_assignments.filter(subject_type='Theory') | existing_b_assignments.filter(subject_type='Theory')).first()
                        if existing_theory:
                            messages.error(request, f"Cannot assign Batch B: {staff_batch_b_member.name} already handles a Theory subject in Sem {subject.semester} ({existing_theory.code}). Limit: 1 Theory + 1 Lab.")
                            allowed = False
                    elif subject.subject_type == 'Lab':
                        existing_lab = (existing_assignments.filter(subject_type='Lab') | existing_b_assignments.filter(subject_type='Lab')).first()
                        if existing_lab:
                            messages.error(request, f"Cannot assign Batch B: {staff_batch_b_member.name} already handles a Lab in Sem {subject.semester} ({existing_lab.code}). Limit: 1 Theory + 1 Lab.")
                            allowed = False

                if allowed:
                    subject.staff = staff_member
                    subject.staff_batch_b = staff_batch_b_member
                    subject.assigned_batch = 'Both' # Standard default
                    if location_name:
                        subject.location_name = location_name
                        matched_lab = Lab.objects.filter(name=location_name).first()
                        if not matched_lab:
                            matched_lab = Lab.objects.filter(short_name=location_name).first()
                        if matched_lab:
                            subject.lab = matched_lab
                        else:
                            # If non-lab classroom chosen, reset lab link
                            subject.lab = None
                    
                    if subject.subject_type == 'Lab':
                        # Exclude assigned IC faculty from lab assistant lists
                        ic_id_a = staff_member.staff_id if staff_member else None
                        ic_id_b = staff_batch_b_member.staff_id if staff_batch_b_member else ic_id_a

                        assistant_ids_a = [sid for sid in assistant_ids_a if sid and sid != ic_id_a]
                        assistant_ids_b = [sid for sid in assistant_ids_b if sid and sid != ic_id_b and sid != ic_id_a]

                        asst_members_a = list(Staff.objects.filter(staff_id__in=assistant_ids_a))
                        asst_members_b = list(Staff.objects.filter(staff_id__in=assistant_ids_b))
                        subject.assistant_staff = asst_members_a[0] if asst_members_a else None
                        subject.assistant_staff_batch_b = asst_members_b[0] if asst_members_b else None
                        subject.save()
                        subject.assistant_staffs.set(asst_members_a)
                        subject.assistant_staffs_batch_b.set(asst_members_b)
                    else:
                        subject.assistant_staff = None
                        subject.assistant_staff_batch_b = None
                        subject.save()
                        subject.assistant_staffs.clear()
                        subject.assistant_staffs_batch_b.clear()
                    
                    if staff_member and staff_batch_b_member:
                        messages.success(request, f"Assigned {staff_member.name} (Batch A) and {staff_batch_b_member.name} (Batch B) to {subject.name}.")
                    elif staff_member:
                        messages.success(request, f"Assigned {staff_member.name} to {subject.name} (Both Batches).")
                    elif staff_batch_b_member:
                        messages.success(request, f"Assigned {staff_batch_b_member.name} to {subject.name} (Batch B only).")
                    else:
                        messages.success(request, f"Updated assignment for {subject.name}.")

        elif action == 'delete_subject':
            subject_id = request.POST.get('subject_id')
            if subject_id:
                subject = get_object_or_404(Subject, id=subject_id)
                name = subject.name
                subject.delete()
                messages.success(request, f"Subject '{name}' deleted successfully.")

        return redirect('staffs:manage_subjects')

    # Group subjects by semester
    subjects = Subject.objects.all().select_related('staff', 'staff_batch_b', 'assistant_staff', 'assistant_staff_batch_b', 'lab', 'lab__staff', 'lab__assistant_staff', 'classroom').order_by('semester', 'code')
    staff_members = Staff.objects.all().order_by('name')
    class_mappings = ClassMapping.objects.all().order_by('semester', 'class_name')
    labs = Lab.objects.all().order_by('name')
    
    # Organize into a dict for easier template iteration: { 1: [subj1, subj2], 2: [...] }
    subjects_by_sem = {}
    for i in range(1, 9):
        subjects_by_sem[i] = []
        
    for subj in subjects:
        if subj.semester in subjects_by_sem:
            subjects_by_sem[subj.semester].append(subj)
            
    return render(request, 'staff/manage_subjects.html', {
        'subjects_by_sem': subjects_by_sem,
        'staff_members': staff_members,
        'class_mappings': class_mappings,
        'labs': labs,
        'current_staff': current_staff
    })


def hod_live_class_visualisation(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    if staff.role not in ['HOD', 'Technical Officer', 'Office Staff'] and not staff.is_admin:
        messages.error(request, "Access Denied: You do not have permission to view Live Class Visualisation.")
        return redirect('staffs:staff_dashboard')

    now = timezone.localtime(timezone.now())
    day_name = now.strftime('%A') # e.g. "Monday"
    current_time_str = now.strftime('%I:%M %p')
    
    hour = now.hour
    minute = now.minute
    total_minutes = hour * 60 + minute

    # Official System Timetable Period Timings (in minutes from midnight)
    # P1: 08:30 (510) - 09:30 (570)
    # P2: 09:30 (570) - 10:30 (630)
    # Tea Break: 10:30 - 10:40
    # P3: 10:40 (640) - 11:40 (700)
    # P4: 11:40 (700) - 12:40 (760)
    # Lunch Break: 12:40 - 13:30
    # P5: 13:30 (810) - 14:30 (870)
    # P6: 14:30 (870) - 15:30 (930)
    # P7: 15:30 (930) - 16:30 (990)
    
    current_period = None
    if 510 <= total_minutes < 570:
        current_period = 1
    elif 570 <= total_minutes < 630:
        current_period = 2
    elif 640 <= total_minutes < 700:
        current_period = 3
    elif 700 <= total_minutes < 760:
        current_period = 4
    elif 810 <= total_minutes < 870:
        current_period = 5
    elif 870 <= total_minutes < 930:
        current_period = 6
    elif 930 <= total_minutes < 990:
        current_period = 7

    # Optional manual period selector override via query string (e.g. ?period=3)
    requested_period = request.GET.get('period')
    if requested_period and requested_period.isdigit():
        current_period = int(requested_period)

    class_mappings = list(ClassMapping.objects.all().order_by('semester', 'class_name'))
    labs = list(Lab.objects.all().select_related('staff').order_by('name'))

    from .utils import filter_active_timetable_qs
    today_date_val = now.date()
    active_tt_qs = filter_active_timetable_qs(
        Timetable.objects.all(),
        target_date=today_date_val,
    ).select_related('subject', 'subject__staff', 'subject__staff_batch_b', 'staff')
    timetable_today = list(active_tt_qs.filter(day=day_name))
    if not timetable_today:
        timetable_today = list(active_tt_qs)

    period_map = {p: [] for p in range(1, 8)}
    for entry in timetable_today:
        if 1 <= entry.period <= 7:
            period_map[entry.period].append(entry)

    # Active period to showcase: if outside working hours, default to P3 or period with entries
    active_period = current_period
    if not active_period:
        for p in range(1, 8):
            if period_map[p]:
                active_period = p
                break
        if not active_period:
            active_period = 3

    current_entries = period_map.get(active_period, [])
    room_cards = []

    # 1. Process Classrooms
    for idx, cm in enumerate(class_mappings):
        live_entry = None
        next_entry = None
        
        # Match by subject location name or classroom FK first
        for e in current_entries:
            if e.subject:
                sub_loc = (e.subject.location_name or '').lower()
                rm_name = (cm.room_name or '').lower()
                cls_name = (cm.class_name or '').lower()
                if (rm_name and rm_name in sub_loc) or (cls_name and cls_name in sub_loc) or (getattr(e.subject, 'classroom_id', None) == cm.id):
                    live_entry = e
                    break

        # Fallback 1: Match by semester
        if not live_entry and cm.semester:
            for e in current_entries:
                if e.semester == cm.semester:
                    live_entry = e
                    break

        # Fallback 2: Match any Theory subject in active period
        if not live_entry:
            theory_entries = [e for e in current_entries if e.subject and e.subject.subject_type == 'Theory']
            if theory_entries:
                live_entry = theory_entries[idx % len(theory_entries)]

        # Fallback 3: Any entry in active period
        if not live_entry and current_entries:
            live_entry = current_entries[idx % len(current_entries)]

        next_p = (active_period % 7) + 1
        next_entries = period_map.get(next_p, [])
        if next_entries:
            next_entry = next_entries[0]

        status = 'LIVE' if (live_entry and live_entry.subject) else 'VACANT'
        status_display = '🔴 LIVE NOW' if status == 'LIVE' else '🟢 VACANT'

        day_schedule = []
        for p in range(1, 8):
            p_list = period_map.get(p, [])
            p_sub = None
            p_staff = None
            for e in p_list:
                if e.subject:
                    sub_loc = (e.subject.location_name or '').lower()
                    if (cm.room_name.lower() in sub_loc) or (cm.class_name.lower() in sub_loc) or (cm.semester and e.semester == cm.semester) or (e.subject.subject_type == 'Theory'):
                        p_sub = e.subject
                        p_staff = e.staff or e.subject.staff
                        break
            if not p_sub and p_list:
                p_sub = p_list[0].subject
                p_staff = p_list[0].staff or (p_sub.staff if p_sub else None)

            day_schedule.append({
                'period': p,
                'is_current': p == active_period,
                'subject': p_sub,
                'staff': p_staff,
            })

        room_cards.append({
            'id': f'class-{cm.id}',
            'type': 'Classroom',
            'title': cm.class_name,
            'room_name': cm.room_name,
            'semester': cm.semester or (live_entry.semester if live_entry else None),
            'incharge': None,
            'status': status,
            'status_display': status_display,
            'live_entry': live_entry,
            'next_entry': next_entry,
            'day_schedule': day_schedule,
        })

    # 2. Process Laboratories
    for idx, lab in enumerate(labs):
        live_entry = None
        next_entry = None

        for e in current_entries:
            if e.subject:
                sub_loc = (e.subject.location_name or '').lower()
                l_name = lab.name.lower()
                l_short = (lab.short_name or '').lower()
                if (l_name and l_name in sub_loc) or (l_short and l_short in sub_loc) or (getattr(e.subject, 'lab_id', None) == lab.id):
                    live_entry = e
                    break

        if not live_entry:
            lab_entries = [e for e in current_entries if e.subject and e.subject.subject_type == 'Lab']
            if lab_entries:
                live_entry = lab_entries[idx % len(lab_entries)]

        next_p = (active_period % 7) + 1
        next_entries = period_map.get(next_p, [])
        if next_entries:
            next_entry = next_entries[0]

        status = 'LIVE' if (live_entry and live_entry.subject) else 'VACANT'
        status_display = '🔴 LIVE NOW' if status == 'LIVE' else '🟢 VACANT'

        day_schedule = []
        for p in range(1, 8):
            p_list = period_map.get(p, [])
            p_sub = None
            p_staff = None
            for e in p_list:
                if e.subject:
                    sub_loc = (e.subject.location_name or '').lower()
                    if (lab.name.lower() in sub_loc) or (lab.short_name and lab.short_name.lower() in sub_loc) or (e.subject.subject_type == 'Lab'):
                        p_sub = e.subject
                        p_staff = e.staff or e.subject.staff
                        break
            if not p_sub and p_list:
                p_sub = p_list[0].subject
                p_staff = p_list[0].staff or (p_sub.staff if p_sub else None)

            day_schedule.append({
                'period': p,
                'is_current': p == active_period,
                'subject': p_sub,
                'staff': p_staff,
            })

        room_cards.append({
            'id': f'lab-{lab.id}',
            'type': 'Lab',
            'title': lab.name,
            'room_name': lab.short_name,
            'semester': live_entry.semester if live_entry else None,
            'incharge': lab.staff,
            'status': status,
            'status_display': status_display,
            'live_entry': live_entry,
            'next_entry': next_entry,
            'day_schedule': day_schedule,
        })

    total_rooms = len(room_cards)
    live_count = sum(1 for r in room_cards if r['status'] == 'LIVE')
    vacant_count = total_rooms - live_count
    classroom_count = sum(1 for r in room_cards if r['type'] == 'Classroom')
    lab_count = sum(1 for r in room_cards if r['type'] == 'Lab')

    return render(request, 'staff/live_class_visualisation.html', {
        'staff': staff,
        'day_name': day_name,
        'current_time_str': current_time_str,
        'current_period': active_period,
        'room_cards': room_cards,
        'total_rooms': total_rooms,
        'live_count': live_count,
        'vacant_count': vacant_count,
        'classroom_count': classroom_count,
        'lab_count': lab_count,
    })


def manage_marks(request, subject_id):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from .models import Subject


    subject = get_object_or_404(Subject, id=subject_id)
    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    # Access Control: HOD or Assigned Staff
    if not current_staff.is_staff_admin and subject.staff != current_staff:
        messages.error(request, "Access Denied: You are not assigned to this subject.")
        return redirect('staffs:staff_dashboard')

    # Basic Access Control completed.

    from django.db.models import Q
    # Fetch students who are CURRENTLY in this semester OR have GPA data for this semester
    students = Student.objects.filter(
        Q(current_semester=subject.semester) | 
        Q(gpa_records__semester=subject.semester)
    ).distinct().order_by('roll_number')

    # Import StudentMarks locally to ensure it is available
    from students.models import StudentMarks

    if request.method == 'POST':
        for student in students:
            test1 = request.POST.get(f'test1_{student.roll_number}')
            test2 = request.POST.get(f'test2_{student.roll_number}')
            internal = request.POST.get(f'internal_{student.roll_number}')
            
            # Clean empty strings to None
            test1 = int(test1) if test1 else None
            test2 = int(test2) if test2 else None
            internal = int(internal) if internal else None

            # Update or Create marks
            StudentMarks.objects.update_or_create(
                student=student, 
                subject=subject,
                defaults={
                    'test1_marks': test1,
                    'test2_marks': test2,
                    'internal_marks': internal
                }
            )
        messages.success(request, "Marks updated successfully.")
        return redirect('staffs:manage_marks', subject_id=subject.id)
    
    # Determine if read-only
    # HOD can view all, but should only edit if they are the assigned staff
    is_readonly = False
    if current_staff.is_staff_admin and subject.staff != current_staff:
        is_readonly = True

    # Pre-fetch existing marks for display
    student_marks_map = {}
    marks_entries = StudentMarks.objects.filter(subject=subject, student__in=students)
    for entry in marks_entries:
        student_marks_map[entry.student.roll_number] = entry

    # Correlation Logic: Fetch Claimed Grades from StudentGPA
    from students.models import StudentGPA
    claimed_grades_map = {}
    
    # Fetch GPA records for this semester for these students
    gpa_records = StudentGPA.objects.filter(student__in=students, semester=subject.semester)
    
    for record in gpa_records:
        if record.subject_data:
            # Find the grade for this specific subject
            for sub_data in record.subject_data:
                # Match by Code (Case insensitive comparison just in case)
                if sub_data.get('code', '').strip().upper() == subject.code.strip().upper():
                    grade = sub_data.get('grade', '-')
                    code = sub_data.get('code', '')
                    if grade:
                        claimed_grades_map[record.student.roll_number] = {
                            'grade': grade,
                            'code': code
                        }
                    break

    return render(request, 'staff/manage_marks.html', {
        'subject': subject,
        'students': students,
        'student_marks_map': student_marks_map,
        'claimed_grades_map': claimed_grades_map,
        'is_readonly': is_readonly
    })

def manage_attendance(request, subject_id):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    from .models import Subject, Timetable, ClassSubstitutionRequest, StaffHourSwapRequest, AcademicCalendarOverride
    from .utils import get_effective_day_order
    from students.models import Student, StudentAttendance
    from django.db.models import Q
    import datetime
    import calendar
    from django.urls import reverse

    subject = get_object_or_404(Subject, id=subject_id)
    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    # --- Date Handling (Current Selected Date) ---
    date_str = request.GET.get('date')
    if date_str:
        try:
            date_obj = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
             date_obj = datetime.date.today()
    else:
        date_obj = datetime.date.today()

    # Effective Day Order & Holiday Override Check
    effective_day_name, is_calendar_holiday, is_working_saturday, calendar_override = get_effective_day_order(date_obj)

    prefill_time = request.GET.get('time', '')
    prefill_end_time = request.GET.get('end_time', '')

    PERIOD_TIMES = {
        1: ('08:30', '09:30'),
        2: ('09:30', '10:30'),
        3: ('10:40', '11:40'),
        4: ('11:40', '12:40'),
        5: ('13:30', '14:30'),
        6: ('14:30', '15:30'),
        7: ('15:30', '16:30'),
    }

    # Determine period if provided in query string or derived from prefill_time
    period_param = request.GET.get('period')
    period = int(period_param) if period_param and period_param.isdigit() else None
    if not period and prefill_time:
        for p_num, (p_start, p_end) in PERIOD_TIMES.items():
            if p_start == prefill_time:
                period = p_num
                break

    # Check for Substitution
    sub_req = ClassSubstitutionRequest.objects.filter(
        substitute=current_staff,
        subject=subject,
        date=date_obj,
        status='Approved'
    ).first()

    # Check for Hour Swap (temporary date-specific swaps; permanent swaps live directly in Timetable)
    if period:
        hour_swap_req = StaffHourSwapRequest.objects.filter(
            swap_type='temporary',
            status='Approved'
        ).filter(
            Q(target_staff=current_staff, requester_date=date_obj, requester_period=period, requester_subject=subject) |
            Q(requester=current_staff, target_date=date_obj, target_period=period, target_subject=subject)
        ).first()
    else:
        hour_swap_req = StaffHourSwapRequest.objects.filter(
            swap_type='temporary',
            status='Approved'
        ).filter(
            Q(target_staff=current_staff, requester_date=date_obj, requester_subject=subject) |
            Q(requester=current_staff, target_date=date_obj, target_subject=subject)
        ).first()

    is_substitute = (sub_req is not None) or (hour_swap_req is not None)


    # Access Control
    is_lab_assistant_only = (subject.subject_type == 'Lab' and (subject.assistant_staff == current_staff or subject.assistant_staff_batch_b == current_staff or (subject.lab and subject.lab.assistant_staff == current_staff)) and subject.staff != current_staff and subject.staff_batch_b != current_staff)
    if is_lab_assistant_only and not is_substitute and not current_staff.is_staff_admin:
        messages.error(request, "Access Denied: Lab Assistants are assigned for lab support and cannot mark attendance. Attendance marking is reserved for the course instructor or assigned substitute.")
        return redirect('staffs:staff_dashboard')

    can_manage_att = (
        current_staff.is_staff_admin or 
        current_staff.has_role('Attendance Incharge') or 
        current_staff.has_role('Student Coordinator') or 
        subject.staff == current_staff or 
        subject.staff_batch_b == current_staff or 
        is_substitute
    )
    if not can_manage_att:
        messages.error(request, "Access Denied: You are not assigned to this subject.")
        return redirect('staffs:staff_dashboard')

    formatted_date = date_obj.strftime('%Y-%m-%d')
    day_name = effective_day_name

    from .utils import filter_active_timetable_qs
    tt_entries = filter_active_timetable_qs(
        Timetable.objects.filter(subject=subject, day=day_name),
        target_date=date_obj,
    ).order_by('period')

    # Determine batch selection
    selected_batch = request.GET.get('batch') or request.POST.get('batch') or ''
    selected_batch = selected_batch.strip()

    if not selected_batch:
        if subject.staff_batch_b == current_staff and subject.staff != current_staff:
            selected_batch = 'B'
        elif subject.staff == current_staff and subject.staff_batch_b and subject.staff_batch_b != current_staff:
            selected_batch = 'A'
        else:
            matched_entry = None
            if prefill_time:
                for entry in tt_entries:
                    times = PERIOD_TIMES.get(entry.period, ('--', '--'))
                    if times[0] == prefill_time and entry.batch in ['A', 'B']:
                        matched_entry = entry
                        break
            if not matched_entry and tt_entries.exists():
                matched_entry = tt_entries.first()

            if matched_entry and matched_entry.batch in ['A', 'B']:
                selected_batch = matched_entry.batch
            elif subject.assigned_batch in ['A', 'B']:
                selected_batch = subject.assigned_batch
            else:
                selected_batch = 'All'

    # Student querying & batch filtering
    all_sem_students = Student.objects.filter(current_semester=subject.semester).order_by('roll_number')
    count_all = all_sem_students.count()
    count_batch_a = all_sem_students.filter(lab_batch='A').count()
    count_batch_b = all_sem_students.filter(lab_batch='B').count()

    if selected_batch == 'A':
        students = all_sem_students.filter(lab_batch='A')
    elif selected_batch == 'B':
        students = all_sem_students.filter(lab_batch='B')
    else:
        students = all_sem_students

    # Determine if read-only (including Academic Calendar Holidays)
    is_readonly = False
    if is_calendar_holiday:
        is_readonly = True
    elif current_staff.is_staff_admin and subject.staff != current_staff and subject.staff_batch_b != current_staff and not is_substitute:
        is_readonly = True

    # --- POST Handler (Saving Attendance / Holiday Marking) ---
    today_date = datetime.date.today()
    now_time = datetime.datetime.now().time()

    is_upcoming = False
    upcoming_reason = ""
    if date_obj > today_date:
        is_upcoming = True
        upcoming_reason = f"Attendance cannot be marked for future date ({date_obj.strftime('%d-%b-%Y')})."

    if request.method == 'POST':
        if is_calendar_holiday:
            hol_label = calendar_override.title if (calendar_override and calendar_override.title) else "Academic Calendar Holiday"
            messages.error(request, f"Attendance cannot be marked on {date_obj.strftime('%d-%b-%Y')}: Declared as Holiday in Academic Calendar ({hol_label}).")
            return redirect(request.path + f"?date={formatted_date}")

        if is_readonly or is_upcoming:
             reason = upcoming_reason if is_upcoming else "Read-only access: Cannot save attendance."
             messages.error(request, reason)
             return redirect(request.path + f"?date={formatted_date}")

        post_date_str = request.POST.get('attendance_date')
        if post_date_str:
             try:
                save_date = datetime.datetime.strptime(post_date_str, '%Y-%m-%d').date()
             except ValueError:
                save_date = date_obj
        else:
            save_date = date_obj

        # Additional check on post save_date
        if save_date > today_date:
            messages.error(request, f"Attendance cannot be marked for future date ({save_date.strftime('%d-%b-%Y')}).")
            return redirect(request.path + f"?date={save_date.strftime('%Y-%m-%d')}")

        # VALIDATION: Block Academic Calendar Holidays & check Timetable (using effective day order)
        save_eff_day, is_save_cal_holiday, _, save_cal_override = get_effective_day_order(save_date)
        if is_save_cal_holiday:
            hol_label = save_cal_override.title if (save_cal_override and save_cal_override.title) else "Academic Calendar Holiday"
            messages.error(request, f"Attendance cannot be marked on {save_date.strftime('%d-%b-%Y')}: Declared as Holiday in Academic Calendar ({hol_label}).")
            return redirect(request.path + f"?date={save_date.strftime('%Y-%m-%d')}")
        has_timetable = filter_active_timetable_qs(
            Timetable.objects.filter(semester=subject.semester, subject=subject, day=save_eff_day),
            target_date=save_date,
        ).exists()
        
        is_extra_class = request.POST.get('is_extra_class')
        
        if not has_timetable and not is_extra_class:
             messages.error(request, f"Attendance cannot be marked for {formatted_date} ({save_eff_day}). {subject.code} is not scheduled in the timetable. Check 'Extra / Special Class' to proceed.")
             return redirect(request.path + f"?date={save_date.strftime('%Y-%m-%d')}")

        # Save Logic
        class_time_str = request.POST.get('class_time')
        end_time_str = request.POST.get('end_time')
        class_time = None
        end_time = None

        if class_time_str:
            try:
                class_time = datetime.datetime.strptime(class_time_str, '%H:%M').time()
            except ValueError:
                class_time = None
        
        if end_time_str:
            try:
                end_time = datetime.datetime.strptime(end_time_str, '%H:%M').time()
            except ValueError:
                end_time = None

        time_msg = ""
        if class_time:
            time_msg = f" at {class_time.strftime('%I:%M %p')}"
            if end_time:
                time_msg += f" - {end_time.strftime('%I:%M %p')}"

        batch_msg = f" (Batch {selected_batch})" if selected_batch in ['A', 'B'] else ""

        # ACTION: Mark Entire Class Session as Holiday
        if request.POST.get('mark_as_holiday') or request.POST.get('action') == 'mark_holiday':
            count_holiday = 0
            for student in students:
                StudentAttendance.objects.update_or_create(
                    student=student,
                    subject=subject,
                    date=save_date,
                    time=class_time,
                    defaults={
                        'status': 'Holiday',
                        'end_time': end_time
                    }
                )
                count_holiday += 1
            messages.success(request, f"🏖️ Attendance marked as Holiday for {save_date.strftime('%d-%b-%Y')} ({save_eff_day}){time_msg}{batch_msg}. {count_holiday} student records marked. This session will NOT be counted towards conducted classes for attendance calculations.")
            redirect_url = reverse('staffs:manage_attendance', kwargs={'subject_id': subject.id}) + f"?date={save_date.strftime('%Y-%m-%d')}"
            if class_time_str: redirect_url += f"&time={class_time_str}"
            if end_time_str: redirect_url += f"&end_time={end_time_str}"
            if selected_batch: redirect_url += f"&batch={selected_batch}"
            return redirect(redirect_url)

        # Standard Attendance Saving
        count_present = 0
        count_absent = 0
        count_holiday = 0
        count_od = 0
        for student in students:
            status = request.POST.get(f'status_{student.roll_number}')
            if status in ['Present', 'Absent', 'Holiday', 'OD']:
                StudentAttendance.objects.update_or_create(
                    student=student, 
                    subject=subject, 
                    date=save_date,
                    time=class_time,
                    defaults={
                        'status': status,
                        'end_time': end_time
                    }
                )
                if status == 'Present': count_present += 1
                elif status == 'Absent': count_absent += 1
                elif status == 'Holiday': count_holiday += 1
                elif status == 'OD': count_od += 1
            else:
                # If unmarked or cleared, delete existing attendance record for this student/date/time
                StudentAttendance.objects.filter(
                    student=student,
                    subject=subject,
                    date=save_date,
                    time=class_time
                ).delete()
        
        if count_present == 0 and count_absent == 0 and count_holiday == 0 and count_od == 0:
            messages.success(request, f"Attendance cleared for {save_date.strftime('%d-%b-%Y')} ({save_eff_day}){time_msg}{batch_msg}.")
        elif count_holiday > 0 and count_present == 0 and count_absent == 0:
            messages.success(request, f"🏖️ Attendance marked as Holiday for {save_date.strftime('%d-%b-%Y')} ({save_eff_day}){time_msg}{batch_msg}. Excluded from attendance calculations.")
        else:
            msg_parts = [f"{count_present} Present", f"{count_absent} Absent"]
            if count_od > 0: msg_parts.append(f"{count_od} On Duty")
            if count_holiday > 0: msg_parts.append(f"{count_holiday} Holiday")
            messages.success(request, f"Attendance saved for {save_date.strftime('%d-%b-%Y')} ({save_eff_day}){time_msg}{batch_msg}. " + ", ".join(msg_parts) + ".")
        
        redirect_url = reverse('staffs:manage_attendance', kwargs={'subject_id': subject.id}) + f"?date={save_date.strftime('%Y-%m-%d')}"
        if class_time_str:
            redirect_url += f"&time={class_time_str}"
        if end_time_str:
            redirect_url += f"&end_time={end_time_str}"
        if selected_batch:
            redirect_url += f"&batch={selected_batch}"
        return redirect(redirect_url)

    # --- Fetch Data for List View (Selected Date) ---
    today_periods = []
    current_period = None

    # Group contiguous timetable periods for the subject
    periods_list = sorted(list(set(e.period for e in tt_entries if e.period)))
    grouped_tt = []
    for p in periods_list:
        if grouped_tt and grouped_tt[-1][-1] == p - 1:
            grouped_tt[-1].append(p)
        else:
            grouped_tt.append([p])

    for grp in grouped_tt:
        first_p = grp[0]
        last_p = grp[-1]
        times_first = PERIOD_TIMES.get(first_p, ('--', '--'))
        times_last = PERIOD_TIMES.get(last_p, ('--', '--'))
        start_str = times_first[0]
        end_str = times_last[1]

        if len(grp) == 1:
            badge_str = f"P{first_p}"
            label_str = f"P{first_p} ({start_str}–{end_str})"
        else:
            badge_str = f"P{first_p}–P{last_p}"
            label_str = f"P{first_p}–P{last_p} ({start_str}–{end_str})"

        try:
            start_t = datetime.datetime.strptime(start_str, '%H:%M').time()
        except ValueError:
            start_t = None

        is_p_marked = False
        if start_t and students.exists():
            is_p_marked = StudentAttendance.objects.filter(subject=subject, date=date_obj, time=start_t, student__in=students).exists()
        if not is_p_marked and students.exists():
            is_p_marked = StudentAttendance.objects.filter(subject=subject, date=date_obj, time__isnull=True, student__in=students).exists()

        is_p_holiday = is_calendar_holiday or (
            start_t and StudentAttendance.objects.filter(subject=subject, date=date_obj, time=start_t, status='Holiday').exists()
        )

        is_p_future_date = (date_obj > today_date)
        if is_p_holiday:
            p_badge = "🏖️ Holiday"
            p_class = "holiday"
        elif is_p_marked:
            p_badge = "✓ Marked"
            p_class = "marked"
        elif is_p_future_date:
            p_badge = "🔒 Upcoming"
            p_class = "upcoming"
        elif date_obj == today_date and start_t and start_t > now_time:
            p_badge = "🕒 Scheduled"
            p_class = "unmarked"
        else:
            p_badge = "⚠️ Unmarked"
            p_class = "unmarked"

        is_sel = False
        if prefill_time:
            if prefill_end_time:
                is_sel = (prefill_time == start_str and prefill_end_time == end_str) or (prefill_time == start_str)
            else:
                is_sel = (prefill_time == start_str)

        p_url = f"?date={formatted_date}&time={start_str}&end_time={end_str}"
        first_entry = next((e for e in tt_entries if e.period == first_p), None)
        first_batch = first_entry.batch if first_entry else selected_batch
        if first_batch in ['A', 'B']:
            p_url += f"&batch={first_batch}"
        elif selected_batch in ['A', 'B']:
            p_url += f"&batch={selected_batch}"

        p_info = {
            'period': first_p,
            'last_period': last_p,
            'badge': badge_str,
            'label': label_str,
            'start': start_str,
            'end': end_str,
            'batch': first_batch or 'A & B',
            'is_selected': is_sel,
            'status_badge': p_badge,
            'status_class': p_class,
            'url': p_url
        }
        today_periods.append(p_info)
        if is_sel and not current_period:
            current_period = p_info

    if not current_period and prefill_time:
        for p in today_periods:
            if p['start'] == prefill_time:
                p['is_selected'] = True
                current_period = p
                break
        if not current_period:
            disp_end = prefill_end_time or '--'
            current_period = {
                'period': None,
                'badge': 'Extra',
                'label': f"Extra Class ({prefill_time}–{disp_end})",
                'start': prefill_time,
                'end': disp_end,
                'is_selected': True,
                'status_badge': '',
                'status_class': ''
            }
    elif not current_period and today_periods:
        today_periods[0]['is_selected'] = True
        current_period = today_periods[0]
        prefill_time = current_period['start']
        prefill_end_time = current_period['end']

    if current_period and prefill_end_time and current_period.get('end') != prefill_end_time:
        current_period['end'] = prefill_end_time
        current_period['label'] = f"{current_period['badge']} ({current_period['start']}–{prefill_end_time})"

    if is_upcoming:
        is_readonly = True

    # Fetch Attendance Records
    class_time_obj = None
    if prefill_time:
        try:
            class_time_obj = datetime.datetime.strptime(prefill_time, '%H:%M').time()
        except ValueError:
            class_time_obj = None

    attendance_qs = StudentAttendance.objects.filter(subject=subject, date=date_obj, student__in=students)
    if class_time_obj:
        attendance_qs = attendance_qs.filter(Q(time=class_time_obj) | Q(time__isnull=True))

    attendance_map = {entry.student.roll_number: entry.status for entry in attendance_qs}
    prev_day = (date_obj - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    next_day = (date_obj + datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    today_date_str = datetime.date.today().strftime('%Y-%m-%d')
    is_holiday_session = bool(attendance_map) and all(v == 'Holiday' for v in attendance_map.values())

    return render(request, 'staff/manage_attendance.html', {
        'subject': subject,
        'students': students,
        'attendance_map': attendance_map,
        'current_date': formatted_date,
        'is_readonly': is_readonly,
        'is_upcoming': is_upcoming,
        'upcoming_reason': upcoming_reason,
        'prefill_time': prefill_time,
        'prefill_end_time': prefill_end_time,
        'current_period': current_period,
        'today_periods': today_periods,
        'day_name': day_name,
        'is_calendar_holiday': is_calendar_holiday,
        'is_working_saturday': is_working_saturday,
        'calendar_override': calendar_override,
        'is_holiday_session': is_holiday_session,
        'prev_day': prev_day,
        'next_day': next_day,
        'today_date': today_date_str,
        'selected_batch': selected_batch,
        'count_all': count_all,
        'count_batch_a': count_batch_a,
        'count_batch_b': count_batch_b,
        'sub_req': sub_req,
    })


def academic_calendar_console(request):
    """
    Academic Calendar Console for HOD / Staff:
    Manage full semester schedules, holidays/vacations (single or date range),
    custom Day Orders (e.g. Working Saturday - Monday Order), cumulative Working Day #
    tracking matching institutional Academic Calendar format, CSV import/export, and
    automatic StudentAttendance Holiday synchronization.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    import csv
    import datetime
    import io
    from django.core.paginator import Paginator
    from django.db.models import Q
    from django.http import HttpResponse
    from django.urls import reverse
    from .models import AcademicCalendarOverride
    from .utils import (
        compute_academic_calendar_rows,
        get_calendar_holiday_dates,
        resolve_academic_year,
        sync_calendar_holiday_attendance,
    )
    from students.models import StudentAttendance

    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    def _parse_date_flex(val):
        if not val:
            return None
        val = val.strip()
        for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y'):
            try:
                return datetime.datetime.strptime(val, fmt).date()
            except ValueError:
                continue
        return None

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()

        if action == 'add_override':
            date_str = request.POST.get('override_date', '').strip()
            end_str = request.POST.get('end_date', '').strip()
            day_type = request.POST.get('day_type', 'Holiday').strip()
            day_order = request.POST.get('day_order', '').strip()
            title = request.POST.get('title', '').strip()
            description = request.POST.get('description', '').strip()
            ay = request.POST.get('academic_year', '').strip() or resolve_academic_year()
            sem_type = request.POST.get('semester_type', 'All').strip() or 'All'
            sync_att = request.POST.get('sync_attendance', 'true') in ('true', 'on', '1')

            start_d = _parse_date_flex(date_str)
            end_d = _parse_date_flex(end_str) if end_str else start_d

            if not start_d:
                messages.error(request, "Please select a valid Start Date.")
            elif day_type == 'Holiday' and not title:
                messages.error(request, "Please enter a Holiday / Occasion title.")
            else:
                if end_d < start_d:
                    end_d = start_d
                span_days = (end_d - start_d).days + 1
                if span_days > 180:
                    messages.error(request, "Date range cannot exceed 180 days per entry.")
                else:
                    saved_dates = []
                    cur = start_d
                    while cur <= end_d:
                        AcademicCalendarOverride.objects.update_or_create(
                            date=cur,
                            defaults={
                                'day_type': day_type,
                                'day_order': day_order if (day_type == 'WorkingDay' and day_order) else None,
                                'title': title,
                                'description': description,
                                'academic_year': ay,
                                'semester_type': sem_type,
                            }
                        )
                        saved_dates.append(cur)
                        cur += datetime.timedelta(days=1)

                    if day_type == 'Holiday':
                        upd, crt = sync_calendar_holiday_attendance(saved_dates, mark_scheduled_slots=sync_att)
                        msg = f"Declared Holiday for {len(saved_dates)} day(s) ({title})."
                        if upd or crt:
                            msg += f" Marked {upd} existing and {crt} scheduled attendance record(s) as Holiday."
                        messages.success(request, msg)
                    else:
                        messages.success(
                            request,
                            f"Saved Working Day schedule for {len(saved_dates)} day(s) ({title or 'Instructional Day'})."
                        )

        elif action == 'generate_semester':
            start_d = _parse_date_flex(request.POST.get('gen_start_date', ''))
            end_d = _parse_date_flex(request.POST.get('gen_end_date', ''))
            ay = request.POST.get('gen_academic_year', '').strip() or resolve_academic_year()
            sem_type = request.POST.get('gen_semester_type', 'Even').strip() or 'Even'
            comm_title = request.POST.get('commencement_title', '').strip() or f"Commencement of {sem_type} Semester"
            auto_sun = request.POST.get('auto_sunday') in ('true', 'on', '1')
            auto_sat = request.POST.get('auto_saturday') in ('true', 'on', '1')
            overwrite = request.POST.get('overwrite_existing') in ('true', 'on', '1')

            if not start_d or not end_d or end_d < start_d:
                messages.error(request, "Please select a valid Start Date and End Date.")
            elif (end_d - start_d).days > 240:
                messages.error(request, "Semester generation range cannot exceed 240 days.")
            else:
                created_or_updated = 0
                holiday_dates_gen = []
                cur = start_d
                while cur <= end_d:
                    wd = cur.weekday()
                    is_wknd_holiday = (wd == 6 and auto_sun) or (wd == 5 and auto_sat)
                    d_type = 'Holiday' if is_wknd_holiday else 'WorkingDay'
                    d_title = 'Holiday' if is_wknd_holiday else (comm_title if cur == start_d else '')

                    exists = AcademicCalendarOverride.objects.filter(date=cur).exists()
                    if not exists or overwrite:
                        AcademicCalendarOverride.objects.update_or_create(
                            date=cur,
                            defaults={
                                'day_type': d_type,
                                'day_order': None,
                                'title': d_title,
                                'description': '',
                                'academic_year': ay,
                                'semester_type': sem_type,
                            }
                        )
                        created_or_updated += 1
                        if d_type == 'Holiday':
                            holiday_dates_gen.append(cur)
                    cur += datetime.timedelta(days=1)

                upd = 0
                if holiday_dates_gen:
                    upd, _ = sync_calendar_holiday_attendance(holiday_dates_gen, mark_scheduled_slots=False)
                messages.success(
                    request,
                    f"Generated {created_or_updated} calendar entries ({start_d.strftime('%d-%m-%Y')} to {end_d.strftime('%d-%m-%Y')})."
                    + (f" Synced {upd} attendance record(s) on holidays." if upd else "")
                )

        elif action == 'quick_edit':
            entry_id = request.POST.get('override_id')
            entry = AcademicCalendarOverride.objects.filter(id=entry_id).first()
            if entry:
                d_type = request.POST.get('day_type', entry.day_type).strip()
                d_order = request.POST.get('day_order', '').strip()
                d_title = request.POST.get('title', '').strip()
                d_desc = request.POST.get('description', '').strip()
                entry.day_type = d_type if d_type in ('Holiday', 'WorkingDay') else entry.day_type
                entry.day_order = d_order if (entry.day_type == 'WorkingDay' and d_order) else None
                entry.title = d_title if (entry.day_type != 'Holiday' or d_title) else 'Holiday'
                entry.description = d_desc
                entry.save()
                if entry.day_type == 'Holiday':
                    upd, crt = sync_calendar_holiday_attendance([entry.date], mark_scheduled_slots=True)
                    messages.success(request, f"Updated {entry.date.strftime('%d-%m-%Y')} as Holiday (synced {upd + crt} attendance records).")
                else:
                    messages.success(request, f"Updated {entry.date.strftime('%d-%m-%Y')} successfully.")

        elif action == 'quick_toggle':
            entry_id = request.POST.get('override_id')
            entry = AcademicCalendarOverride.objects.filter(id=entry_id).first()
            if entry:
                if entry.day_type == 'Holiday':
                    entry.day_type = 'WorkingDay'
                    if entry.title == 'Holiday':
                        entry.title = ''
                    entry.save()
                    messages.success(request, f"{entry.date.strftime('%d-%m-%Y')} changed to Working Day.")
                else:
                    entry.day_type = 'Holiday'
                    entry.day_order = None
                    if not entry.title:
                        entry.title = 'Holiday'
                    entry.save()
                    upd, crt = sync_calendar_holiday_attendance([entry.date], mark_scheduled_slots=True)
                    messages.success(request, f"{entry.date.strftime('%d-%m-%Y')} marked as Holiday (synced {upd + crt} attendance records).")

        elif action == 'sync_holidays':
            h_dates = get_calendar_holiday_dates()
            upd, crt = sync_calendar_holiday_attendance(h_dates, mark_scheduled_slots=True)
            messages.success(
                request,
                f"Synced Academic Calendar Holidays with Student Attendance: updated {upd} existing record(s) and marked {crt} scheduled session(s) as Holiday."
            )

        elif action == 'import_csv':
            csv_file = request.FILES.get('calendar_csv')
            ay = request.POST.get('import_academic_year', '').strip() or resolve_academic_year()
            sem_type = request.POST.get('import_semester_type', 'All').strip() or 'All'
            if not csv_file:
                messages.error(request, "Please upload a CSV file to import.")
            else:
                try:
                    raw_text = csv_file.read().decode('utf-8-sig')
                    reader = csv.DictReader(io.StringIO(raw_text))
                    imp_count = 0
                    imp_holidays = []
                    for row in reader:
                        norm = {k.strip().lower(): (v or '').strip() for k, v in row.items() if k}
                        d_obj = _parse_date_flex(norm.get('date') or norm.get('override_date', ''))
                        if not d_obj:
                            continue
                        raw_title = norm.get('title') or norm.get('particulars') or norm.get('description') or ''
                        raw_type = (norm.get('day_type') or norm.get('type') or '').lower()
                        raw_order = norm.get('day_order') or norm.get('order') or ''
                        if 'holiday' in raw_type or 'holiday' in raw_title.lower() or not raw_type and not raw_title and d_obj.weekday() in (5, 6):
                            d_type = 'Holiday'
                            d_order = None
                            if not raw_title:
                                raw_title = 'Holiday'
                        else:
                            d_type = 'WorkingDay'
                            d_order = raw_order.title() if raw_order.title() in ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday') else None
                        AcademicCalendarOverride.objects.update_or_create(
                            date=d_obj,
                            defaults={
                                'day_type': d_type,
                                'day_order': d_order,
                                'title': raw_title,
                                'academic_year': ay,
                                'semester_type': sem_type,
                            }
                        )
                        imp_count += 1
                        if d_type == 'Holiday':
                            imp_holidays.append(d_obj)
                    if imp_holidays:
                        sync_calendar_holiday_attendance(imp_holidays, mark_scheduled_slots=False)
                    messages.success(request, f"Imported {imp_count} Academic Calendar entries cleanly.")
                except Exception as exc:
                    messages.error(request, f"CSV import failed: {exc}")

        elif action == 'delete_override':
            override_id = request.POST.get('override_id')
            AcademicCalendarOverride.objects.filter(id=override_id).delete()
            messages.success(request, "Academic calendar entry removed.")

        elif action == 'clear_filtered':
            c_ay = request.POST.get('clear_ay', '').strip()
            c_term = request.POST.get('clear_term', '').strip()
            qs_del = AcademicCalendarOverride.objects.all()
            if c_ay:
                qs_del = qs_del.filter(academic_year=c_ay)
            if c_term and c_term != 'All':
                qs_del = qs_del.filter(semester_type=c_term)
            if not c_ay and (not c_term or c_term == 'All'):
                messages.warning(request, "Select a specific Academic Year or Semester Term before clearing entries.")
            else:
                deleted_cnt, _ = qs_del.delete()
                messages.success(request, f"Removed {deleted_cnt} calendar entries.")

        next_qs = request.POST.get('next_qs', '').strip()
        target_url = reverse('staffs:academic_calendar_console')
        if next_qs:
            target_url = f"{target_url}?{next_qs}"
        return redirect(target_url)

    # --- GET Filtering, Cumulative Working Day Numbering & Export ---
    selected_ay = request.GET.get('academic_year', '').strip()
    selected_term = request.GET.get('semester_type', '').strip()
    selected_month = request.GET.get('month', '').strip()
    filter_type = request.GET.get('filter_type', '').strip()
    search_query = request.GET.get('q', '').strip()
    export_csv = request.GET.get('export', '').strip() == 'csv'

    term_qs = AcademicCalendarOverride.objects.all().order_by('date')
    if selected_ay:
        term_qs = term_qs.filter(academic_year=selected_ay)
    if selected_term and selected_term in ('Odd', 'Even'):
        term_qs = term_qs.filter(semester_type=selected_term)

    all_term_entries = list(term_qs)
    numbered_rows = compute_academic_calendar_rows(all_term_entries)

    total_working_days = sum(1 for r in numbered_rows if not r['is_holiday'])
    total_holidays = sum(1 for r in numbered_rows if r['is_holiday'])
    total_day_orders = sum(1 for r in numbered_rows if not r['is_holiday'] and r['entry'].day_order)

    # Available filter dropdown values
    all_entries_for_opts = AcademicCalendarOverride.objects.all()
    available_years = sorted(
        {ay for ay in all_entries_for_opts.values_list('academic_year', flat=True) if ay} | {resolve_academic_year()},
        reverse=True,
    )
    available_months = sorted(
        {d.strftime('%Y-%m') for d in term_qs.values_list('date', flat=True)},
    )

    # Apply view-level filters AFTER cumulative numbering so working day # stays exact
    display_rows = numbered_rows
    if selected_month:
        display_rows = [r for r in display_rows if r['date'].strftime('%Y-%m') == selected_month]
    if filter_type == 'Holiday':
        display_rows = [r for r in display_rows if r['is_holiday']]
    elif filter_type == 'WorkingDay':
        display_rows = [r for r in display_rows if not r['is_holiday']]
    elif filter_type == 'events':
        display_rows = [r for r in display_rows if (r['entry'].title and r['entry'].title != 'Holiday') or r['entry'].day_order]
    elif filter_type == 'day_order':
        display_rows = [r for r in display_rows if r['entry'].day_order]
    if search_query:
        sq = search_query.lower()
        display_rows = [
            r for r in display_rows
            if sq in (r['particulars'] or '').lower()
            or sq in (r['day_name'] or '').lower()
            or sq in r['date'].strftime('%d-%m-%Y')
            or sq in (r['entry'].description or '').lower()
        ]

    if export_csv:
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="academic_calendar.csv"'
        writer = csv.writer(response)
        writer.writerow(['Date', 'Day', 'Particulars', 'Working Day'])
        for r in display_rows:
            writer.writerow([
                r['date'].strftime('%d-%m-%Y'),
                r['day_name'],
                r['particulars'],
                r['working_day_number'] if r['working_day_number'] is not None else '',
            ])
        return response

    holiday_dates_all = get_calendar_holiday_dates()
    unsynced_holiday_count = (
        StudentAttendance.objects.filter(date__in=holiday_dates_all).exclude(status='Holiday').count()
        if holiday_dates_all else 0
    )

    paginator = Paginator(display_rows, 60)
    page_obj = paginator.get_page(request.GET.get('page', 1))

    qd = request.GET.copy()
    qd.pop('page', None)
    base_qs = qd.urlencode()

    return render(request, 'staff/academic_calendar.html', {
        'staff': current_staff,
        'rows': page_obj.object_list,
        'page_obj': page_obj,
        'overrides': all_term_entries,  # preserved for backward template/test inspection
        'total_working_days': total_working_days,
        'total_holidays': total_holidays,
        'total_day_orders': total_day_orders,
        'unsynced_holiday_count': unsynced_holiday_count,
        'available_years': available_years,
        'available_months': available_months,
        'selected_ay': selected_ay,
        'selected_term': selected_term,
        'selected_month': selected_month,
        'filter_type': filter_type,
        'search_query': search_query,
        'base_qs': base_qs,
        'default_academic_year': resolve_academic_year(),
    })


def attendance_calendar(request, subject_id):
    """Separate dedicated view for the Monthly Attendance Calendar."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    from .models import Subject, Timetable, ClassSubstitutionRequest
    from students.models import StudentAttendance
    import datetime
    import calendar
    from django.urls import reverse

    subject = get_object_or_404(Subject, id=subject_id)
    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    # Access Control
    is_substitute = ClassSubstitutionRequest.objects.filter(
        substitute=current_staff,
        subject=subject,
        status='Approved'
    ).exists()

    can_view_cal = (
        current_staff.is_staff_admin or 
        current_staff.has_role('Attendance Incharge') or 
        current_staff.has_role('Student Coordinator') or 
        subject.staff == current_staff or 
        subject.staff_batch_b == current_staff or 
        is_substitute
    )
    if not can_view_cal:
        messages.error(request, "Access Denied: You are not assigned to this subject.")
        return redirect('staffs:staff_dashboard')

    date_str = request.GET.get('date')
    if date_str:
        try:
            date_obj = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            date_obj = datetime.date.today()
    else:
        date_obj = datetime.date.today()

    cal_year = date_obj.year
    cal_month = date_obj.month
    today_date = datetime.date.today()
    now_time = datetime.datetime.now().time()
    
    cal = calendar.Calendar(firstweekday=0) # 0 = Monday
    month_days = cal.monthdatescalendar(cal_year, cal_month)
    
    PERIOD_TIMES = {
        1: ('08:30', '09:30'),
        2: ('09:30', '10:30'),
        3: ('10:40', '11:40'),
        4: ('11:40', '12:40'),
        5: ('13:30', '14:30'),
        6: ('14:30', '15:30'),
        7: ('15:30', '16:30'),
    }

    from .utils import filter_active_timetable_qs
    timetable_entries = filter_active_timetable_qs(
        Timetable.objects.filter(subject=subject),
        require_published=True,
        check_dates=False,
        check_semester_enabled=True,
    ).order_by('period')
    timetable_map = {}
    for entry in timetable_entries:
        if entry.day not in timetable_map:
            timetable_map[entry.day] = []
        timetable_map[entry.day].append(entry)

    # Precompute group start times for contiguous timetable periods
    period_group_starts = {}
    for d_name, p_list in timetable_map.items():
        sorted_p = sorted(list(set(e.period for e in p_list)))
        p_groups = []
        for p in sorted_p:
            if p_groups and p_groups[-1][-1] == p - 1:
                p_groups[-1].append(p)
            else:
                p_groups.append([p])
        for grp in p_groups:
            first_p = grp[0]
            times = PERIOD_TIMES.get(first_p, ('--', '--'))
            try:
                grp_start_t = datetime.time(int(times[0][:2]), int(times[0][3:]))
            except Exception:
                grp_start_t = None
            for p in grp:
                period_group_starts[(d_name, p)] = grp_start_t

    # Fetch all Attendance records for this month with date, time, and end_time
    attendance_records = StudentAttendance.objects.filter(
        subject=subject, 
        date__year=cal_year, 
        date__month=cal_month
    ).values('date', 'time', 'end_time').distinct()

    marked_slots_map = {}
    marked_dates = set()
    for rec in attendance_records:
        marked_dates.add(rec['date'])
        if rec['date'] not in marked_slots_map:
            marked_slots_map[rec['date']] = []
        marked_slots_map[rec['date']].append((rec['time'], rec['end_time']))

    from .utils import get_effective_day_order

    calendar_rows = []
    for week in month_days:
        week_data = []
        for day in week:
            is_current_month = (day.month == cal_month)
            day_classes = []
            day_has_unmarked = False
            day_has_marked = False
            
            eff_day_name, is_day_holiday, is_working_sat, day_override = get_effective_day_order(day)
            holiday_title = day_override.title if (day_override and day_override.title) else "Holiday"
            
            if not is_day_holiday:
                is_day_holiday = StudentAttendance.objects.filter(subject=subject, date=day, status='Holiday').exists()

            day_name = eff_day_name if (is_working_sat and eff_day_name) else day.strftime('%A')
            if day_name in timetable_map:
                day_entries = [
                    e for e in timetable_map[day_name]
                    if (e.from_date is None or e.from_date <= day) and (e.to_date is None or e.to_date >= day)
                ]
                sorted_p = sorted(list(set(e.period for e in day_entries)))
                grouped_p = []
                for p in sorted_p:
                    if grouped_p and grouped_p[-1][-1] == p - 1:
                        grouped_p[-1].append(p)
                    else:
                        grouped_p.append([p])

                for grp in grouped_p:
                    first_p = grp[0]
                    last_p = grp[-1]
                    period_display = f"P{first_p}" if len(grp) == 1 else f"P{first_p}–P{last_p}"
                    times_first = PERIOD_TIMES.get(first_p, ('--', '--'))
                    times_last = PERIOD_TIMES.get(last_p, ('--', '--'))
                    start_str = times_first[0]
                    end_str = times_last[1]

                    try:
                        start_t = datetime.time(int(start_str[:2]), int(start_str[3:]))
                        end_t   = datetime.time(int(end_str[:2]), int(end_str[3:]))
                    except Exception:
                        start_t = None
                        end_t   = None

                    grp_start_t = period_group_starts.get((day_name, first_p))
                    is_marked = False
                    slots = marked_slots_map.get(day, [])
                    for rec_t, rec_end_t in slots:
                        if rec_t is None:
                            is_marked = True
                            break
                        if start_t and rec_t == start_t:
                            is_marked = True
                            break
                        if grp_start_t and rec_t == grp_start_t:
                            is_marked = True
                            break
                        if start_t and rec_t and rec_end_t:
                            if rec_t <= start_t < rec_end_t:
                                is_marked = True
                                break

                    if is_day_holiday:
                        p_status = 'holiday'
                        p_title = f'Period {period_display}: Holiday ({holiday_title})'
                    elif is_marked:
                        p_status = 'marked'
                        p_title = f'Period {period_display}: Attendance Recorded'
                        day_has_marked = True
                    elif day < today_date or (day == today_date and end_t and now_time > end_t):
                        p_status = 'unmarked'
                        p_title = f'Period {period_display}: Class Done • Attendance Not Marked'
                        day_has_unmarked = True
                    else:
                        p_status = 'future'
                        p_title = f'Period {period_display}: Scheduled Class'

                    day_classes.append({
                        'period': first_p,
                        'period_display': period_display,
                        'start': start_str,
                        'end': end_str,
                        'status_class': p_status,
                        'status_title': p_title,
                        'url': '' if is_day_holiday else (reverse('staffs:manage_attendance', kwargs={'subject_id': subject.id}) + f"?date={day.strftime('%Y-%m-%d')}&time={start_str}&end_time={end_str}")
                    })

            # Overall day status indicator dot
            if is_day_holiday:
                status_class = "holiday"
            elif day_has_unmarked:
                status_class = "pending" # Needs attention
            elif day_has_marked:
                status_class = "recorded" # All marked
            elif day_classes:
                status_class = "future"
            else:
                status_class = "empty"

            week_data.append({
                'date': day,
                'day_num': day.day,
                'is_current_month': is_current_month,
                'is_selected': (day == date_obj),
                'is_today': (day == today_date),
                'is_holiday': is_day_holiday,
                'holiday_title': holiday_title if is_day_holiday else None,
                'classes': [] if is_day_holiday else day_classes,
                'status_class': status_class,
                'url': '' if is_day_holiday else (reverse('staffs:manage_attendance', kwargs={'subject_id': subject.id}) + f"?date={day.strftime('%Y-%m-%d')}")
            })
        calendar_rows.append(week_data)

    if cal_month == 1:
        prev_date = datetime.date(cal_year - 1, 12, 1)
    else:
        prev_date = datetime.date(cal_year, cal_month - 1, 1)

    if cal_month == 12:
        next_date = datetime.date(cal_year + 1, 1, 1)
    else:
        next_date = datetime.date(cal_year, cal_month + 1, 1)

    _, is_today_holiday, _, _ = get_effective_day_order(today_date)

    return render(request, 'staff/attendance_calendar.html', {
        'subject': subject,
        'calendar_rows': calendar_rows,
        'month_name': calendar.month_name[cal_month],
        'year': cal_year,
        'prev_month_url': f"?date={prev_date.strftime('%Y-%m-%d')}",
        'next_month_url': f"?date={next_date.strftime('%Y-%m-%d')}",
        'current_date': date_obj.strftime('%Y-%m-%d'),
        'is_today_holiday': is_today_holiday,
    })


def overall_attendance_calendar(request):
    """Monthly Overall Attendance Calendar showing all assigned subjects for the logged-in staff."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from .models import Subject, Timetable, ClassSubstitutionRequest
    from students.models import StudentAttendance
    import datetime
    import calendar
    from django.urls import reverse

    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if current_staff.has_role('Attendance Incharge') or current_staff.has_role('Student Coordinator') or current_staff.has_role('HOD') or current_staff.is_staff_admin:
        assigned_subjects = Subject.objects.all().order_by('semester', 'code')
    else:
        assigned_subjects = current_staff.get_teaching_subjects()

    selected_subject_id = request.GET.get('subject_id')
    selected_subject = None
    if selected_subject_id and selected_subject_id != 'all':
        try:
            selected_subject = Subject.objects.get(id=selected_subject_id)
            if selected_subject not in assigned_subjects and not current_staff.is_staff_admin and not current_staff.has_role('Attendance Incharge') and not current_staff.has_role('Student Coordinator'):
                selected_subject = None
        except (Subject.DoesNotExist, ValueError):
            selected_subject = None

    subjects_to_include = [selected_subject] if selected_subject else list(assigned_subjects)

    date_str = request.GET.get('date')
    if date_str:
        try:
            date_obj = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            date_obj = datetime.date.today()
    else:
        date_obj = datetime.date.today()

    cal_year = date_obj.year
    cal_month = date_obj.month
    today_date = datetime.date.today()
    now_time = datetime.datetime.now().time()

    cal = calendar.Calendar(firstweekday=0) # 0 = Monday
    month_days = cal.monthdatescalendar(cal_year, cal_month)

    PERIOD_TIMES = {
        1: ('08:30', '09:30'),
        2: ('09:30', '10:30'),
        3: ('10:40', '11:40'),
        4: ('11:40', '12:40'),
        5: ('13:30', '14:30'),
        6: ('14:30', '15:30'),
        7: ('15:30', '16:30'),
    }

    from .utils import filter_active_timetable_qs
    timetable_entries = filter_active_timetable_qs(
        Timetable.objects.filter(subject__in=subjects_to_include),
        require_published=True,
        check_dates=False,
        check_semester_enabled=True,
    ).select_related('subject').order_by('day', 'period')
    timetable_map = {}
    for entry in timetable_entries:
        if entry.day not in timetable_map:
            timetable_map[entry.day] = []
        if not any(item['period'] == entry.period and item['subject'].id == entry.subject.id and item['from_date'] == entry.from_date and item['to_date'] == entry.to_date for item in timetable_map[entry.day]):
            timetable_map[entry.day].append({
                'period': entry.period,
                'subject': entry.subject,
                'batch': entry.batch,
                'from_date': entry.from_date,
                'to_date': entry.to_date,
            })

    # Precompute group start times for contiguous timetable periods per subject
    period_group_starts = {}
    for d_name, items in timetable_map.items():
        by_subj = {}
        for item in items:
            s_id = item['subject'].id
            if s_id not in by_subj:
                by_subj[s_id] = []
            by_subj[s_id].append(item['period'])

        for s_id, p_list in by_subj.items():
            sorted_p = sorted(list(set(p_list)))
            p_groups = []
            for p in sorted_p:
                if p_groups and p_groups[-1][-1] == p - 1:
                    p_groups[-1].append(p)
                else:
                    p_groups.append([p])
            for grp in p_groups:
                first_p = grp[0]
                times = PERIOD_TIMES.get(first_p, ('--', '--'))
                try:
                    grp_start_t = datetime.time(int(times[0][:2]), int(times[0][3:]))
                except Exception:
                    grp_start_t = None
                for p in grp:
                    period_group_starts[(d_name, s_id, p)] = grp_start_t

    attendance_records = StudentAttendance.objects.filter(
        subject__in=subjects_to_include,
        date__year=cal_year,
        date__month=cal_month
    ).values('subject_id', 'date', 'time', 'end_time').distinct()

    marked_slots_map = {}
    for rec in attendance_records:
        key = (rec['subject_id'], rec['date'])
        if key not in marked_slots_map:
            marked_slots_map[key] = []
        marked_slots_map[key].append((rec['time'], rec['end_time']))

    from .utils import get_effective_day_order

    calendar_rows = []
    for week in month_days:
        week_data = []
        for day in week:
            is_current_month = (day.month == cal_month)
            day_classes = []
            day_has_unmarked = False
            day_has_marked = False

            eff_day_name, is_day_holiday, is_working_sat, day_override = get_effective_day_order(day)
            holiday_title = day_override.title if (day_override and day_override.title) else "Holiday"

            if not is_day_holiday:
                is_day_holiday = StudentAttendance.objects.filter(subject__in=subjects_to_include, date=day, status='Holiday').exists()

            day_name = eff_day_name if (is_working_sat and eff_day_name) else day.strftime('%A')
            if day_name in timetable_map:
                day_items = [
                    it for it in timetable_map[day_name]
                    if (it.get('from_date') is None or it['from_date'] <= day) and (it.get('to_date') is None or it['to_date'] >= day)
                ]
                sorted_entries = sorted(day_items, key=lambda x: x['period'])
                grouped_entries = []
                for item in sorted_entries:
                    if not grouped_entries:
                        grouped_entries.append([item])
                    else:
                        prev_group = grouped_entries[-1]
                        prev_item = prev_group[-1]
                        if (prev_item['subject'].id == item['subject'].id and 
                            prev_item.get('batch') == item.get('batch') and 
                            item['period'] == prev_item['period'] + 1):
                            prev_group.append(item)
                        else:
                            grouped_entries.append([item])

                for grp in grouped_entries:
                    first_item = grp[0]
                    last_item = grp[-1]
                    first_p = first_item['period']
                    last_p = last_item['period']
                    subj = first_item['subject']

                    period_display = f"P{first_p}" if len(grp) == 1 else f"P{first_p}–P{last_p}"
                    times_first = PERIOD_TIMES.get(first_p, ('--', '--'))
                    times_last = PERIOD_TIMES.get(last_p, ('--', '--'))
                    start_str = times_first[0]
                    end_str = times_last[1]

                    try:
                        start_t = datetime.time(int(start_str[:2]), int(start_str[3:]))
                        end_t   = datetime.time(int(end_str[:2]), int(end_str[3:]))
                    except Exception:
                        start_t = None
                        end_t   = None

                    grp_start_t = period_group_starts.get((day_name, subj.id, first_p))
                    is_marked = False
                    slots = marked_slots_map.get((subj.id, day), [])
                    for rec_t, rec_end_t in slots:
                        if rec_t is None:
                            is_marked = True
                            break
                        if start_t and rec_t == start_t:
                            is_marked = True
                            break
                        if grp_start_t and rec_t == grp_start_t:
                            is_marked = True
                            break
                        if start_t and rec_t and rec_end_t:
                            if rec_t <= start_t < rec_end_t:
                                is_marked = True
                                break

                    subj_badge = subj.code or subj.name[:6]

                    if is_day_holiday:
                        p_status = 'holiday'
                        p_title = f'Period {period_display} ({subj.name}): Holiday ({holiday_title})'
                    elif is_marked:
                        p_status = 'marked'
                        p_title = f'Period {period_display} ({subj.name}): Attendance Recorded'
                        day_has_marked = True
                    elif day < today_date or (day == today_date and end_t and now_time > end_t):
                        p_status = 'unmarked'
                        p_title = f'Period {period_display} ({subj.name}): Class Done • Attendance Not Marked'
                        day_has_unmarked = True
                    else:
                        p_status = 'future'
                        p_title = f'Period {period_display} ({subj.name}): Scheduled Class'

                    day_classes.append({
                        'period': first_p,
                        'period_display': period_display,
                        'subject_id': subj.id,
                        'subject_badge': subj_badge,
                        'subject_name': subj.name,
                        'start': start_str,
                        'end': end_str,
                        'status_class': p_status,
                        'status_title': p_title,
                        'url': reverse('staffs:manage_attendance', kwargs={'subject_id': subj.id}) + f"?date={day.strftime('%Y-%m-%d')}&time={start_str}&end_time={end_str}"
                    })

            if is_day_holiday:
                status_class = "holiday"
            elif day_has_unmarked:
                status_class = "pending"
            elif day_has_marked:
                status_class = "recorded"
            elif day_classes:
                status_class = "future"
            else:
                status_class = "empty"

            first_class_url = '' if is_day_holiday else (
                day_classes[0]['url'] if day_classes else (
                    reverse('staffs:manage_attendance', kwargs={'subject_id': subjects_to_include[0].id}) + f"?date={day.strftime('%Y-%m-%d')}"
                    if subjects_to_include else reverse('staffs:staff_dashboard')
                )
            )

            week_data.append({
                'date': day,
                'day_num': day.day,
                'is_current_month': is_current_month,
                'is_selected': (day == date_obj),
                'is_today': (day == today_date),
                'is_holiday': is_day_holiday,
                'holiday_title': holiday_title if is_day_holiday else None,
                'classes': [] if is_day_holiday else day_classes,
                'status_class': status_class,
                'url': first_class_url
            })
        calendar_rows.append(week_data)

    if cal_month == 1:
        prev_date = datetime.date(cal_year - 1, 12, 1)
    else:
        prev_date = datetime.date(cal_year, cal_month - 1, 1)

    if cal_month == 12:
        next_date = datetime.date(cal_year + 1, 1, 1)
    else:
        next_date = datetime.date(cal_year, cal_month + 1, 1)

    subj_param = f"&subject_id={selected_subject.id}" if selected_subject else "&subject_id=all"

    return render(request, 'staff/overall_attendance_calendar.html', {
        'assigned_subjects': assigned_subjects,
        'selected_subject': selected_subject,
        'calendar_rows': calendar_rows,
        'month_name': calendar.month_name[cal_month],
        'year': cal_year,
        'prev_month_url': f"?date={prev_date.strftime('%Y-%m-%d')}{subj_param}",
        'next_month_url': f"?date={next_date.strftime('%Y-%m-%d')}{subj_param}",
        'current_date': date_obj.strftime('%Y-%m-%d'),
        'is_overall': True,
    })

def attendance_report(request, subject_id):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    from .models import Subject
    from students.models import StudentAttendance, SemesterAttendanceArchive
    from django.db.models import Count, Q
    import datetime
    import calendar

    subject = get_object_or_404(Subject, id=subject_id)
    current_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    # Also allow staff who previously taught archived cohorts of this subject
    taught_archived = SemesterAttendanceArchive.objects.filter(
        Q(subject=subject) | Q(subject_code=subject.code, semester=subject.semester)
    ).filter(
        Q(course_staff=current_staff) | Q(primary_staff=current_staff)
    ).exists()

    can_view_report = (
        current_staff.is_staff_admin or
        current_staff.has_role('Attendance Incharge') or
        current_staff.has_role('Student Coordinator') or
        current_staff.has_role('HOD') or
        (current_staff.has_role('Class Incharge') and subject.semester == current_staff.assigned_semester) or
        subject.staff == current_staff or
        subject.staff_batch_b == current_staff or
        subject.assistant_staff == current_staff or
        taught_archived
    )
    if not can_view_report:
        messages.error(request, "Access Denied: You are not assigned to this subject.")
        return redirect('staffs:staff_dashboard')

    archived_years = list(
        SemesterAttendanceArchive.objects.filter(
            Q(subject=subject) | Q(subject_code=subject.code, semester=subject.semester)
        ).values_list('academic_year', flat=True).distinct().order_by('-academic_year')
    )
    archive_ay = request.GET.get('archive_ay', '').strip()

    # Filter Parameters
    start_date = request.GET.get('start_date')
    end_date = request.GET.get('end_date')
    search_query = request.GET.get('q')
    status_filter = request.GET.get('status')
    batch_filter = request.GET.get('batch', '').strip()
    export_action = request.GET.get('export')

    summary_data = []
    working_dates = []
    total_dates = 0
    total_percentage_sum = 0
    count_safe = 0
    count_warning = 0
    count_critical = 0

    if archive_ay:
        arch_qs = SemesterAttendanceArchive.objects.filter(
            Q(subject=subject) | Q(subject_code=subject.code, semester=subject.semester),
            academic_year=archive_ay,
        ).select_related('student').order_by('student_roll_number')
        if batch_filter in ['A', 'B']:
            arch_qs = arch_qs.filter(student_lab_batch=batch_filter)
        if search_query:
            arch_qs = arch_qs.filter(
                Q(student_name__icontains=search_query) | Q(student_roll_number__icontains=search_query)
            )
        arch_list = list(arch_qs)
        class_total_students = len(arch_list)
        if arch_list:
            total_dates = max(a.total_classes for a in arch_list)
        for rec in arch_list:
            pct = float(rec.attendance_percentage)
            total_percentage_sum += pct
            if pct >= 75:
                category = 'safe'
                count_safe += 1
            elif 60 <= pct < 75:
                category = 'warning'
                count_warning += 1
            else:
                category = 'critical'
                count_critical += 1

            if status_filter == 'safe' and category != 'safe':
                continue
            if status_filter == 'warning' and category != 'warning':
                continue
            if status_filter == 'critical' and category != 'critical':
                continue

            summary_data.append({
                'student': rec.student,
                'present': rec.attended_count,
                'od': rec.od_count,
                'absent': rec.absent_count,
                'total_classes': rec.total_classes,
                'percentage': round(pct, 2),
                'category': category,
                'is_archived': True,
            })
    else:
        from .utils import get_calendar_holiday_dates
        cal_holiday_dates = get_calendar_holiday_dates()

        students = Student.objects.filter(current_semester=subject.semester).order_by('roll_number')
        if batch_filter in ['A', 'B']:
            students = students.filter(lab_batch=batch_filter)

        attendance_qs = StudentAttendance.objects.filter(subject=subject).exclude(status='Holiday')
        if cal_holiday_dates:
            attendance_qs = attendance_qs.exclude(date__in=cal_holiday_dates)

        # Date Filtering
        if start_date and end_date:
            attendance_qs = attendance_qs.filter(date__range=[start_date, end_date])

        # Exclude Holidays from conducted working dates
        working_dates_qs = attendance_qs.values_list('date', flat=True).distinct().order_by('date')
        working_dates = list(working_dates_qs)
        total_dates = len(working_dates)

        # Filter Students if searching
        if search_query:
            students = students.filter(Q(student_name__icontains=search_query) | Q(roll_number__icontains=search_query))

        class_total_students = students.count()

        for student in students:
            student_attendance = attendance_qs.filter(student=student)
            present_only = student_attendance.filter(status='Present').count()
            od_count = student_attendance.filter(status='OD').count()
            present_count = present_only + od_count
            absent_count = student_attendance.filter(status='Absent').count()
            student_conducted = student_attendance.exclude(status='Holiday').count()
            denom = total_dates if total_dates >= student_conducted and total_dates > 0 else student_conducted

            percentage = (present_count / denom * 100) if denom > 0 else 0
            total_percentage_sum += percentage

            # Determine Category
            if percentage >= 75:
                category = 'safe'
                count_safe += 1
            elif 60 <= percentage < 75:
                category = 'warning'
                count_warning += 1
            else:
                category = 'critical'
                count_critical += 1

            # Filter Logic
            if status_filter == 'safe' and category != 'safe':
                continue
            if status_filter == 'warning' and category != 'warning':
                continue
            if status_filter == 'critical' and category != 'critical':
                continue

            summary_data.append({
                'student': student,
                'present': present_count,
                'od': od_count,
                'absent': absent_count,
                'total_classes': denom,
                'percentage': round(percentage, 2),
                'category': category,
                'is_archived': False,
            })

    # Calculate Class Average
    avg_attendance = (total_percentage_sum / len(summary_data)) if len(summary_data) > 0 else 0

    # EXPORT LOGIC (EXCEL WITH STATUS COLOR FORMATTING OR CSV)
    if export_action:
        from django.http import HttpResponse

        filename_base = f"Attendance_{subject.code}"
        if batch_filter in ['A', 'B']:
            filename_base += f"_Batch_{batch_filter}"
        if start_date and end_date:
            filename_base += f"_{start_date}_to_{end_date}"
        else:
            filename_base += "_Overall"

        if export_action == 'csv':
            import csv
            response = HttpResponse(content_type='text/csv')
            response['Content-Disposition'] = f'attachment; filename="{filename_base}.csv"'
            writer = csv.writer(response)
            writer.writerow(['Roll Number', 'Student Name', 'Batch', 'Conducted Sessions', 'Present', 'Absent', 'Percentage', 'Status'])

            for data in summary_data:
                status_label = "Safe"
                if data['category'] == 'warning': status_label = "Warning"
                elif data['category'] == 'critical': status_label = "Critical"
                
                writer.writerow([
                    f'="{data["student"].roll_number}"', 
                    data['student'].student_name, 
                    getattr(data['student'], 'lab_batch', '') or 'All',
                    total_dates,
                    data['present'],
                    data['absent'],
                    f"{data['percentage']}%",
                    status_label
                ])
            return response
        else:
            # Excel export with OpenPyXL formatting & Status Cell Colors
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Attendance Report"
            ws.views.sheetView[0].showGridLines = True

            # Styles
            title_font = Font(name='Segoe UI', size=14, bold=True, color='5A7D7C')
            sub_font = Font(name='Segoe UI', size=10, italic=True, color='475569')
            header_font = Font(name='Segoe UI', size=11, bold=True, color='FFFFFF')
            header_fill = PatternFill(start_color='5A7D7C', end_color='5A7D7C', fill_type='solid')

            data_font = Font(name='Segoe UI', size=10)
            roll_font = Font(name='Consolas', size=10, bold=True)

            thin_border = Border(
                left=Side(style='thin', color='E2E8F0'),
                right=Side(style='thin', color='E2E8F0'),
                top=Side(style='thin', color='E2E8F0'),
                bottom=Side(style='thin', color='E2E8F0')
            )

            # Color Fills & Fonts for Status
            fill_safe = PatternFill(start_color='DCFCE7', end_color='DCFCE7', fill_type='solid')
            font_safe = Font(name='Segoe UI', size=10, bold=True, color='166534')

            fill_warning = PatternFill(start_color='FEF3C7', end_color='FEF3C7', fill_type='solid')
            font_warning = Font(name='Segoe UI', size=10, bold=True, color='92400E')

            fill_critical = PatternFill(start_color='FEE2E2', end_color='FEE2E2', fill_type='solid')
            font_critical = Font(name='Segoe UI', size=10, bold=True, color='991B1B')

            # Title Rows
            ws.append([f"SSMS Attendance Report — {subject.name} ({subject.code})"])
            ws.cell(row=1, column=1).font = title_font

            date_range_info = f"Date Range: {start_date} to {end_date}" if (start_date and end_date) else "Date Range: Overall Semester"
            batch_info = f" | Batch: {batch_filter}" if batch_filter in ['A', 'B'] else " | Batch: Whole Class"
            ws.append([date_range_info + batch_info + f" | Conducted Sessions: {total_dates}"])
            ws.cell(row=2, column=1).font = sub_font
            ws.append([]) # Blank row

            # Header Row (Row 4)
            headers = ['Roll Number', 'Student Name', 'Lab Batch', 'Conducted Sessions', 'Present', 'Absent', 'Percentage', 'Status']
            ws.append(headers)
            for col_num, h_text in enumerate(headers, start=1):
                cell = ws.cell(row=4, column=col_num)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal='center', vertical='center')

            # Data Rows (Row 5+)
            for row_idx, data in enumerate(summary_data, start=5):
                cat = data['category']
                status_str = "Safe" if cat == 'safe' else ("Warning" if cat == 'warning' else "Critical")

                row_vals = [
                    data['student'].roll_number,
                    data['student'].student_name,
                    getattr(data['student'], 'lab_batch', '') or 'All',
                    total_dates,
                    data['present'],
                    data['absent'],
                    f"{data['percentage']}%",
                    status_str
                ]
                ws.append(row_vals)

                # Format Cells
                c_roll = ws.cell(row=row_idx, column=1)
                c_roll.font = roll_font
                c_roll.alignment = Alignment(horizontal='center', vertical='center')
                c_roll.border = thin_border

                c_name = ws.cell(row=row_idx, column=2)
                c_name.font = data_font
                c_name.alignment = Alignment(horizontal='left', vertical='center')
                c_name.border = thin_border

                c_batch = ws.cell(row=row_idx, column=3)
                c_batch.font = data_font
                c_batch.alignment = Alignment(horizontal='center', vertical='center')
                c_batch.border = thin_border

                c_cond = ws.cell(row=row_idx, column=4)
                c_cond.font = data_font
                c_cond.alignment = Alignment(horizontal='center', vertical='center')
                c_cond.border = thin_border

                c_pres = ws.cell(row=row_idx, column=5)
                c_pres.font = Font(name='Segoe UI', size=10, bold=True, color='10B981')
                c_pres.alignment = Alignment(horizontal='center', vertical='center')
                c_pres.border = thin_border

                c_abs = ws.cell(row=row_idx, column=6)
                c_abs.font = Font(name='Segoe UI', size=10, bold=True, color='EF4444')
                c_abs.alignment = Alignment(horizontal='center', vertical='center')
                c_abs.border = thin_border

                c_pct = ws.cell(row=row_idx, column=7)
                c_pct.alignment = Alignment(horizontal='right', vertical='center')
                c_pct.border = thin_border

                c_status = ws.cell(row=row_idx, column=8)
                c_status.alignment = Alignment(horizontal='center', vertical='center')
                c_status.border = thin_border

                # Apply Colored Fills & Fonts based on status category
                if cat == 'safe':
                    c_status.fill = fill_safe
                    c_status.font = font_safe
                    c_pct.font = font_safe
                elif cat == 'warning':
                    c_status.fill = fill_warning
                    c_status.font = font_warning
                    c_pct.font = font_warning
                else: # critical
                    c_status.fill = fill_critical
                    c_status.font = font_critical
                    c_pct.font = font_critical

            # Auto Column Widths
            for col in ws.columns:
                max_len = max(len(str(cell.value or '')) for cell in col)
                col_letter = get_column_letter(col[0].column)
                ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

            response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
            wb.save(response)
            return response

    from .utils import get_effective_day_order
    _, is_today_holiday, _, _ = get_effective_day_order(timezone.localtime(timezone.now()).date())

    return render(request, 'staff/attendance_report.html', {
        'subject': subject,
        'summary_data': summary_data,
        'total_working_days': total_dates,
        'working_dates': working_dates,
        'current_staff': current_staff,
        'archived_years': archived_years,
        'selected_archive_ay': archive_ay,
        'is_today_holiday': is_today_holiday,
        # Stats
        'stats': {
            'total_students': class_total_students,
            'avg_attendance': round(avg_attendance, 1),
            'safe': count_safe,
            'warning': count_warning,
            'critical': count_critical,
        },
        # Filters context to keep form filled
        'filters': {
            'start_date': start_date,
            'end_date': end_date,
            'q': search_query,
            'status': status_filter,
            'batch': batch_filter,
            'archive_ay': archive_ay,
        }
    })



def export_marks_csv(request, subject_id):
    """Exports student marks for a specific subject to CSV."""
    import csv
    from django.http import HttpResponse
    from .models import Subject
    from students.models import StudentMarks

    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    subject = get_object_or_404(Subject, id=subject_id)
    students = Student.objects.filter(current_semester=subject.semester).order_by('roll_number')

    # Prepare CSV response
    response = HttpResponse(content_type='text/csv')
    filename = f"{subject.code}_marks.csv"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    # Fetch all marks for efficiency
    marks_entries = StudentMarks.objects.filter(subject=subject) # Keep queryset for checking existence
    marks_map = {m.student.roll_number: m for m in marks_entries}

    # Determine which columns have data
    has_test1 = any(m.test1_marks is not None for m in marks_entries)
    has_test2 = any(m.test2_marks is not None for m in marks_entries)
    has_internal = any(m.internal_marks is not None for m in marks_entries)

    # Dynamic Header
    header = ['Roll Number', 'Student Name']
    if has_test1: header.append('Test 1')
    if has_test2: header.append('Test 2')
    if has_internal: header.append('Internal')
    # Removed Total as requested ("remove totals")
    
    writer = csv.writer(response)
    writer.writerow(header)

    for student in students:
        marks = marks_map.get(student.roll_number)
        
        # Last 3 digits of roll number, clean number (no quote requested: "and ` in roll no, just number is")
        roll_short = student.roll_number[-3:] if len(student.roll_number) >= 3 else student.roll_number
        if roll_short.isdigit():
             # If it's a pure number, Excel might strip leading zeros. 
             # User said "just number is", implying they don't want the quote hack. 
             # We will just write the string. Excel handles CSV digits as numbers usually (stripping 0).
             # If they want to keep 023 as 023 without quote, it's tricky in CSV for Excel.
             # But "just number is" suggests removing the quote wrapper.
             pass
        
        row = [roll_short, student.student_name]

        if has_test1:
             row.append(marks.test1_marks if marks and marks.test1_marks is not None else '')
        if has_test2:
             row.append(marks.test2_marks if marks and marks.test2_marks is not None else '')
        if has_internal:
             row.append(marks.internal_marks if marks and marks.internal_marks is not None else '')
        
        writer.writerow(row)

    return response

def staff_list(request):
    """Displays a list of staff members with search functionality."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    # Basic Check: Is this restricted to HOD? 
    # User request: "in hod dashboard i want staff directory"
    # Assuming visible to all staff (like student directory) but definitely HOD.
    # Let's verify HOD just in case, or leave it open to all staff like student list.
    # Given the prompt context "in hod dashboard", I'll make it accessible to logged in staff 
    # but primarily promoted for HOD. 
    
    query = request.GET.get('q')
    department = request.GET.get('department') # Optional filter
    
    staff_members = Staff.objects.all().order_by('name')

    if query:
        staff_members = staff_members.filter(
            Q(name__icontains=query) | 
            Q(staff_id__icontains=query) |
            Q(email__icontains=query)
        )
    
    if department:
        staff_members = staff_members.filter(department__icontains=department)

    logged_in_staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    return render(request, 'staff/stafflist.html', {
        'staff_members': staff_members,
        'query': query,
        'departments': Staff.objects.values_list('department', flat=True).distinct(),
        'logged_in_staff': logged_in_staff,
    })
def passed_out_batches(request):
    """View to list batches (Ending Years) of passed out students."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    # Simple access check: Only HOD should ideally access this, but can be open to staff
    if not staff.is_staff_admin:
         messages.error(request, "Access Restricted to HOD / Admin.")
         return redirect('staffs:staff_dashboard')

    # Get distinct ending years
    batches = Student.objects.values_list('ending_year', flat=True).distinct().order_by('-ending_year')
    # Filter out None and future years if needed, though user might want to see upcoming
    batches = [year for year in batches if year is not None]

    return render(request, 'staff/passed_out_batches.html', {'batches': batches, 'staff': staff})

def batch_students(request, year):
    """View to list students of a specific passed out batch."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    students = Student.objects.filter(ending_year=year).order_by('roll_number')
    
    return render(request, 'staff/batch_students.html', {
        'year': year, 
        'students': students, 
        'student_count': students.count(),
        'staff': staff
    })

def exam_schedule(request):
    """View to display exam schedule."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    # Get semester from GET request or default to 1
    selected_semester = request.GET.get('semester', 1)
    try:
        selected_semester = int(selected_semester)
    except ValueError:
        selected_semester = 1
        
    schedule = ExamSchedule.objects.filter(semester=selected_semester).order_by('date')
    
    return render(request, 'staff/exam_schedule.html', {
        'staff': staff,
        'schedule': schedule,
        'selected_semester': selected_semester,
        'semesters': range(1, 9)
    })

def timetable(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    if staff.is_staff_admin or staff.is_timetable_incharge:
        return hod_published_timetables(request)

    from .models import SemesterSetting
    from .utils import filter_active_timetable_qs
    disabled_sems = SemesterSetting.get_disabled_semesters()
    enabled_semesters = [s for s in range(1, 9) if s not in disabled_sems]

    sem_param = request.GET.get('semester')
    if sem_param is not None:
        try:
            selected_semester = int(sem_param)
        except ValueError:
            selected_semester = enabled_semesters[0] if enabled_semesters else 1
    else:
        selected_semester = enabled_semesters[0] if enabled_semesters else 1
        
    selected_academic_year = request.GET.get('academic_year', '2026-2027').strip()
    existing_years = list(Timetable.objects.values_list('academic_year', flat=True).distinct())
    default_years = ['2026-2027', '2025-2026', '2024-2025', '2023-2024', '2022-2023']
    available_academic_years = sorted(list(set(default_years + [y for y in existing_years if y])), reverse=True)
    if selected_academic_year not in available_academic_years:
        selected_academic_year = '2026-2027'

    semester_disabled = selected_semester in disabled_sems
    today_date = timezone.localtime(timezone.now()).date()

    # Fetch active published timetable entries for selected semester & academic year
    if semester_disabled:
        entries = Timetable.objects.none()
    else:
        entries = filter_active_timetable_qs(
            Timetable.objects.filter(academic_year=selected_academic_year, semester=selected_semester),
            target_date=today_date,
            require_published=True,
            check_dates=True,
            check_semester_enabled=True,
        ).select_related('subject', 'staff')
    has_entries = entries.exists()
    
    # Structure data for the template: { 'Day': { periods... } }
    # Or just pass entries and let template handle filtering, but structured is better
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    timetable_data = {day: [None]*7 for day in days} # 7 Periods
    
    class BatchBlock:
        def __init__(self, e1, e2):
            self.is_batch = True
            self.A = e1 if e1.batch == 'A' else e2
            self.B = e2 if e2.batch == 'B' else e1
            self.staff = None

            class DummySubj:
                id = 'BATCHED'
                subject_type = 'Lab'
                code = e1.subject.code if e1.subject and e2.subject and e1.subject.id == e2.subject.id else "LAB"
                name = e1.subject.name if e1.subject and e2.subject and e1.subject.id == e2.subject.id else "Lab Session"

            self.subject = DummySubj()
            
    for entry in entries:
        if 1 <= entry.period <= 7:
            curr = timetable_data[entry.day][entry.period-1]
            if curr is None:
                timetable_data[entry.day][entry.period-1] = entry
            elif getattr(curr, 'is_batch', False):
                # Keep the first complete batch-pair representation for this slot.
                continue
            elif curr.batch in ['A', 'B'] and entry.batch in ['A', 'B'] and curr.batch != entry.batch:
                timetable_data[entry.day][entry.period-1] = BatchBlock(curr, entry)
            elif curr.batch == 'All' and entry.batch in ['A', 'B']:
                # Prefer explicit split-batch data over an older 'All' row.
                timetable_data[entry.day][entry.period-1] = entry
            elif curr.batch in ['A', 'B'] and entry.batch == 'All':
                # Keep batch entry; it better represents LAB_SESSION slots.
                continue
            else:
                timetable_data[entry.day][entry.period-1] = entry

    # Convert to list of tuples for template iteration: [('Monday', [p1, p2...]), ...]
    timetable_rows = []
    for day in days:
        timetable_rows.append((day, timetable_data[day]))
             
    return render(request, 'staff/timetable.html', {
        'staff': staff,
        'timetable_rows': timetable_rows,
        'selected_semester': selected_semester,
        'selected_academic_year': selected_academic_year,
        'available_academic_years': available_academic_years,
        'semesters': enabled_semesters,
        'semester_disabled': semester_disabled,
        'has_entries': has_entries,
    })

def assign_lab_batches(request):
    """View to assign students to Batch A or Batch B."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    if not staff.is_staff_admin and not staff.is_timetable_incharge:
        messages.error(request, "Access Denied: Only HOD or Timetable Incharge can assign batches.")
        return redirect('staffs:staff_dashboard')

    from students.models import Student
    from django.db import transaction

    selected_semester = request.POST.get('semester') or request.GET.get('semester') or 1
    try:
        selected_semester = int(selected_semester)
    except (ValueError, TypeError):
        selected_semester = 1

    if request.method == 'POST':
        students = list(Student.objects.filter(current_semester=selected_semester).exclude(program_level='PHD'))
        rep_a_count = 0
        rep_b_count = 0
        
        for student in students:
            is_rep = request.POST.get(f'rep_{student.roll_number}') == 'true'
            batch_val = request.POST.get(f'batch_{student.roll_number}', '').strip() or None
            if is_rep:
                if batch_val == 'A':
                    rep_a_count += 1
                elif batch_val == 'B':
                    rep_b_count += 1
                else:
                    messages.error(request, f"Error: {student.student_name} ({student.roll_number}) is selected as Class Representative but is not assigned to Batch A or B.")
                    return redirect(f'/staffs/assign-batches/?semester={selected_semester}')

        if rep_a_count > 2 or rep_b_count > 2:
            messages.error(request, "Error: Batch A or B cannot have more than 2 Class Representatives.")
            return redirect(f'/staffs/assign-batches/?semester={selected_semester}')

        with transaction.atomic():
            for student in students:
                batch_val = request.POST.get(f'batch_{student.roll_number}', '').strip() or None
                is_rep = request.POST.get(f'rep_{student.roll_number}') == 'true'
                student.lab_batch = batch_val
                student.is_class_representative = is_rep
                student.save(update_fields=['lab_batch', 'is_class_representative'])

        messages.success(request, f'Lab batches & Representatives updated successfully for Semester {selected_semester}.')
        return redirect(f'/staffs/assign-batches/?semester={selected_semester}')

    students_list = Student.objects.filter(current_semester=selected_semester).exclude(program_level='PHD').order_by('roll_number')
    phd_student = Student.objects.filter(current_semester=selected_semester, program_level='PHD').first()
    batch_a_students = [s for s in students_list if s.lab_batch == 'A']
    batch_b_students = [s for s in students_list if s.lab_batch == 'B']
    unassigned_students = [s for s in students_list if not s.lab_batch]

    return render(request, 'staff/assign_batches.html', {
        'staff': staff,
        'selected_semester': selected_semester,
        'students_list': students_list,
        'students': students_list,
        'batch_a_students': batch_a_students,
        'batch_b_students': batch_b_students,
        'unassigned_students': unassigned_students,
        'phd_student': phd_student,
        'semesters': range(1, 9),
    })

SPECIAL_SLOT_SPECS = {
    'LAB_SESSION': {'name': '3-Hr Lab Session', 'type': 'Lab'},
    'LAB_SESSION_2H': {'name': '2-Hr Lab Session', 'type': 'Lab'},
    'NAAN_MUDHALVAN': {'name': 'Naan Mudhalvan Skill Course', 'type': 'Theory'},
    'PLACEMENT': {'name': 'Placement & Training', 'type': 'Theory'},
    'LIBRARY': {'name': 'Library / Self-Study', 'type': 'Theory'},
}

def get_or_create_special_subject(code, semester):
    if not code or code not in SPECIAL_SLOT_SPECS:
        return None
    spec = SPECIAL_SLOT_SPECS[code]
    from .models import Subject
    subj, _ = Subject.objects.get_or_create(
        code=code,
        semester=semester,
        defaults={
            'name': spec['name'],
            'subject_type': spec['type'],
            'credits': 2 if ('2H' in code or code in ['NAAN_MUDHALVAN', 'PLACEMENT', 'LIBRARY']) else 3
        }
    )
    return subj

def edit_timetable(request, semester):
    """View to edit weekly timetable. Restricted to HOD."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    if not staff.is_staff_admin and not staff.is_timetable_incharge:
        messages.error(request, 'Access Denied: Only HOD or Timetable Incharge can edit the timetable.')
        return redirect('staffs:timetable')
        
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    periods = range(1, 8)
    
    from .models import Subject
    # Get all subjects for this semester to populate dropdowns
    subjects = Subject.objects.filter(semester=semester)
    # Get all active staff to populate dropdowns
    all_staff = Staff.objects.filter(is_active=True).order_by('name')
    
    selected_academic_year = request.GET.get('academic_year') or request.POST.get('academic_year') or '2026-2027'
    selected_academic_year = selected_academic_year.strip()
    existing_years = list(Timetable.objects.values_list('academic_year', flat=True).distinct())
    default_years = ['2026-2027', '2025-2026', '2024-2025', '2023-2024', '2022-2023']
    available_academic_years = sorted(list(set(default_years + [y for y in existing_years if y])), reverse=True)
    if selected_academic_year not in available_academic_years:
        selected_academic_year = '2026-2027'

    # Check current batch mode
    current_batch = request.GET.get('batch', 'All')
    if request.method == 'POST':
        current_batch = request.POST.get('current_batch', 'All')
    if current_batch not in ['All', 'A', 'B']:
        current_batch = 'All'
        
    if request.method == 'POST':
        from .utils import send_staff_notification
        from django.db import transaction, IntegrityError
        VIRTUAL_SLOTS = ['LAB_SESSION', 'LAB_SESSION_2H', 'NAAN_MUDHALVAN', 'PLACEMENT', 'LIBRARY']
        MORNING_LAB_BLOCKS = [(1, 2, 3), (2, 3, 4)]
        AFTERNOON_LAB_BLOCK = (5, 6, 7)

        lab_subject_ids = set(str(sid) for sid in Subject.objects.filter(semester=semester, subject_type='Lab').values_list('id', flat=True))
        lab_subject_codes = set(Subject.objects.filter(semester=semester, subject_type='Lab').values_list('code', flat=True))

        def is_3hr_lab(val):
            if not val:
                return False
            return val == 'LAB_SESSION' or val in lab_subject_ids or val in lab_subject_codes

        def is_2hr_slot(val):
            if not val:
                return False
            return val in ['LAB_SESSION_2H', 'NAAN_MUDHALVAN', 'PLACEMENT', 'LIBRARY']

        # Pre-parse form input into a grid dictionary
        post_grid = {}
        for day in days:
            post_grid[day] = {}
            for period in periods:
                post_grid[day][period] = (request.POST.get(f'subject_{day}_{period}') or '').strip()

        # Apply 3-hour propagation for 3-hour labs
        for day in days:
            if is_3hr_lab(post_grid[day][1]):
                if not post_grid[day][2] or is_3hr_lab(post_grid[day][2]):
                    post_grid[day][2] = post_grid[day][1]
                if not post_grid[day][3] or is_3hr_lab(post_grid[day][3]):
                    post_grid[day][3] = post_grid[day][1]
            elif is_3hr_lab(post_grid[day][2]):
                if not post_grid[day][3] or is_3hr_lab(post_grid[day][3]):
                    post_grid[day][3] = post_grid[day][2]
                if not post_grid[day][4] or is_3hr_lab(post_grid[day][4]):
                    post_grid[day][4] = post_grid[day][2]

            if is_3hr_lab(post_grid[day][5]):
                if not post_grid[day][6] or is_3hr_lab(post_grid[day][6]):
                    post_grid[day][6] = post_grid[day][5]
                if not post_grid[day][7] or is_3hr_lab(post_grid[day][7]):
                    post_grid[day][7] = post_grid[day][5]

            for p in range(1, 7):
                v = post_grid[day][p]
                if is_2hr_slot(v):
                    nxt = p + 1
                    if nxt <= 7 and (not post_grid[day][nxt] or is_2hr_slot(post_grid[day][nxt])):
                        post_grid[day][nxt] = v

        def resolve_subject_obj(s_val):
            if not s_val:
                return None
            if s_val in VIRTUAL_SLOTS:
                return get_or_create_special_subject(s_val, semester)
            return Subject.objects.filter(id=s_val).first() or Subject.objects.filter(code=s_val, semester=semester).first()

        from .models import PublishedTimetableVersion, SemesterSetting
        existing_sem_qs = Timetable.objects.filter(academic_year=selected_academic_year, semester=semester)
        if existing_sem_qs.exists():
            sem_is_published = existing_sem_qs.filter(is_published=True).exists()
        else:
            sem_is_published = True

        active_ver = PublishedTimetableVersion.objects.filter(
            academic_year=selected_academic_year, semester=semester, is_active=True
        ).first()
        sem_setting = SemesterSetting.objects.filter(semester=semester).first()

        first_from = existing_sem_qs.filter(from_date__isnull=False).values_list('from_date', flat=True).first()
        first_to = existing_sem_qs.filter(to_date__isnull=False).values_list('to_date', flat=True).first()
        sem_from_date = first_from or (active_ver.from_date if active_ver else None) or (
            sem_setting.from_date if (sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == selected_academic_year)) else None
        )
        sem_to_date = first_to or (active_ver.to_date if active_ver else None) or (
            sem_setting.to_date if (sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == selected_academic_year)) else None
        )

        with transaction.atomic():
            for day in days:
                for period in periods:
                    sub_val = post_grid[day][period]
                    lab_a_val = request.POST.get(f'lab_a_{day}_{period}', '').strip()
                    lab_b_val = request.POST.get(f'lab_b_{day}_{period}', '').strip()

                    is_lab_sub_val = (sub_val in ['LAB_SESSION', 'LAB_SESSION_2H'] or sub_val in lab_subject_ids or sub_val in lab_subject_codes)
                    if is_lab_sub_val and (not lab_a_val or not lab_b_val):
                        related_periods = []
                        for block in MORNING_LAB_BLOCKS + [AFTERNOON_LAB_BLOCK]:
                            if period in block:
                                related_periods = [p for p in block if post_grid[day].get(p) == sub_val]
                                break
                        for p in related_periods:
                            if not lab_a_val:
                                lab_a_val = request.POST.get(f'lab_a_{day}_{p}', '').strip() or lab_a_val
                            if not lab_b_val:
                                lab_b_val = request.POST.get(f'lab_b_{day}_{p}', '').strip() or lab_b_val

                    entries = list(Timetable.objects.filter(academic_year=selected_academic_year, semester=semester, day=day, period=period))

                    def handle_batch_entry(batch_val, s_val):
                        batch_entry = next((e for e in entries if e.batch == batch_val), None)
                        b_subject = resolve_subject_obj(s_val)

                        if b_subject:
                            if batch_val == 'B' and b_subject.staff_batch_b:
                                b_staff = b_subject.staff_batch_b
                            else:
                                b_staff = b_subject.staff
                        else:
                            b_staff = None

                        if not b_subject:
                            if batch_entry and batch_entry.pk is not None:
                                if batch_entry.staff:
                                    send_staff_notification(batch_entry.staff, "📅 Timetable Updated", f"You have been removed from {day} Period {period}.", url="/staffs/my-timetable/")
                                batch_entry.delete()
                            return

                        if batch_entry:
                            changed = False
                            old_staff = batch_entry.staff
                            if batch_entry.subject != b_subject:
                                batch_entry.subject = b_subject
                                changed = True
                            if batch_entry.staff != b_staff:
                                batch_entry.staff = b_staff
                                changed = True
                            if sem_from_date and batch_entry.from_date != sem_from_date:
                                batch_entry.from_date = sem_from_date
                                changed = True
                            if sem_to_date and batch_entry.to_date != sem_to_date:
                                batch_entry.to_date = sem_to_date
                                changed = True
                            if batch_entry.is_published != sem_is_published:
                                batch_entry.is_published = sem_is_published
                                changed = True
                            if active_ver and batch_entry.version_id != active_ver.id:
                                batch_entry.version = active_ver
                                changed = True

                            if changed:
                                batch_entry.save()
                                if b_staff and old_staff != b_staff:
                                    send_staff_notification(b_staff, "📅 Timetable Updated", f"You've been assigned {b_subject.code} on {day} Period {period} (Batch {batch_val}).", url="/staffs/my-timetable/")
                                if old_staff and old_staff != b_staff:
                                    send_staff_notification(old_staff, "📅 Timetable Updated", f"You are no longer assigned to {day} Period {period} (Batch {batch_val}).", url="/staffs/my-timetable/")
                        else:
                            try:
                                new_entry = Timetable.objects.create(
                                    academic_year=selected_academic_year,
                                    semester=semester,
                                    day=day,
                                    period=period,
                                    subject=b_subject,
                                    staff=b_staff,
                                    batch=batch_val,
                                    is_published=sem_is_published,
                                    from_date=sem_from_date,
                                    to_date=sem_to_date,
                                    version=active_ver,
                                )
                                if b_staff:
                                    send_staff_notification(b_staff, "📅 Timetable Assigned", f"You have been assigned {b_subject.code} on {day} Period {period} (Batch {batch_val}).", url="/staffs/my-timetable/")
                            except IntegrityError:
                                pass

                    if current_batch == 'All':
                        use_split_batch = (
                            (sub_val in ['LAB_SESSION', 'LAB_SESSION_2H'] and bool(lab_a_val or lab_b_val))
                            or (is_lab_sub_val and bool(lab_a_val or lab_b_val) and (lab_a_val != lab_b_val or (lab_a_val and lab_a_val != sub_val) or (lab_b_val and lab_b_val != sub_val)))
                        )
                        if use_split_batch:
                            for entry in entries:
                                if entry.batch == 'All' and entry.pk is not None:
                                    if entry.staff:
                                        send_staff_notification(entry.staff, "📅 Timetable Updated", f"You have been removed from {day} Period {period}.", url="/staffs/my-timetable/")
                                    entry.delete()

                            handle_batch_entry('A', lab_a_val or sub_val)
                            handle_batch_entry('B', lab_b_val or sub_val)
                        else:
                            for entry in entries:
                                if entry.batch in ['A', 'B'] and entry.pk is not None:
                                    if entry.staff:
                                        send_staff_notification(entry.staff, "📅 Timetable Updated", f"You have been removed from {day} Period {period} (Batch {entry.batch}).", url="/staffs/my-timetable/")
                                    entry.delete()

                            if not sub_val:
                                for entry in entries:
                                    if entry.pk is not None:
                                        if entry.staff:
                                            send_staff_notification(entry.staff, "📅 Timetable Updated", f"You have been removed from {day} Period {period}.", url="/staffs/my-timetable/")
                                        entry.delete()
                            else:
                                handle_batch_entry('All', sub_val)
                    else:
                        if not sub_val:
                            for entry in entries:
                                if entry.batch == current_batch and entry.pk is not None:
                                    if entry.staff:
                                        send_staff_notification(entry.staff, "📅 Timetable Updated", f"You have been removed from {day} Period {period} (Batch {current_batch}).", url="/staffs/my-timetable/")
                                    entry.delete()
                        else:
                            if current_batch == 'A' and sub_val in ['LAB_SESSION', 'LAB_SESSION_2H'] and lab_a_val:
                                s_val = lab_a_val
                            elif current_batch == 'B' and sub_val in ['LAB_SESSION', 'LAB_SESSION_2H'] and lab_b_val:
                                s_val = lab_b_val
                            else:
                                s_val = sub_val

                            b_subject = resolve_subject_obj(s_val)
                            if current_batch == 'B':
                                b_staff = (b_subject.staff_batch_b or b_subject.staff) if b_subject else None
                            else:
                                b_staff = b_subject.staff if b_subject else None

                            all_entry = next((e for e in entries if e.batch == 'All'), None)
                            if all_entry:
                                other_batch = 'B' if current_batch == 'A' else 'A'
                                Timetable.objects.create(
                                    academic_year=selected_academic_year,
                                    semester=semester,
                                    day=day,
                                    period=period,
                                    subject=all_entry.subject,
                                    staff=all_entry.staff,
                                    batch=other_batch,
                                    is_published=sem_is_published,
                                    from_date=all_entry.from_date or sem_from_date,
                                    to_date=all_entry.to_date or sem_to_date,
                                    version=all_entry.version or active_ver,
                                )
                                all_entry.delete()

                            if b_subject:
                                existing_batch_qs = Timetable.objects.filter(
                                    academic_year=selected_academic_year,
                                    semester=semester,
                                    day=day,
                                    period=period,
                                    batch=current_batch,
                                )
                                existing_batch_obj = existing_batch_qs.first()
                                if existing_batch_obj:
                                    if existing_batch_qs.count() > 1:
                                        existing_batch_qs.exclude(pk=existing_batch_obj.pk).delete()
                                    existing_batch_obj.subject = b_subject
                                    existing_batch_obj.staff = b_staff
                                    existing_batch_obj.is_published = sem_is_published
                                    if sem_from_date:
                                        existing_batch_obj.from_date = sem_from_date
                                    if sem_to_date:
                                        existing_batch_obj.to_date = sem_to_date
                                    if active_ver:
                                        existing_batch_obj.version = active_ver
                                    existing_batch_obj.save()
                                else:
                                    Timetable.objects.create(
                                        academic_year=selected_academic_year,
                                        semester=semester,
                                        day=day,
                                        period=period,
                                        batch=current_batch,
                                        subject=b_subject,
                                        staff=b_staff,
                                        is_published=sem_is_published,
                                        from_date=sem_from_date,
                                        to_date=sem_to_date,
                                        version=active_ver,
                                    )
                            else:
                                Timetable.objects.filter(
                                    academic_year=selected_academic_year,
                                    semester=semester,
                                    day=day,
                                    period=period,
                                    batch=current_batch
                                ).delete()

        if request.POST.get('create_snapshot') == 'true':
            ver_label = request.POST.get('version_label', '').strip() or None
            ver_obj = create_timetable_version_snapshot(selected_academic_year, semester, staff, version_name=ver_label)
            if ver_obj:
                messages.success(request, f'Draft saved and Version Snapshot ({ver_obj.version_name}) archived to DB successfully.')
            else:
                messages.warning(request, 'Timetable saved, but no scheduled slots exist yet to create a version snapshot.')
            return redirect(f'/staffs/hod/published-timetables/?semester={semester}&academic_year={selected_academic_year}&tab=history')
        else:
            messages.success(request, f'Timetable grid for Academic Year {selected_academic_year} Semester {semester} saved to database successfully.')
        return redirect(f'/staffs/hod/published-timetables/?semester={semester}&academic_year={selected_academic_year}&tab=edit')
        
    # GET Request: Fetch timetable entries for selected semester & academic year
    entries = Timetable.objects.filter(academic_year=selected_academic_year, semester=semester).select_related('subject', 'staff')
    timetable_data = {day: [None]*7 for day in days}
    
    class BatchBlock:
        def __init__(self, e1, e2):
            self.is_batch = True
            self.A = e1 if e1.batch == 'A' else e2
            self.B = e2 if e2.batch == 'B' else e1
            self.staff = None
            class DummySubj:
                id = 'LAB_SESSION'
                subject_type = 'Lab'
                code = e1.subject.code if e1.subject and e2.subject and e1.subject.id == e2.subject.id else "LAB"
                name = e1.subject.name if e1.subject and e2.subject and e1.subject.id == e2.subject.id else "Lab Session"
            self.subject = DummySubj()

    if current_batch == 'All':
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = timetable_data[entry.day][entry.period-1]
                if curr is None:
                    timetable_data[entry.day][entry.period-1] = entry
                elif getattr(curr, 'is_batch', False):
                    continue
                elif curr.batch in ['A', 'B'] and entry.batch in ['A', 'B'] and curr.batch != entry.batch:
                    timetable_data[entry.day][entry.period-1] = BatchBlock(curr, entry)
                elif curr.batch == 'All' and entry.batch in ['A', 'B']:
                    timetable_data[entry.day][entry.period-1] = entry
                elif curr.batch in ['A', 'B'] and entry.batch == 'All':
                    continue
                else:
                    timetable_data[entry.day][entry.period-1] = entry
    else:
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = timetable_data[entry.day][entry.period-1]
                if entry.batch == current_batch:
                    timetable_data[entry.day][entry.period-1] = entry
                elif entry.batch == 'All':
                    if curr is None or curr.batch != current_batch:
                        timetable_data[entry.day][entry.period-1] = entry

    timetable_rows = []
    for day in days:
        timetable_rows.append((day, timetable_data[day]))
        
    import json as _json
    from .models import SemesterSetting
    disabled_sems = SemesterSetting.get_disabled_semesters()
    # Build faculty occupancy map for conflict detection across enabled semesters for the selected academic year
    all_academic_entries = Timetable.objects.filter(
        academic_year=selected_academic_year
    ).exclude(semester__in=disabled_sems).select_related('staff', 'subject', 'subject__staff', 'subject__staff_batch_b')

    faculty_occupancy = {}
    for entry in all_academic_entries:
        staff_ids = set()
        if entry.staff_id:
            staff_ids.add(entry.staff_id)
        if entry.subject:
            if entry.subject.staff_id:
                staff_ids.add(entry.subject.staff_id)
            if entry.subject.staff_batch_b_id:
                staff_ids.add(entry.subject.staff_batch_b_id)
                
        for sid in staff_ids:
            key = f"{entry.day}_{entry.period}_{sid}"
            if key not in faculty_occupancy:
                faculty_occupancy[key] = []
            faculty_occupancy[key].append({
                'semester': entry.semester,
                'subject_code': entry.subject.code if entry.subject else 'Class',
                'subject_name': entry.subject.name if entry.subject else '',
                'staff_name': entry.staff.name if entry.staff else (entry.subject.staff.name if entry.subject and entry.subject.staff else ''),
                'batch': entry.batch
            })

    subject_staff_map = {}
    for subj in subjects:
        target_hours = 3 if subj.subject_type == 'Lab' else getattr(subj, 'credits', 3)
        if target_hours <= 0:
            target_hours = 3 if subj.subject_type == 'Lab' else 4

        subject_staff_map[str(subj.id)] = {
            'id': subj.id,
            'code': subj.code,
            'name': subj.name,
            'type': subj.subject_type,
            'credits': getattr(subj, 'credits', 3),
            'target_hours': target_hours,
            'staff_id': subj.staff.staff_id if subj.staff else None,
            'staff': subj.staff.name if subj.staff else '—',
            'staff_b_id': subj.staff_batch_b.staff_id if subj.staff_batch_b else None,
            'staff_b': subj.staff_batch_b.name if subj.staff_batch_b else '—',
            'location': subj.get_location_display() if hasattr(subj, 'get_location_display') else ''
        }
    
    return render(request, 'staff/edit_timetable.html', {
        'staff': staff,
        'semester': semester,
        'timetable_rows': timetable_rows,
        'subjects': subjects,
        'subject_staff_map_json': _json.dumps(subject_staff_map),
        'faculty_occupancy_json': _json.dumps(faculty_occupancy),
        'current_batch': current_batch,
        'selected_academic_year': selected_academic_year,
        'available_academic_years': available_academic_years,
    })

import json as _json_module

def create_timetable_version_snapshot(academic_year, semester, staff_user, from_date_val=None, to_date_val=None, version_name_val=None, version_name=None):
    """
    Saves a published/updated timetable snapshot forever in PublishedTimetableVersion.
    """
    from .models import Timetable, PublishedTimetableVersion, SemesterSetting
    import datetime
    from django.core.serializers.json import DjangoJSONEncoder

    entries = Timetable.objects.filter(academic_year=academic_year, semester=semester, subject__isnull=False).select_related('subject', 'staff')
    if not entries.exists():
        return None

    prev_active_ver = PublishedTimetableVersion.objects.filter(
        academic_year=academic_year, semester=semester, is_active=True
    ).first()
    sem_setting = SemesterSetting.objects.filter(semester=semester).first()

    if not from_date_val:
        first_with_from = entries.filter(from_date__isnull=False).first()
        from_date_val = (
            (first_with_from.from_date if first_with_from else None)
            or (prev_active_ver.from_date if prev_active_ver else None)
            or (sem_setting.from_date if (sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == academic_year)) else None)
            or datetime.date.today()
        )
    if not to_date_val:
        first_with_to = entries.filter(to_date__isnull=False).first()
        to_date_val = (
            (first_with_to.to_date if first_with_to else None)
            or (prev_active_ver.to_date if prev_active_ver else None)
            or (sem_setting.to_date if (sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == academic_year)) else None)
            or (from_date_val + datetime.timedelta(days=150))
        )

    version_name_to_use = version_name or version_name_val
    if not version_name_to_use:
        version_count = PublishedTimetableVersion.objects.filter(academic_year=academic_year, semester=semester).count() + 1
        version_name_to_use = f"v{version_count}.0"

    version_name_final = str(version_name_to_use or "Published Version")

    snapshot_list = []
    for e in entries:
        snapshot_list.append({
            'day': e.day,
            'period': e.period,
            'batch': e.batch,
            'subject_code': e.subject.code if e.subject else '',
            'subject_name': e.subject.name if e.subject else '',
            'subject_type': e.subject.subject_type if e.subject else '',
            'staff_name': e.staff.name if e.staff else '',
            'staff_id': e.staff.staff_id if e.staff else '',
            'location_name': e.subject.get_location_display() if (e.subject and hasattr(e.subject, 'get_location_display')) else '',
            'subject': {'code': e.subject.code, 'name': e.subject.name, 'type': e.subject.subject_type} if e.subject else None,
            'staff': {'name': e.staff.name, 'staff_id': e.staff.staff_id} if e.staff else None,
        })

    json_payload = _json_module.dumps(snapshot_list, cls=DjangoJSONEncoder)

    PublishedTimetableVersion.objects.filter(academic_year=academic_year, semester=semester).update(is_active=False)
    entries.update(from_date=from_date_val, to_date=to_date_val)

    ver_obj = PublishedTimetableVersion.objects.create(
        academic_year=academic_year,
        semester=semester,
        version_name=version_name_final,
        from_date=from_date_val,
        to_date=to_date_val,
        published_by=staff_user,
        is_active=True,
        timetable_data_json=json_payload
    )
    entries.update(version=ver_obj)
    return ver_obj


def parse_snapshot_grid(snapshot_json):
    """
    Parses a snapshot JSON into 5-day x 7-period rows for template rendering, supporting split batches (A/B).
    """
    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    grid = {day: [None]*7 for day in days}
    try:
        data = _json_module.loads(snapshot_json)
        for item in data:
            d = item.get('day')
            p = item.get('period')
            if d in grid and 1 <= p <= 7:
                # Ensure 'subject' and 'staff' dict keys exist so template lookups like p_item.A.subject.code never fail
                if 'subject' not in item or not isinstance(item.get('subject'), dict):
                    scode = item.get('subject_code') or ''
                    sname = item.get('subject_name') or ''
                    item['subject'] = {'code': scode, 'name': sname, 'type': item.get('subject_type', '')} if (scode or sname) else None
                if 'staff' not in item or not isinstance(item.get('staff'), dict):
                    sname = item.get('staff_name') or ''
                    item['staff'] = {'name': sname, 'staff_id': item.get('staff_id', '')} if sname else None

                curr = grid[d][p - 1]
                batch = item.get('batch', 'All')

                if curr is None:
                    if batch in ['A', 'B']:
                        grid[d][p - 1] = {
                            'is_batch': True,
                            'A': item if batch == 'A' else None,
                            'B': item if batch == 'B' else None
                        }
                    else:
                        grid[d][p - 1] = item
                elif isinstance(curr, dict) and curr.get('is_batch'):
                    if batch == 'A':
                        curr['A'] = item
                    elif batch == 'B':
                        curr['B'] = item
                elif isinstance(curr, dict) and curr.get('batch') in ['A', 'B'] and batch in ['A', 'B'] and curr.get('batch') != batch:
                    old_item = curr
                    grid[d][p - 1] = {
                        'is_batch': True,
                        'A': old_item if old_item.get('batch') == 'A' else item,
                        'B': item if batch == 'B' else old_item
                    }
                else:
                    grid[d][p - 1] = item
    except Exception:
        pass
    return [(d, grid[d]) for d in days]


def hod_published_timetables(request):
    """
    Dedicated view for HOD & Timetable Incharges to view all saved and published timetables
    across academic years, semesters (1-8), and batches (All, Batch A, Batch B), along with assigned staff breakdowns
    and historical saved versions with effective from/to dates.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    if not staff.is_staff_admin and not staff.is_timetable_incharge:
        messages.error(request, "Access Denied: Only HOD or Timetable Incharge can view Master Published Timetables.")
        return redirect('staffs:staff_dashboard')

    import datetime
    from .models import PublishedTimetableVersion

    selected_academic_year = request.GET.get('academic_year', '2026-2027').strip()
    existing_years = list(Timetable.objects.values_list('academic_year', flat=True).distinct())
    default_years = ['2026-2027', '2025-2026', '2024-2025', '2023-2024', '2022-2023']
    available_academic_years = sorted(list(set(default_years + [y for y in existing_years if y])), reverse=True)
    if selected_academic_year not in available_academic_years:
        selected_academic_year = '2026-2027'

    selected_semester = request.GET.get('semester', 1)
    try:
        selected_semester = int(selected_semester)
        if selected_semester < 1 or selected_semester > 8:
            selected_semester = 1
    except (ValueError, TypeError):
        selected_semester = 1

    selected_batch = request.GET.get('batch', 'All')
    if selected_batch not in ['All', 'A', 'B']:
        selected_batch = 'All'

    active_tab = request.GET.get('tab', 'master')

    # Handle POST Actions (Effect Dates, Timetable Grid Save, Batch Assignment, Semester Enable/Disable)
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'set_effect_dates':
            from_date_str = (request.POST.get('from_date') or '').strip()
            to_date_str = (request.POST.get('to_date') or '').strip()
            from_date_val = None
            to_date_val = None
            if from_date_str:
                try:
                    from_date_val = datetime.datetime.strptime(from_date_str, '%Y-%m-%d').date()
                except ValueError:
                    pass
            if to_date_str:
                try:
                    to_date_val = datetime.datetime.strptime(to_date_str, '%Y-%m-%d').date()
                except ValueError:
                    pass

            if not from_date_val or not to_date_val:
                messages.error(request, "Please provide both a valid 'From Date' and 'To Date'.")
                return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&batch={selected_batch}&tab={active_tab}")

            if from_date_val > to_date_val:
                messages.error(request, "Invalid date range: 'From Date' cannot be later than 'To Date'.")
                return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&batch={selected_batch}&tab={active_tab}")

            from .models import PublishedTimetableVersion, SemesterSetting
            SemesterSetting.objects.update_or_create(
                semester=selected_semester,
                defaults={
                    'academic_year': selected_academic_year,
                    'from_date': from_date_val,
                    'to_date': to_date_val,
                    'updated_by': staff,
                }
            )
            sem_tt_qs = Timetable.objects.filter(academic_year=selected_academic_year, semester=selected_semester)
            if sem_tt_qs.exists():
                sem_tt_qs.update(from_date=from_date_val, to_date=to_date_val)
                active_vers = PublishedTimetableVersion.objects.filter(academic_year=selected_academic_year, semester=selected_semester, is_active=True)
                if active_vers.exists():
                    active_vers.update(from_date=from_date_val, to_date=to_date_val)
                else:
                    create_timetable_version_snapshot(selected_academic_year, selected_semester, staff, from_date_val=from_date_val, to_date_val=to_date_val)
                messages.success(request, f"Effective Date Range updated for Semester {selected_semester}: From {from_date_val.strftime('%d-%b-%Y')} to {to_date_val.strftime('%d-%b-%Y')}.")
            else:
                messages.success(request, f"Effective Date Range ({from_date_val.strftime('%d-%b-%Y')} to {to_date_val.strftime('%d-%b-%Y')}) saved for Semester {selected_semester} and will apply once timetable slots are added.")
            batch_qs = f"&batch={selected_batch}" if selected_batch != 'All' else ""
            return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}{batch_qs}&tab=master")

        elif action == 'toggle_semester_status':
            from .models import SemesterSetting
            from .utils import log_audit
            setting_obj, _ = SemesterSetting.objects.get_or_create(
                semester=selected_semester,
                defaults={'is_enabled': True, 'academic_year': selected_academic_year, 'updated_by': staff}
            )
            setting_obj.is_enabled = not setting_obj.is_enabled
            setting_obj.updated_by = staff
            setting_obj.save()
            state_label = "Enabled" if setting_obj.is_enabled else "Disabled"
            log_audit(
                request,
                action='TOGGLE_SEMESTER',
                actor_type='Staff',
                actor_id=staff.staff_id,
                actor_name=staff.name,
                object_type='SemesterSetting',
                object_id=f"Sem{selected_semester}",
                message=f"Semester {selected_semester} timetable visibility set to {state_label}."
            )
            if setting_obj.is_enabled:
                messages.success(request, f"Semester {selected_semester} is now Enabled. Its timetable is visible to staff and students (subject to publish status & effective dates).")
            else:
                messages.warning(request, f"Semester {selected_semester} is now Disabled. Its timetable is hidden across all staff and student portals.")
            return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&batch={selected_batch}&tab={active_tab}")

        elif action == 'assign_batches':
            from students.models import Student
            from django.db import transaction
            
            students = list(Student.objects.filter(current_semester=selected_semester).exclude(program_level='PHD'))
            rep_a_count = 0
            rep_b_count = 0
            
            for student in students:
                is_rep = request.POST.get(f'rep_{student.roll_number}') == 'true'
                batch_val = request.POST.get(f'batch_{student.roll_number}', '').strip() or None
                if is_rep:
                    if batch_val == 'A':
                        rep_a_count += 1
                    elif batch_val == 'B':
                        rep_b_count += 1
                    else:
                        messages.error(request, f"Error: {student.student_name} ({student.roll_number}) is selected as Class Representative but is not assigned to Batch A or B.")
                        return redirect(f'/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=batches')

            if rep_a_count > 2 or rep_b_count > 2:
                messages.error(request, "Error: Batch A or B cannot have more than 2 Class Representatives.")
                return redirect(f'/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=batches')

            with transaction.atomic():
                for student in students:
                    batch_val = request.POST.get(f'batch_{student.roll_number}', '').strip() or None
                    is_rep = request.POST.get(f'rep_{student.roll_number}') == 'true'
                    student.lab_batch = batch_val
                    student.is_class_representative = is_rep
                    student.save(update_fields=['lab_batch', 'is_class_representative'])

            messages.success(request, f'Lab batches & Representatives updated successfully for Semester {selected_semester}.')
            return redirect(f'/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=batches')

        elif action == 'update_class_incharges':
            with transaction.atomic():
                # Clear existing Class Incharge assigned_semester for this semester
                existing_cis = list(Staff.objects.filter(assigned_semester=selected_semester))
                for ci in existing_cis:
                    roles = ci.get_roles_list()
                    if 'Class Incharge' in roles:
                        roles.remove('Class Incharge')
                    if ci.role == 'Class Incharge':
                        ci.role = roles[0] if roles else 'Course Incharge'
                        ci.secondary_roles = ", ".join(roles[1:])
                    else:
                        ci.secondary_roles = ", ".join(roles)
                    ci.assigned_semester = None
                    ci.assigned_batch = 'All'
                    ci.save()

                staff_a_id = request.POST.get('ic_batch_a')
                staff_b_id = request.POST.get('ic_batch_b')

                if staff_a_id:
                    s_a = Staff.objects.filter(staff_id=staff_a_id).first()
                    if s_a:
                        roles = s_a.get_roles_list()
                        if 'Class Incharge' not in roles:
                            roles.append('Class Incharge')
                        if s_a.role != 'Class Incharge':
                            if not s_a.secondary_roles:
                                s_a.secondary_roles = 'Class Incharge'
                            elif 'Class Incharge' not in s_a.secondary_roles:
                                s_a.secondary_roles += ', Class Incharge'
                        s_a.assigned_semester = selected_semester
                        s_a.assigned_batch = 'A'
                        s_a.save()

                if staff_b_id:
                    s_b = Staff.objects.filter(staff_id=staff_b_id).first()
                    if s_b:
                        roles = s_b.get_roles_list()
                        if 'Class Incharge' not in roles:
                            roles.append('Class Incharge')
                        if s_b.role != 'Class Incharge':
                            if not s_b.secondary_roles:
                                s_b.secondary_roles = 'Class Incharge'
                            elif 'Class Incharge' not in s_b.secondary_roles:
                                s_b.secondary_roles += ', Class Incharge'
                        s_b.assigned_semester = selected_semester
                        s_b.assigned_batch = 'B'
                        s_b.save()

                messages.success(request, f"Class Incharges updated successfully for Semester {selected_semester} (Batch A & Batch B).")
                return redirect(f'/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=batches')

        elif action == 'create_version_snapshot':
            ver_label = request.POST.get('version_label', '').strip() or None
            ver_obj = create_timetable_version_snapshot(selected_academic_year, selected_semester, staff, version_name=ver_label)
            if ver_obj:
                messages.success(request, f"Timetable version '{ver_obj.version_name}' saved to history successfully.")
            else:
                messages.error(request, "Cannot save version: No timetable entries exist for this semester.")
            return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=history")

        elif action == 'delete_version_snapshot':
            version_id = request.POST.get('version_id')
            from .models import PublishedTimetableVersion
            ver_to_del = PublishedTimetableVersion.objects.filter(id=version_id, academic_year=selected_academic_year, semester=selected_semester).first()
            if ver_to_del:
                vname = ver_to_del.version_name
                ver_to_del.delete()
                messages.success(request, f"Version '{vname}' deleted from history.")
            return redirect(f"/staffs/hod/published-timetables/?academic_year={selected_academic_year}&semester={selected_semester}&tab=history")

    # Semester Summary Cards for selected academic year (Sem 1 to 8)
    from .models import SemesterSetting
    from .utils import auto_unpublish_expired_timetables
    today_date_val = timezone.localtime(timezone.now()).date()
    auto_unpublish_expired_timetables(today_date_val)
    disabled_sems = SemesterSetting.get_disabled_semesters()
    semesters_summary = []
    for sem in range(1, 9):
        sem_entries = Timetable.objects.filter(academic_year=selected_academic_year, semester=sem)
        total_slots = sem_entries.count()
        is_pub = sem_entries.filter(is_published=True).exists() if total_slots > 0 else False
        assigned_faculty_count = sem_entries.filter(staff__isnull=False).values('staff').distinct().count()
        subject_count = Subject.objects.filter(semester=sem).count()
        
        semesters_summary.append({
            'semester': sem,
            'total_slots': total_slots,
            'is_published': is_pub,
            'is_enabled': (sem not in disabled_sems),
            'assigned_faculty_count': assigned_faculty_count,
            'subject_count': subject_count,
            'is_selected': (sem == selected_semester)
        })

    # Fetch entries for selected academic year and semester
    entries = Timetable.objects.filter(academic_year=selected_academic_year, semester=selected_semester).select_related('subject', 'staff')
    semester_is_published = entries.filter(is_published=True).exists() if entries.exists() else False
    semester_is_enabled = (selected_semester not in disabled_sems)

    # Fetch previous timetable versions saved forever
    previous_versions_qs = PublishedTimetableVersion.objects.filter(
        academic_year=selected_academic_year,
        semester=selected_semester
    ).select_related('published_by').order_by('-published_at')

    previous_timetable_versions = []
    for ver in previous_versions_qs:
        ver.grid_rows = parse_snapshot_grid(ver.timetable_data_json)
        previous_timetable_versions.append(ver)

    active_ver = previous_versions_qs.filter(is_active=True).first() or previous_versions_qs.first()
    entry_with_from = entries.filter(from_date__isnull=False).first()
    entry_with_to = entries.filter(to_date__isnull=False).first()
    sem_setting = SemesterSetting.objects.filter(semester=selected_semester).first()
    sem_setting_matches_ay = bool(sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == selected_academic_year))

    current_from_date = (
        (active_ver.from_date if active_ver else None)
        or (entry_with_from.from_date if entry_with_from else None)
        or (sem_setting.from_date if sem_setting_matches_ay else None)
        or datetime.date.today()
    )
    stored_to_date = (
        (active_ver.to_date if active_ver else None)
        or (entry_with_to.to_date if entry_with_to else None)
        or (sem_setting.to_date if sem_setting_matches_ay else None)
    )
    current_to_date = stored_to_date or (current_from_date + datetime.timedelta(days=150))
    semester_is_expired = bool(stored_to_date and stored_to_date < today_date_val and entries.exists())

    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']
    timetable_data = {day: [None]*7 for day in days}

    class BatchBlock:
        def __init__(self, e1, e2, slot_code='LAB_SESSION'):
            self.is_batch = True
            self.A = e1 if e1.batch == 'A' else e2
            self.B = e2 if e2.batch == 'B' else e1
            self.staff = None
            class DummySubj:
                id = slot_code
                subject_type = 'Lab'
                code = slot_code
                name = e1.subject.name if e1.subject and e2.subject and e1.subject.id == e2.subject.id else "Lab Session"
            self.subject = DummySubj()

    if selected_batch == 'All':
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = timetable_data[entry.day][entry.period-1]
                if curr is None:
                    timetable_data[entry.day][entry.period-1] = entry
                elif getattr(curr, 'is_batch', False):
                    continue
                elif curr.batch in ['A', 'B'] and entry.batch in ['A', 'B'] and curr.batch != entry.batch:
                    timetable_data[entry.day][entry.period-1] = BatchBlock(curr, entry)
                elif curr.batch == 'All' and entry.batch in ['A', 'B']:
                    timetable_data[entry.day][entry.period-1] = entry
                elif curr.batch in ['A', 'B'] and entry.batch == 'All':
                    continue
                else:
                    timetable_data[entry.day][entry.period-1] = entry
    else:
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = timetable_data[entry.day][entry.period-1]
                if entry.batch == selected_batch:
                    timetable_data[entry.day][entry.period-1] = entry
                elif entry.batch == 'All':
                    if curr is None or curr.batch != selected_batch:
                        timetable_data[entry.day][entry.period-1] = entry

    def build_row_cells(periods):
        period_to_col = {0: 0, 1: 1, 2: 3, 3: 4, 4: 6, 5: 7, 6: 8}
        col_to_period = {v: k for k, v in period_to_col.items()}
        break_cols = {2: 'TEA', 5: 'LUNCH'}
        total_cols = 9

        cells = []
        for col in range(total_cols):
            if col in break_cols:
                cells.append({'type': 'break', 'label': break_cols[col], 'skip': False})
            else:
                p_idx = col_to_period[col]
                cells.append({'type': 'period', 'entry': periods[p_idx], 'colspan': 1, 'skip': False})

        i = 0
        while i < total_cols:
            if cells[i].get('type') == 'period' and not cells[i].get('skip'):
                entry = cells[i]['entry']
                if entry and getattr(entry, 'subject', None):
                    j = i + 1
                    span = 1
                    while j < total_cols:
                        c = cells[j]
                        if c['type'] == 'break':
                            if j + 1 < total_cols and cells[j+1].get('type') == 'period':
                                next_e = cells[j+1]['entry']
                                if next_e and getattr(next_e, 'subject', None) and getattr(next_e.subject, 'id', None) == getattr(entry.subject, 'id', None):
                                    c['skip'] = True
                                    cells[j+1]['skip'] = True
                                    span += 2
                                    j += 2
                                    continue
                            break
                        elif c['type'] == 'period':
                            next_e = c['entry']
                            if next_e and getattr(next_e, 'subject', None) and getattr(next_e.subject, 'id', None) == getattr(entry.subject, 'id', None):
                                c['skip'] = True
                                span += 1
                                j += 1
                                continue
                            break
                        j += 1
                    cells[i]['colspan'] = span
            i += 1
        return cells

    timetable_rows = [(day, build_row_cells(timetable_data[day])) for day in days]

    # Build Course & Assigned Staff Allocation List for this semester
    subjects = Subject.objects.filter(semester=selected_semester).select_related('staff')
    subject_allocation_list = []
    
    for subj in subjects:
        subj_entries = entries.filter(subject=subj)
        periods_count = subj_entries.count()
        
        assigned_staff_set = set()
        if subj.staff:
            assigned_staff_set.add(subj.staff)
        for e in subj_entries:
            if e.staff:
                assigned_staff_set.add(e.staff)
                
        schedule_details = []
        for e in subj_entries.order_by('day', 'period'):
            schedule_details.append(f"{e.day[:3]} P{e.period} ({e.batch})")
            
        subject_allocation_list.append({
            'subject': subj,
            'assigned_staff_list': list(assigned_staff_set),
            'primary_staff': subj.staff,
            'periods_count': periods_count,
            'schedule_summary': ", ".join(schedule_details) if schedule_details else "Not Scheduled",
            'is_assigned': len(assigned_staff_set) > 0
        })

    # Build context for Tab 2: Interactive Editor
    subjects_list = list(Subject.objects.filter(semester=selected_semester).order_by('code'))
    all_staff = Staff.objects.filter(is_active=True).order_by('name')

    # Build faculty occupancy map for conflict detection across enabled semesters for the selected academic year
    all_academic_entries = Timetable.objects.filter(
        academic_year=selected_academic_year
    ).exclude(semester__in=disabled_sems).select_related('staff', 'subject', 'subject__staff', 'subject__staff_batch_b')

    faculty_occupancy = {}
    for entry in all_academic_entries:
        staff_ids = set()
        if entry.staff_id:
            staff_ids.add(entry.staff_id)
        if entry.subject:
            if entry.subject.staff_id:
                staff_ids.add(entry.subject.staff_id)
            if entry.subject.staff_batch_b_id:
                staff_ids.add(entry.subject.staff_batch_b_id)
                
        for sid in staff_ids:
            key = f"{entry.day}_{entry.period}_{sid}"
            if key not in faculty_occupancy:
                faculty_occupancy[key] = []
            faculty_occupancy[key].append({
                'semester': entry.semester,
                'subject_code': entry.subject.code if entry.subject else 'Class',
                'subject_name': entry.subject.name if entry.subject else '',
                'staff_name': entry.staff.name if entry.staff else (entry.subject.staff.name if entry.subject and entry.subject.staff else ''),
                'batch': entry.batch
            })

    subject_staff_map = {}
    for subj in subjects_list:
        target_hours = 3 if subj.subject_type == 'Lab' else getattr(subj, 'credits', 3)
        if target_hours <= 0:
            target_hours = 3 if subj.subject_type == 'Lab' else 4

        subject_staff_map[str(subj.id)] = {
            'id': subj.id,
            'code': subj.code,
            'name': subj.name,
            'type': subj.subject_type,
            'credits': getattr(subj, 'credits', 3),
            'target_hours': target_hours,
            'staff_id': subj.staff.staff_id if subj.staff else None,
            'staff': subj.staff.name if subj.staff else '—',
            'staff_b_id': subj.staff_batch_b.staff_id if subj.staff_batch_b else None,
            'staff_b': subj.staff_batch_b.name if subj.staff_batch_b else '—',
            'location': subj.get_location_display() if hasattr(subj, 'get_location_display') else ''
        }
        subject_staff_map[subj.code] = subject_staff_map[str(subj.id)]

    edit_timetable_data = {day: [None]*7 for day in days}
    if selected_batch == 'All':
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = edit_timetable_data[entry.day][entry.period-1]
                if curr is None:
                    edit_timetable_data[entry.day][entry.period-1] = entry
                elif getattr(curr, 'is_batch', False):
                    continue
                elif curr.batch in ['A', 'B'] and entry.batch in ['A', 'B'] and curr.batch != entry.batch:
                    edit_timetable_data[entry.day][entry.period-1] = BatchBlock(curr, entry)
                elif curr.batch == 'All' and entry.batch in ['A', 'B']:
                    edit_timetable_data[entry.day][entry.period-1] = entry
                elif curr.batch in ['A', 'B'] and entry.batch == 'All':
                    continue
                else:
                    edit_timetable_data[entry.day][entry.period-1] = entry
    else:
        for entry in entries:
            if 1 <= entry.period <= 7:
                curr = edit_timetable_data[entry.day][entry.period-1]
                if entry.batch == selected_batch:
                    edit_timetable_data[entry.day][entry.period-1] = entry
                elif entry.batch == 'All':
                    if curr is None or curr.batch != selected_batch:
                        edit_timetable_data[entry.day][entry.period-1] = entry

    if selected_batch == 'All':
        for d in days:
            idx = 0
            while idx < 7:
                cell = edit_timetable_data[d][idx]
                if getattr(cell, 'is_batch', False):
                    run_end = idx + 1
                    while run_end < 7 and getattr(edit_timetable_data[d][run_end], 'is_batch', False):
                        run_end += 1
                    run_len = run_end - idx
                    slot_code = 'LAB_SESSION_2H' if run_len == 2 else 'LAB_SESSION'
                    for k in range(idx, run_end):
                        edit_timetable_data[d][k].subject.id = slot_code
                        edit_timetable_data[d][k].subject.code = slot_code
                    idx = run_end
                else:
                    idx += 1

    edit_timetable_rows = [(day, edit_timetable_data[day]) for day in days]

    # Build context for Tab 3: Lab Batch Assignments
    from students.models import Student
    students_list = Student.objects.filter(current_semester=selected_semester).exclude(program_level='PHD').order_by('roll_number')
    batch_a_students = [s for s in students_list if s.lab_batch == 'A']
    batch_b_students = [s for s in students_list if s.lab_batch == 'B']
    unassigned_students = [s for s in students_list if not s.lab_batch]
    ci_batch_a = Staff.objects.filter(assigned_semester=selected_semester, assigned_batch='A').filter(Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')).first()
    ci_batch_b = Staff.objects.filter(assigned_semester=selected_semester, assigned_batch='B').filter(Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')).first()
    ci_whole = Staff.objects.filter(assigned_semester=selected_semester).filter(Q(assigned_batch='All') | Q(assigned_batch__isnull=True) | Q(assigned_batch='')).filter(Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')).first()

    return render(request, 'staff/hod_published_timetables.html', {
        'staff': staff,
        'selected_semester': selected_semester,
        'selected_batch': selected_batch,
        'selected_academic_year': selected_academic_year,
        'available_academic_years': available_academic_years,
        'semesters_summary': semesters_summary,
        'timetable_rows': timetable_rows,
        'semester_is_published': semester_is_published,
        'semester_is_enabled': semester_is_enabled,
        'semester_is_expired': semester_is_expired,
        'stored_to_date': stored_to_date,
        'subject_allocation_list': subject_allocation_list,
        'total_entries_count': entries.count(),
        'semesters': range(1, 9),
        'previous_timetable_versions': previous_timetable_versions,
        'current_from_date': current_from_date,
        'current_to_date': current_to_date,
        'active_tab': active_tab,
        'subjects_list': subjects_list,
        'all_staff': all_staff,
        'subject_staff_map_json': _json_module.dumps(subject_staff_map),
        'faculty_occupancy_json': _json_module.dumps(faculty_occupancy),
        'edit_timetable_rows': edit_timetable_rows,
        'students_list': students_list,
        'batch_a_students': batch_a_students,
        'batch_b_students': batch_b_students,
        'unassigned_students': unassigned_students,
        'ci_batch_a': ci_batch_a,
        'ci_batch_b': ci_batch_b,
        'ci_whole': ci_whole,
    })

def toggle_publish_timetable(request, semester):
    """View to publish or unpublish all timetable slots for a semester in a specific academic year. Restricted to HOD / Timetable Incharge."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    if not staff.is_staff_admin and not staff.is_timetable_incharge:
        messages.error(request, "Access Denied: Only HOD or Timetable Incharge can publish/unpublish timetables.")
        return redirect('staffs:staff_dashboard')
        
    academic_year = request.GET.get('academic_year', '2026-2027').strip()
    entries = Timetable.objects.filter(academic_year=academic_year, semester=semester)
    if not entries.exists():
        messages.error(request, f"No timetable entries found for Academic Year {academic_year} Semester {semester} to publish.")
        return redirect(f'/staffs/hod/published-timetables/?academic_year={academic_year}&semester={semester}')
        
    currently_published = entries.filter(is_published=True).exists()
    new_state = not currently_published

    if new_state:
        from .models import PublishedTimetableVersion, SemesterSetting
        today_date_val = timezone.localtime(timezone.now()).date()
        active_ver = PublishedTimetableVersion.objects.filter(academic_year=academic_year, semester=semester, is_active=True).first()
        latest_ver = active_ver or PublishedTimetableVersion.objects.filter(academic_year=academic_year, semester=semester).first()
        entry_to = entries.filter(to_date__isnull=False).values_list('to_date', flat=True).first()
        sem_setting = SemesterSetting.objects.filter(semester=semester).first()
        effective_to = (
            entry_to
            or (latest_ver.to_date if latest_ver else None)
            or (sem_setting.to_date if (sem_setting and (not sem_setting.academic_year or sem_setting.academic_year == academic_year)) else None)
        )
        if effective_to and effective_to < today_date_val:
            messages.error(
                request,
                f"Cannot publish Semester {semester}: Effective To Date ({effective_to.strftime('%d-%b-%Y')}) has already passed. Update the Effective Dates first."
            )
            return redirect(f'/staffs/hod/published-timetables/?academic_year={academic_year}&semester={semester}')

    entries.update(is_published=new_state)
    
    if new_state:
        # Create published snapshot saved forever
        create_timetable_version_snapshot(
            academic_year=academic_year,
            semester=semester,
            staff_user=staff,
            version_name=f"Published Master Timetable (Sem {semester})"
        )

    state_str = "Published & Saved Forever" if new_state else "Unpublished (Draft)"
    messages.success(request, f"Timetable for Academic Year {academic_year} Semester {semester} is now {state_str}.")
    
    next_url = request.META.get('HTTP_REFERER') or f'/staffs/hod/published-timetables/?academic_year={academic_year}&semester={semester}'
    return redirect(next_url)

def my_timetable(request):
    """
    Displays only the timetable periods assigned to the currently logged-in staff.
    Each entry is annotated with is_mine=True so the template can highlight them.
    Includes explicit Batch information (e.g. Batch A, Batch B).
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    import datetime
    from django.db.models import Q

    staff = Staff.objects.get(staff_id=request.session['staff_id'])

    # Auto-sync subject.lab for subjects matching Lab names/short_names
    for lab_obj in Lab.objects.all():
        Subject.objects.filter(
            Q(lab__isnull=True),
            Q(location_name__iexact=lab_obj.name) | Q(location_name__iexact=lab_obj.short_name)
        ).update(lab=lab_obj)

    asst_labs = Lab.objects.filter(Q(assistant_staff=staff) | Q(staff=staff))
    asst_lab_ids = list(asst_labs.values_list('id', flat=True))
    asst_lab_names = list(asst_labs.values_list('name', flat=True))
    asst_lab_short_names = list(asst_labs.values_list('short_name', flat=True))
    all_asst_names = [n for n in (asst_lab_names + asst_lab_short_names) if n]

    from .utils import filter_active_timetable_qs
    today_date_val = timezone.localtime(timezone.now()).date()

    # Fetch active published entries assigned to this staff member directly, via subject, or as Lab Assistant
    entries = list(filter_active_timetable_qs(
        Timetable.objects.filter(
            Q(staff=staff) | 
            Q(subject__staff=staff) | 
            Q(subject__staff_batch_b=staff) | 
            Q(subject__subject_type='Lab', subject__assistant_staff=staff) |
            Q(subject__subject_type='Lab', subject__assistant_staff_batch_b=staff) |
            Q(subject__subject_type='Lab', subject__lab__assistant_staff=staff) |
            Q(subject__subject_type='Lab', subject__lab_id__in=asst_lab_ids) |
            Q(subject__subject_type='Lab', subject__location_name__in=all_asst_names)
        ),
        target_date=today_date_val,
        require_published=True,
        check_dates=True,
        check_semester_enabled=True,
    ).select_related('subject', 'subject__staff', 'subject__staff_batch_b', 'subject__assistant_staff', 'subject__assistant_staff_batch_b', 'subject__lab', 'subject__lab__assistant_staff').distinct())

    days = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']

    # Build a grid: day → list of 7 slots (None or entry)
    timetable_data = {day: [None] * 7 for day in days}

    for entry in entries:
        if 1 <= entry.period <= 7:
            # Annotate entry so template can colour it
            entry.is_mine = True
            
            is_asst = False
            if entry.subject and entry.subject.subject_type == 'Lab':
                entry_batch = getattr(entry, 'batch', 'All')
                is_a_asst = (entry.subject.assistant_staff == staff)
                is_b_asst = (entry.subject.assistant_staff_batch_b == staff)
                is_lab_asst = (entry.subject.lab and entry.subject.lab.assistant_staff == staff)
                is_ic = (entry.staff == staff or entry.subject.staff == staff or entry.subject.staff_batch_b == staff)

                if not is_ic:
                    if entry_batch == 'A' and is_a_asst:
                        is_asst = True
                    elif entry_batch == 'B' and is_b_asst:
                        is_asst = True
                    elif entry_batch in ['All', 'Both', None, ''] and (is_a_asst or is_b_asst or is_lab_asst):
                        is_asst = True
                    elif is_a_asst or is_b_asst or is_lab_asst:
                        is_asst = True

            entry.is_assistant_only = is_asst
            
            # Determine batch / role display label
            if is_asst:
                if entry.subject and entry.subject.assistant_staff == staff and entry.subject.assistant_staff_batch_b and entry.subject.assistant_staff_batch_b != staff:
                    entry.batch_display = "Lab Asst (A)"
                elif entry.subject and entry.subject.assistant_staff_batch_b == staff and entry.subject.assistant_staff and entry.subject.assistant_staff != staff:
                    entry.batch_display = "Lab Asst (B)"
                else:
                    entry.batch_display = "Lab Assistant"
            elif entry.batch and entry.batch != 'All':
                entry.batch_display = f"{entry.batch} Batch"
            elif entry.subject and entry.subject.staff_batch_b == staff and entry.subject.staff != staff:
                entry.batch_display = "B Batch"
            elif entry.subject and entry.subject.staff == staff and entry.subject.staff_batch_b and entry.subject.staff_batch_b != staff:
                entry.batch_display = "A Batch"
            elif entry.subject and entry.subject.assigned_batch in ['A', 'B']:
                entry.batch_display = f"{entry.subject.assigned_batch} Batch"
            else:
                entry.batch_display = ""
                
            timetable_data[entry.day][entry.period - 1] = entry

    # Ensure 3-hour (multi-period) labs share the same color theme on each day
    for day in days:
        day_entries = [e for e in timetable_data[day] if e is not None]
        lab_subject_min_period = {}
        for e in day_entries:
            if e.subject and e.subject.subject_type == 'Lab':
                sub_id = e.subject.id
                if sub_id not in lab_subject_min_period:
                    lab_subject_min_period[sub_id] = e.period
                else:
                    lab_subject_min_period[sub_id] = min(lab_subject_min_period[sub_id], e.period)

        for e in day_entries:
            if e.subject and e.subject.subject_type == 'Lab' and e.subject.id in lab_subject_min_period:
                min_p = lab_subject_min_period[e.subject.id]
                e.slot_class = f"period-slot-{min_p}"
            else:
                e.slot_class = f"period-slot-{e.period}"

    timetable_rows = [(day, timetable_data[day]) for day in days]

    today_name = datetime.date.today().strftime('%A')  # e.g. "Monday"
    has_entries = bool(entries)

    return render(request, 'staff/my_timetable.html', {
        'staff': staff,
        'timetable_rows': timetable_rows,
        'today_name': today_name,
        'has_entries': has_entries,
    })


def risk_students(request):
    """
    Dedicated view to display students at risk (Low Attendance / Low Marks).
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    # Imports
    from .utils import get_risk_metrics
    from .models import Subject
    from django.db.models import Q
    
    risk_insights = []
    subjects_to_analyze = []

    if staff.is_staff_admin:
        # HOD sees all subjects
        subjects_to_analyze = Subject.objects.all().order_by('semester', 'code')
    
    elif staff.role == 'Class Incharge' and staff.assigned_semester:
        # Class Incharge sees subjects they teach + ALL subjects in their assigned semester
        subjects_to_analyze = Subject.objects.filter(
            Q(staff=staff) | Q(staff_batch_b=staff) | Q(semester=staff.assigned_semester)
        ).distinct().order_by('semester', 'code')
        
    else:
        # Regular Staff / Course Incharge
        subjects_to_analyze = staff.get_teaching_subjects().order_by('semester', 'code')

    # Process Risk Metrics
    for subject in subjects_to_analyze:
        risks = get_risk_metrics(subject)
        if risks:
            risk_insights.append({
                'subject': subject,
                'students': risks
            })
            
    return render(request, 'staff/risk_students.html', {
        'staff': staff,
        'risk_insights': risk_insights
    })

def export_risk_list(request, subject_id):
    """
    Exports the list of risk students for a specific subject to CSV.
    """
    import csv
    from django.http import HttpResponse
    from .models import Subject
    from .utils import get_risk_metrics

    # Check Login
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    subject = get_object_or_404(Subject, id=subject_id)

    # Access Control Check (Basic) - Reusing logic:
    # HOD can access all. Staff can access if assigned.
    # We can be slightly lenient or strict. Optimally, check usage.
    # Allowing if staff is HOD OR if subject is in staff.subjects.all()
    # (Or if Class Incharge and subject in semester... simpler to stick to "can view risk page logic")
    
    can_access = False
    if staff.is_staff_admin:
        can_access = True
    elif staff.role == 'Class Incharge' and staff.assigned_semester:
        # Allow if subject is in their assigned semester OR if they teach it
        if subject.semester == staff.assigned_semester or subject in staff.get_teaching_subjects():
            can_access = True
    else:
        if subject in staff.get_teaching_subjects():
            can_access = True
            
    # If HOD, access is True. If strict access needed:
    if not can_access and not staff.is_staff_admin:
         messages.error(request, "Access Denied.")
         return redirect('staffs:risk_students')

    # Get Data
    risks = get_risk_metrics(subject)
    
    # Prepare CSV
    filename = f"Risk_Report_{subject.code}_Sem{subject.semester}.csv"
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    writer = csv.writer(response)
    # Context Header
    writer.writerow([f"Subject: {subject.name} ({subject.code})", f"Semester: {subject.semester}"])
    writer.writerow([]) # Blank line
    
    # Table Header
    writer.writerow(['Roll Number', 'Student Name', 'Attendance %', 'Internal Marks', 'Risk Factors'])
    
    for student_data in risks:
        # Data structure from get_risk_metrics: 
        # {'name': ..., 'roll_number': ..., 'attendance_percentage': ..., 'internal_marks': ..., 'risk_factors': [...]}
        
        row = [
            student_data['roll_number'],
            f"{student_data['name']} (Sem {student_data['current_semester']})",
            f"{student_data['attendance_percentage']}%",
            student_data['internal_marks'],
            ", ".join(student_data['risk_factors'])
        ]
        writer.writerow(row)
        
    return response


def view_leave_requests(request):
    """View to list pending leave requests."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    from students.models import LeaveRequest
    
    # Filter requests based on role
    if staff.has_role('Class Incharge') and staff.assigned_semester:
        # Class Incharge sees 'Pending Class Incharge' for their semester/batch
        leave_qs = LeaveRequest.objects.filter(
            status='Pending Class Incharge',
            student__current_semester=staff.assigned_semester
        )
        if staff.assigned_batch in ['A', 'B']:
            leave_qs = leave_qs.filter(student__lab_batch=staff.assigned_batch)
        leave_requests = leave_qs.order_by('created_at')
    elif staff.is_staff_admin:
        # HOD sees 'Pending HOD' (approved by Class Incharge)
        leave_requests = LeaveRequest.objects.filter(
            status='Pending HOD'
        ).order_by('created_at')
    else:
        leave_requests = LeaveRequest.objects.none()

    return render(request, 'staff/staff_leave_list.html', {
        'staff': staff,
        'leave_requests': leave_requests
    })

def update_leave_status(request, request_id):
    """View to approve or reject a leave request."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    if request.method == 'POST':
        from students.models import LeaveRequest
        leave_request = get_object_or_404(LeaveRequest, id=request_id)
        
        action = request.POST.get('action')
        reason = request.POST.get('rejection_reason', '')
        
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
        
        if action == 'approve':
            if staff.role == 'Class Incharge':
                 leave_request.status = 'Pending HOD'
                 messages.success(request, f"Leave forwarded to HOD for {leave_request.student.student_name}.")
                 # Notify Student
                 from .utils import send_push_notification
                 send_push_notification(leave_request.student, "Leave Request Update", f"Forwarded to HOD by {staff.name}")
                 
                 # --- EMAIL NOTIFICATION ---
                 try:
                     from django.core.mail import send_mail
                     from django.conf import settings
                     from django.template.loader import render_to_string
                     from django.utils.html import strip_tags
                     subject = "Leave Request Status Update"
                     message = f"Hello {leave_request.student.student_name},\n\nYour leave request has been forwarded to the HOD by your Class Incharge ({staff.name}).\n\nLogin to the portal to check further updates."
                     if leave_request.student.student_email:
                         html_message = render_to_string('emails/leave_status.html', {'student_name': leave_request.student.student_name, 'message': f"Your leave request has been forwarded to the HOD by your Class Incharge ({staff.name})."})
                         send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, [leave_request.student.student_email], html_message=html_message, fail_silently=True)
                 except Exception as e:
                     print(f"Error sending leave email: {e}")
                 # ---------------------------

            elif staff.is_staff_admin:
                leave_request.status = 'Approved'
                messages.success(request, f"Leave approved for {leave_request.student.student_name}.")
                # Notify Student
                from .utils import send_push_notification, send_staff_notification
                send_push_notification(leave_request.student, "Leave Approved ✅", f"Your leave request has been approved by HOD.")
                
                # --- EMAIL NOTIFICATION ---
                try:
                    from django.core.mail import send_mail
                    from django.conf import settings
                    from django.template.loader import render_to_string
                    from django.utils.html import strip_tags
                    subject = "Leave Request Approved"
                    message = f"Hello {leave_request.student.student_name},\n\nYour leave request has been approved by the HOD.\n\nLogin to the portal to view the details."
                    if leave_request.student.student_email:
                        html_message = render_to_string('emails/leave_status.html', {'student_name': leave_request.student.student_name, 'message': "Your leave request has been approved by the HOD."})
                        send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, [leave_request.student.student_email], html_message=html_message, fail_silently=True)
                except Exception as e:
                    print(f"Error sending leave email: {e}")
                # ---------------------------
                
                # Notify Class Incharges
                from django.db.models import Q
                ci_qs = Staff.objects.filter(assigned_semester=leave_request.student.current_semester).filter(
                    Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')
                )
                if leave_request.student.lab_batch:
                    ci_batch = ci_qs.filter(assigned_batch=leave_request.student.lab_batch)
                    if ci_batch.exists():
                        class_incharges = ci_batch
                    else:
                        class_incharges = ci_qs.filter(Q(assigned_batch='All') | Q(assigned_batch__isnull=True) | Q(assigned_batch=''))
                else:
                    class_incharges = ci_qs
                for ci in class_incharges:
                    send_staff_notification(ci, "Student Leave Approved", f"{leave_request.student.student_name} (Sem {leave_request.student.current_semester}) leave approved.", url="/staffs/view_leave_requests/")
                
        elif action == 'reject':
            leave_request.status = 'Rejected'
            leave_request.rejection_reason = reason
            leave_request.rejected_by = f"{staff.name} ({staff.role})"
            messages.warning(request, f"Leave rejected for {leave_request.student.student_name}.")
            # Notify Student
            from .utils import send_push_notification
            send_push_notification(leave_request.student, "Leave Rejected ❌", f"Reason: {reason}")
            
            # --- EMAIL NOTIFICATION ---
            try:
                from django.core.mail import send_mail
                from django.conf import settings
                from django.template.loader import render_to_string
                from django.utils.html import strip_tags
                subject = "Leave Request Rejected"
                message = f"Hello {leave_request.student.student_name},\n\nYour leave request has been rejected by {staff.name} ({staff.role}).\n\nReason: {reason}\n\nLogin to the portal to view the details."
                if leave_request.student.student_email:
                    html_message = render_to_string('emails/leave_status.html', {'student_name': leave_request.student.student_name, 'message': f"Your leave request has been rejected by {staff.name} ({staff.role}).\nReason: {reason}"})
                    send_mail(subject, strip_tags(message), settings.DEFAULT_FROM_EMAIL, [leave_request.student.student_email], html_message=html_message, fail_silently=True)
            except Exception as e:
                print(f"Error sending leave email: {e}")
            # ---------------------------
        
        leave_request.save()
        
    return redirect('staffs:view_leave_requests')

# --- Staff Leave System (Staff -> HOD) ---

def _get_leave_class_coverage(staff, start_date, end_date):
    """
    Checks scheduled Timetable classes for `staff` between `start_date` and `end_date` (inclusive)
    and inspects whether each period has an Hour Swap or Substitution arranged.
    """
    import datetime
    from .models import Timetable, StaffHourSwapRequest, ClassSubstitutionRequest
    from .utils import get_effective_day_order

    if not staff or not start_date or not end_date or end_date < start_date:
        return {
            'total_classes': 0,
            'covered_count': 0,
            'pending_count': 0,
            'uncovered_count': 0,
            'slots': [],
            'first_uncovered_date': '',
        }

    # Cap scan window to 60 days for safety
    effective_end = min(end_date, start_date + datetime.timedelta(days=59))

    from .utils import filter_active_timetable_qs
    tt_by_day = {}
    tt_entries = filter_active_timetable_qs(
        Timetable.objects.filter(_staff_tt_q(staff), subject__isnull=False),
        require_published=True,
        check_dates=False,
        check_semester_enabled=True,
    ).select_related('subject').order_by('period')
    for entry in tt_entries:
        tt_by_day.setdefault(entry.day, []).append(entry)

    swaps = StaffHourSwapRequest.objects.filter(
        requester=staff,
        swap_type='temporary',
        requester_date__gte=start_date,
        requester_date__lte=effective_end,
        status__in=['Pending', 'Approved']
    ).select_related('target_staff', 'requester_subject')
    swap_map = {(s.requester_date, s.requester_period): s for s in swaps}

    subs = ClassSubstitutionRequest.objects.filter(
        requester=staff,
        date__gte=start_date,
        date__lte=effective_end,
        status__in=['Pending', 'Approved']
    ).select_related('substitute', 'subject')
    sub_map = {(sb.date, sb.period): sb for sb in subs}

    slots = []
    covered_count = 0
    pending_count = 0
    uncovered_count = 0
    first_uncovered_date = ''

    cur = start_date
    while cur <= effective_end:
        eff_day, is_holiday, _, _ = get_effective_day_order(cur)
        if not is_holiday and eff_day in ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']:
            for tt in tt_by_day.get(eff_day, []):
                if (tt.from_date and cur < tt.from_date) or (tt.to_date and cur > tt.to_date):
                    continue
                key = (cur, tt.period)
                swap_obj = swap_map.get(key)
                sub_obj = sub_map.get(key)

                if swap_obj:
                    if swap_obj.status == 'Approved':
                        cov_status = 'swap_approved'
                        cov_label = f"HR Swap Approved ({swap_obj.target_staff.name})"
                        covered_count += 1
                    else:
                        cov_status = 'swap_pending'
                        cov_label = f"HR Swap Pending ({swap_obj.target_staff.name})"
                        pending_count += 1
                elif sub_obj:
                    if sub_obj.status == 'Approved':
                        cov_status = 'sub_approved'
                        cov_label = f"Alternate Approved ({sub_obj.substitute.name})"
                        covered_count += 1
                    else:
                        cov_status = 'sub_pending'
                        cov_label = f"Alternate Pending ({sub_obj.substitute.name})"
                        pending_count += 1
                else:
                    cov_status = 'uncovered'
                    cov_label = "No HR Swap"
                    uncovered_count += 1
                    if not first_uncovered_date:
                        first_uncovered_date = cur.strftime('%Y-%m-%d')

                slots.append({
                    'date': cur.strftime('%Y-%m-%d'),
                    'date_display': cur.strftime('%d-%b-%Y'),
                    'day': eff_day,
                    'period': tt.period,
                    'subject_code': tt.subject.code if tt.subject else '',
                    'subject_name': tt.subject.name if tt.subject else '',
                    'semester': tt.semester,
                    'status': cov_status,
                    'label': cov_label,
                })
        cur += datetime.timedelta(days=1)

    return {
        'total_classes': len(slots),
        'covered_count': covered_count,
        'pending_count': pending_count,
        'uncovered_count': uncovered_count,
        'slots': slots,
        'first_uncovered_date': first_uncovered_date,
    }


def check_leave_coverage(request):
    """JSON endpoint returning HR swap / class coverage status for a staff leave date range."""
    from django.http import JsonResponse
    import datetime

    if 'staff_id' not in request.session:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    start_str = request.GET.get('start_date', '').strip()
    end_str = request.GET.get('end_date', '').strip()

    try:
        start_d = datetime.datetime.strptime(start_str, '%Y-%m-%d').date()
        end_d = datetime.datetime.strptime(end_str, '%Y-%m-%d').date()
    except ValueError:
        return JsonResponse({'error': 'Invalid date format'}, status=400)

    if end_d < start_d:
        return JsonResponse({'error': 'End date cannot be before start date.'}, status=400)

    summary = _get_leave_class_coverage(staff, start_d, end_d)
    return JsonResponse(summary)


def staff_apply_leave(request):
    """View for staff to apply for leave."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    from .forms import StaffLeaveRequestForm
    from .models import StaffLeaveRequest
    from django.urls import reverse
    
    if request.method == 'POST':
        form = StaffLeaveRequestForm(request.POST, request.FILES, staff=staff)
        if form.is_valid():
            leave_request = form.save(commit=False)
            leave_request.staff = staff
            leave_request.save()

            coverage = _get_leave_class_coverage(staff, leave_request.start_date, leave_request.end_date)
            if coverage['uncovered_count'] > 0:
                messages.warning(
                    request,
                    f"Leave request submitted to HOD. Reminder: {coverage['uncovered_count']} scheduled class(es) "
                    f"still do not have an HR swap arranged."
                )
            else:
                messages.success(request, 'Leave request submitted to HOD.')

            # Notify HOD
            hod_staff = Staff.objects.filter(Q(role__icontains='HOD') | Q(secondary_roles__icontains='HOD')).first()
            if not hod_staff:
                hod_staff = Staff.objects.filter(role='HOD').first()
            if hod_staff and hod_staff != staff:
                from .utils import send_staff_notification
                cov_note = ""
                if coverage['total_classes'] > 0:
                    if coverage['uncovered_count'] > 0:
                        cov_note = f" HR Swap note: {coverage['uncovered_count']} of {coverage['total_classes']} class(es) have no HR swap yet."
                    else:
                        cov_note = f" All {coverage['total_classes']} class(es) have HR swap/alternate arranged."
                send_staff_notification(
                    hod_staff,
                    "New Faculty Leave Request",
                    f"{staff.name} applied for {leave_request.get_leave_type_display()} leave from {leave_request.start_date} to {leave_request.end_date}.{cov_note}",
                    url=reverse('staffs:hod_leave_dashboard'),
                    notification_type='leave'
                )

            return redirect('staffs:staff_leave_history')
    else:
        form = StaffLeaveRequestForm(staff=staff)
    
    # Calculate Leave Balances
    import datetime
    today = datetime.date.today()
    ay_start = datetime.date(today.year, 1, 1)
    
    def get_leave_status(leave_code, limit):
        leaves = StaffLeaveRequest.objects.filter(
            staff=staff,
            leave_type=leave_code,
            status='Approved',
            start_date__gte=ay_start
        ).order_by('start_date')
        
        used = 0
        dates = []
        for l in leaves:
            d = (l.end_date - l.start_date).days + 1
            used += d
            dates.append({'start': l.start_date, 'end': l.end_date, 'days': d})
            
        balance = max(0, limit - used)
        return used, balance, dates

    cl_used, cl_balance, cl_dates = get_leave_status('CL', 12)
    rh_used, rh_balance, rh_dates = get_leave_status('Religious', 3)
    special_used, special_balance, special_dates = get_leave_status('Special', 15)
        
    return render(request, 'staff/apply_leave.html', {
        'form': form, 
        'staff': staff,
        'cl_balance': cl_balance,
        'cl_used': cl_used,
        'cl_taken_dates': cl_dates,
        'rh_balance': rh_balance,
        'rh_used': rh_used,
        'special_balance': special_balance,
        'special_used': special_used,
    })

def staff_leave_history(request):
    """View for staff to see their leave history."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    from .models import StaffLeaveRequest
    
    leaves = StaffLeaveRequest.objects.filter(staff=staff).order_by('-created_at')
    
    return render(request, 'staff/my_leave_history.html', {'staff': staff, 'leaves': leaves})

def hod_leave_dashboard(request):
    """HOD view to see all staff leave requests with class coverage / HR swap status."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    current_staff = Staff.objects.get(staff_id=request.session['staff_id'])
    
    # Strictly for HOD
    if not current_staff.is_staff_admin:
        messages.error(request, "Access Restricted to HOD.")
        return redirect('staffs:staff_dashboard')
        
    from .models import StaffLeaveRequest
    
    # pending requests
    pending_leaves = list(StaffLeaveRequest.objects.filter(status='Pending').select_related('staff').order_by('created_at'))
    for req in pending_leaves:
        req.coverage = _get_leave_class_coverage(req.staff, req.start_date, req.end_date)
    
    return render(request, 'staff/hod_leave_dashboard.html', {
        'staff': current_staff,
        'leave_requests': pending_leaves
    })

def hod_update_leave_status(request, request_id):
    """HOD action to approve/reject staff leave."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    if request.method == 'POST':
        from .models import StaffLeaveRequest
        leave_request = get_object_or_404(StaffLeaveRequest, id=request_id)
        
        # Verify HOD access again for security
        current_staff = Staff.objects.get(staff_id=request.session['staff_id'])
        if not current_staff.is_staff_admin:
             messages.error(request, "Unauthorized action.")
             return redirect('staffs:staff_dashboard')

        action = request.POST.get('action')
        reason = request.POST.get('rejection_reason', '')
        
        if action == 'approve':
            leave_request.status = 'Approved'
            messages.success(request, f"Approved leave for {leave_request.staff.name}.")
            # Notify Staff
            from .utils import send_staff_notification
            send_staff_notification(leave_request.staff, "Leave Approved ✅", "Your leave request has been approved by HOD.", url="/staffs/leave/history/")
            
        elif action == 'reject':
            leave_request.status = 'Rejected'
            leave_request.rejection_reason = reason
            messages.warning(request, f"Rejected leave for {leave_request.staff.name}.")
            # Notify Staff
            from .utils import send_staff_notification
            send_staff_notification(leave_request.staff, "Leave Rejected ❌", f"Reason: {reason}", url="/staffs/leave/history/")
        
        leave_request.save()
        
    return redirect('staffs:hod_leave_dashboard')

def admin_portal_login(request):
    """Auto-login HOD/Admin to Django Admin Portal."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: Only HOD and Admin can access Admin Portal.")
        return redirect('staffs:staff_dashboard')

    from django.contrib.auth.models import User
    from django.contrib.auth import login

    username = staff.staff_id.replace(" ", "").upper()
    user = User.objects.filter(username=username).first()
    if not user and staff.email:
        user = User.objects.filter(email=staff.email).first()

    if not user:
        user = User.objects.create_user(
            username=username,
            email=staff.email or f"{username.lower()}@ssms.edu",
            password=staff.password
        )
        user.first_name = staff.name

    if not user.is_staff or not user.is_superuser:
        user.is_staff = True
        user.is_superuser = True
        user.save()

    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    
    next_url = request.GET.get('next', '/admin/')
    return redirect(next_url)


def create_superuser(request):
    """View to manually create a superuser."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    if request.method == 'POST':
        username = request.POST.get('username')
        email = request.POST.get('email')
        password = request.POST.get('password')
        
        if not username or not email or not password:
            messages.error(request, "All fields are required.")
        else:
            from django.contrib.auth.models import User
            if User.objects.filter(username=username).exists():
                messages.error(request, "Username already exists.")
            else:
                try:
                    User.objects.create_superuser(username=username, email=email, password=password)
                    messages.success(request, f"Superuser '{username}' created successfully.")
                    # return redirect('staffs:stafflogin') # Stay on page or redirect? User probably wants to stay or go to admin.
                except Exception as e:
                    messages.error(request, f"Error creating superuser: {str(e)}")
                    
    return render(request, 'staff/create_superuser.html', {'staff': staff})


def export_scholarship_csv_response(applications, filename="scholarship_applications_audit.csv"):
    """Exports scholarship applications to CSV, ensuring Roll Numbers, Bank Account Numbers, and App Numbers are formatted for Excel to prevent scientific notation."""
    import csv
    from django.http import HttpResponse

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow([
        'Roll Number', 'Student Name', 'Program', 'Semester', 'Community', 'Gender',
        'Academic Year', 'Scholarship Scheme', 'App Ref No', 'Annual Income', 'Bank Account', 'IFSC', 'Status', 'Applied Date'
    ])

    for app in applications:
        comm = 'N/A'
        gen = 'N/A'
        try:
            if hasattr(app.student, 'personalinfo'):
                comm = app.student.personalinfo.community or 'N/A'
                gen = app.student.personalinfo.gender or 'N/A'
        except Exception:
            pass

        # Excel formula format f'="<val>"' prevents Excel from converting numeric roll numbers and bank accounts to scientific notation (e.g. 2.34E+09)
        roll_val = f'="{app.student.roll_number}"' if (app.student and app.student.roll_number) else 'N/A'
        bank_val = f'="{app.bank_account_no}"' if app.bank_account_no else 'N/A'
        app_ref_val = f'="{app.application_no}"' if (app.application_no and str(app.application_no).strip().isdigit()) else (app.application_no or 'N/A')

        writer.writerow([
            roll_val,
            app.student.student_name if app.student else 'N/A',
            app.student.program_level if app.student else 'N/A',
            app.student.current_semester if app.student else 'N/A',
            comm,
            gen,
            app.academic_year or '2026-2027',
            app.get_scholarship_type_display(),
            app_ref_val,
            app.annual_income or 'N/A',
            bank_val,
            app.bank_ifsc or 'N/A',
            app.status,
            app.applied_at.strftime('%Y-%m-%d') if app.applied_at else 'N/A'
        ])
    return response


def export_scholarship_pdf_response(applications, title="Scholarship Applications Summary & Audit Report", staff=None, filename="scholarship_applications_audit.pdf"):
    """Generates an institutional PDF audit report for scholarship applications."""
    import os, base64
    from django.conf import settings
    from django.template.loader import get_template
    from django.http import HttpResponse
    from xhtml2pdf import pisa

    logo_path = os.path.join(settings.BASE_DIR, 'staticfiles', 'imgs', 'annamalai.png')
    if not os.path.exists(logo_path):
        logo_path = os.path.join(settings.BASE_DIR, 'static', 'imgs', 'annamalai.png')
    logo_b64 = ''
    if os.path.exists(logo_path):
        try:
            with open(logo_path, 'rb') as f:
                logo_b64 = base64.b64encode(f.read()).decode('utf-8')
        except Exception:
            pass

    template = get_template('staff/scholarship_audit_pdf_template.html')
    context = {
        'applications': applications,
        'title': title,
        'staff': staff,
        'generated_at': timezone.now(),
        'logo_b64': logo_b64,
        'logo_path': logo_path if os.path.exists(logo_path) else '',
    }
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('Error generating PDF document.<pre>' + html + '</pre>', status=500)
    return response


def scholarship_manager(request):
    """Dedicated page for managing scholarships with advanced multi-combination filtering, approval POST actions, and export."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')
        
    if staff.role != 'Scholarship Officer' and staff.role != 'Office Staff' and not staff.is_scholarship_officer:
        messages.error(request, "Access restricted to Scholarship Officer or Office Staff.")
        return redirect('staffs:staff_dashboard')
        
    from students.models import Student, ScholarshipInfo, PersonalInfo, ScholarshipApplication, SCHOLARSHIP_TYPE_CHOICES
    from django.db.models import Q
    import csv
    from django.http import HttpResponse

    # --- Handle POST Actions (Approval, Disbursement, Rejection, Bulk Actions, Edits) ---
    if request.method == 'POST':
        action = request.POST.get('action')
        
        # 1. Bulk Verification & Recommendation
        if action == 'bulk_approve':
            app_ids = request.POST.getlist('app_ids')
            if app_ids:
                apps = ScholarshipApplication.objects.filter(id__in=app_ids)
                count = 0
                for app_obj in apps:
                    app_obj.status = 'Verified & Recommended'
                    app_obj.verified_at = timezone.now()
                    app_obj.save()
                    # Sync to ScholarshipInfo
                    sch_info, _ = ScholarshipInfo.objects.get_or_create(student=app_obj.student)
                    stype = app_obj.scholarship_type
                    if stype == 'FG': sch_info.is_first_graduate = True
                    elif stype == 'BCMBC': sch_info.sch_bcmbc = True
                    elif stype == 'POSTMATRIC': sch_info.sch_postmetric = True
                    elif stype == 'PM': sch_info.sch_pm = True
                    elif stype == 'GOVT_7_5': sch_info.sch_govt = True; sch_info.is_7_5_reservation = True
                    elif stype == 'PUDHUMAI': sch_info.sch_pudhumai = True
                    elif stype == 'TAMIZH': sch_info.sch_tamizh = True
                    elif stype == 'PRIVATE': sch_info.sch_private = True
                    sch_info.save()
                    count += 1
                messages.success(request, f"Successfully verified & recommended {count} scholarship application(s) to Govt portal.")
            else:
                messages.warning(request, "No applications selected for bulk verification.")
            return redirect('staffs:scholarship_manager')

        # 2. Bulk Disbursement
        elif action == 'bulk_disburse':
            app_ids = request.POST.getlist('app_ids')
            if app_ids:
                count = ScholarshipApplication.objects.filter(id__in=app_ids).update(
                    status='Govt Sanctioned / Amount Received',
                    disbursed_at=timezone.now()
                )
                messages.success(request, f"Successfully updated {count} application(s) to Govt Sanctioned / Amount Received.")
            else:
                messages.warning(request, "No applications selected for bulk disbursement.")
            return redirect('staffs:scholarship_manager')

        # 3. Bulk / Selection Export to PDF
        elif action in ['export_pdf', 'export_selected_pdf']:
            app_ids = request.POST.getlist('app_ids')
            if app_ids:
                selected_apps = ScholarshipApplication.objects.filter(
                    id__in=app_ids
                ).select_related('student', 'student__personalinfo', 'student__scholarshipinfo').order_by('-applied_at')
                return export_scholarship_pdf_response(
                    selected_apps,
                    title="Selected Scholarship Applications Audit Report",
                    staff=staff,
                    filename="selected_scholarships_audit.pdf"
                )
            else:
                messages.warning(request, "No applications selected for PDF export. Please select at least one row.")
                return redirect('staffs:scholarship_manager')

        # 4. Bulk / Selection Export to CSV
        elif action in ['export_csv', 'export_selected_csv']:
            app_ids = request.POST.getlist('app_ids')
            if app_ids:
                selected_apps = ScholarshipApplication.objects.filter(
                    id__in=app_ids
                ).select_related('student', 'student__personalinfo', 'student__scholarshipinfo').order_by('-applied_at')
                return export_scholarship_csv_response(
                    selected_apps,
                    filename="selected_scholarships_audit.csv"
                )
            else:
                messages.warning(request, "No applications selected for CSV export. Please select at least one row.")
                return redirect('staffs:scholarship_manager')

        # Individual Application Actions
        app_id = request.POST.get('app_id')
        sch_app = get_object_or_404(ScholarshipApplication, id=app_id)

        if action == 'approve':
            sch_app.status = 'Verified & Recommended'
            sch_app.verified_at = timezone.now()
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                sch_app.office_remarks = remarks
            sch_app.save()

            # Sync to student's ScholarshipInfo record
            sch_info, _ = ScholarshipInfo.objects.get_or_create(student=sch_app.student)
            stype = sch_app.scholarship_type
            if stype == 'FG': sch_info.is_first_graduate = True
            elif stype == 'BCMBC': sch_info.sch_bcmbc = True
            elif stype == 'POSTMATRIC': sch_info.sch_postmetric = True
            elif stype == 'PM': sch_info.sch_pm = True
            elif stype == 'GOVT_7_5': sch_info.sch_govt = True; sch_info.is_7_5_reservation = True
            elif stype == 'PUDHUMAI': sch_info.sch_pudhumai = True
            elif stype == 'TAMIZH': sch_info.sch_tamizh = True
            elif stype == 'PRIVATE':
                sch_info.sch_private = True
                if sch_app.private_scholarship_name:
                    sch_info.private_scholarship_name = sch_app.private_scholarship_name
            sch_info.save()

            messages.success(request, f"Scholarship application for {sch_app.student.student_name} ({sch_app.get_scholarship_type_display()}) verified & recommended to Govt portal!")

        elif action == 'disburse':
            sch_app.status = 'Govt Sanctioned / Amount Received'
            sch_app.disbursed_at = timezone.now()
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                sch_app.office_remarks = remarks
            sch_app.save()

            messages.info(request, f"Scholarship status updated to Govt Sanctioned / Amount Received for {sch_app.student.student_name}.")

        elif action == 'mark_not_received':
            sch_app.status = 'Not Received / Pending Govt'
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                sch_app.office_remarks = remarks
            sch_app.save()
            messages.info(request, f"Status updated to Not Received / Pending Govt for {sch_app.student.student_name}.")

        elif action == 'reset_pending':
            sch_app.status = 'Pending Office Verification'
            sch_app.rejection_reason = ''
            sch_app.save()
            messages.info(request, f"Scholarship application for {sch_app.student.student_name} re-opened and reset to Pending Verification.")

        elif action == 'update_details':
            app_no = request.POST.get('application_no', '').strip()
            income = request.POST.get('annual_income', '').strip()
            acc = request.POST.get('bank_account_no', '').strip()
            ifsc = request.POST.get('bank_ifsc', '').strip()
            remarks = request.POST.get('office_remarks', '').strip()

            if app_no: sch_app.application_no = app_no
            if income.isdigit(): sch_app.annual_income = int(income)
            if acc: sch_app.bank_account_no = acc
            if ifsc: sch_app.bank_ifsc = ifsc
            if remarks: sch_app.office_remarks = remarks
            sch_app.save()

            messages.success(request, f"Application details updated for {sch_app.student.student_name}.")

        elif action == 'reject':
            reason = request.POST.get('rejection_reason', '').strip()
            sch_app.status = 'Rejected / Ineligible'
            sch_app.rejection_reason = reason or 'Application rejected or ineligible.'
            sch_app.save()

            messages.warning(request, f"Scholarship record for {sch_app.student.student_name} marked as Rejected / Ineligible.")

        return redirect('staffs:scholarship_manager')

    # Stats counters for header tiles
    all_apps = ScholarshipApplication.objects.all()
    pending_count = all_apps.filter(status='Pending Office Verification').count()
    approved_count = all_apps.filter(status='Verified & Recommended').count()
    disbursed_count = all_apps.filter(status='Govt Sanctioned / Amount Received').count()
    not_received_count = all_apps.filter(status='Not Received / Pending Govt').count()
    rejected_count = all_apps.filter(status='Rejected / Ineligible').count()

    mode = request.GET.get('mode', 'applications')

    # --- Potential Eligible Students Mode ---
    if mode == 'potential_eligible':
        threshold_str = request.GET.get('income_threshold', '').strip()
        app_status_filter = request.GET.get('eligibility_status', '').strip()
        community_filter = request.GET.get('community', '').strip()
        scheme_filter = request.GET.get('scheme', '').strip()
        pe_q = request.GET.get('q', '').strip()

        students_qs = Student.objects.select_related('personalinfo', 'scholarshipinfo').prefetch_related(
            'scholarship_applications'
        )
        
        if threshold_str.isdigit():
            threshold = int(threshold_str)
            students_qs = students_qs.filter(
                Q(personalinfo__parent_annual_income__lte=threshold) |
                Q(scholarship_applications__annual_income__lte=threshold)
            )
        else:
            # When no income threshold is specified, show all students who checked at least one scholarship in registration
            students_qs = students_qs.filter(
                Q(scholarshipinfo__is_first_graduate=True) |
                Q(scholarshipinfo__sch_bcmbc=True) |
                Q(scholarshipinfo__sch_postmetric=True) |
                Q(scholarshipinfo__sch_pm=True) |
                Q(scholarshipinfo__sch_govt=True) |
                Q(scholarshipinfo__is_7_5_reservation=True) |
                Q(scholarshipinfo__sch_pudhumai=True) |
                Q(scholarshipinfo__sch_tamizh=True) |
                Q(scholarshipinfo__sch_private=True)
            )

        if pe_q:
            students_qs = students_qs.filter(
                Q(student_name__icontains=pe_q) |
                Q(roll_number__icontains=pe_q)
            )

        if app_status_filter == 'not_applied':
            students_qs = students_qs.filter(scholarship_applications__isnull=True)
        elif app_status_filter == 'applied':
            students_qs = students_qs.filter(scholarship_applications__isnull=False)

        if community_filter:
            students_qs = students_qs.filter(personalinfo__community=community_filter)

        if scheme_filter:
            if scheme_filter == 'is_first_graduate':
                students_qs = students_qs.filter(scholarshipinfo__is_first_graduate=True)
            elif scheme_filter == 'sch_bcmbc':
                students_qs = students_qs.filter(scholarshipinfo__sch_bcmbc=True)
            elif scheme_filter == 'sch_postmetric':
                students_qs = students_qs.filter(scholarshipinfo__sch_postmetric=True)
            elif scheme_filter == 'sch_pm':
                students_qs = students_qs.filter(scholarshipinfo__sch_pm=True)
            elif scheme_filter == 'sch_govt':
                students_qs = students_qs.filter(Q(scholarshipinfo__sch_govt=True) | Q(scholarshipinfo__is_7_5_reservation=True))
            elif scheme_filter == 'sch_pudhumai':
                students_qs = students_qs.filter(scholarshipinfo__sch_pudhumai=True)
            elif scheme_filter == 'sch_tamizh':
                students_qs = students_qs.filter(scholarshipinfo__sch_tamizh=True)
            elif scheme_filter == 'sch_private':
                students_qs = students_qs.filter(scholarshipinfo__sch_private=True)

        students_qs = students_qs.distinct()

        if request.GET.get('export') == 'csv':
            response = HttpResponse(content_type='text/csv')
            fname = f"potential_eligible_students_{threshold_str}.csv" if threshold_str else "potential_eligible_students.csv"
            response['Content-Disposition'] = f'attachment; filename="{fname}"'
            writer = csv.writer(response)
            writer.writerow([
                'Roll Number', 'Student Name', 'Program', 'Semester', 'Community',
                'Family Annual Income', 'Registration Scholarships', 'Max App Income', 'Application Status'
            ])
            for student in students_qs:
                try:
                    pi = student.personalinfo
                    pi_income = pi.parent_annual_income if pi.parent_annual_income is not None else 'N/A'
                    comm = pi.community
                except Exception:
                    pi_income = 'N/A'
                    comm = 'N/A'
                
                apps = list(student.scholarship_applications.all())
                max_app_income = max([a.annual_income for a in apps if a.annual_income is not None] + [0]) if apps else 'N/A'
                if max_app_income == 0: max_app_income = 'N/A'
                
                if apps:
                    status_text = 'Applied: ' + ' | '.join([f"{a.get_scholarship_type_display()} ({a.status})" for a in apps])
                else:
                    status_text = 'Not Applied'
                    
                roll_str = f'="{student.roll_number}"' if student.roll_number else 'N/A'
                writer.writerow([
                    roll_str, student.student_name, student.program_level,
                    student.current_semester, comm, pi_income, (' | '.join(student.registration_scholarships) if student.registration_scholarships else 'None'), max_app_income, status_text
                ])
            return response

        context = {
            'staff': staff,
            'mode': 'potential_eligible',
            'students': students_qs,
            'pending_count': pending_count,
            'approved_count': approved_count,
            'disbursed_count': disbursed_count,
            'not_received_count': not_received_count,
            'rejected_count': rejected_count,
            'filters': {
                'income_threshold': threshold_str,
                'eligibility_status': app_status_filter,
                'community': community_filter,
                'scheme': scheme_filter,
                'q': pe_q,
            }
        }
        return render(request, 'staff/scholarship_manager.html', context)

    # Base Applications QuerySet
    app_qs = ScholarshipApplication.objects.select_related('student', 'student__scholarshipinfo', 'student__personalinfo').all()

    # 0. Academic Year Filter
    academic_year = request.GET.get('academic_year', '').strip()
    available_academic_years = ['2026-2027', '2027-2028', '2025-2026', '2024-2025']
    distinct_ays = list(ScholarshipApplication.objects.values_list('academic_year', flat=True).distinct())
    for ay in distinct_ays:
        if ay and ay not in available_academic_years:
            available_academic_years.append(ay)

    if academic_year and academic_year != 'all':
        app_qs = app_qs.filter(academic_year=academic_year)
        all_apps = all_apps.filter(academic_year=academic_year)
        pending_count = all_apps.filter(status='Pending Office Verification').count()
        approved_count = all_apps.filter(status='Verified & Recommended').count()
        disbursed_count = all_apps.filter(status='Govt Sanctioned / Amount Received').count()
        not_received_count = all_apps.filter(status='Not Received / Pending Govt').count()
        rejected_count = all_apps.filter(status='Rejected / Ineligible').count()

    # --- Multi-Combination Filtering ---
    # 1. Multi-Select Scholarship Types
    sel_types = request.GET.getlist('scholarship_types')
    if not sel_types:
        single_type = request.GET.get('scholarship_type')
        if single_type:
            sel_types = [single_type]

    if sel_types and '' not in sel_types:
        app_qs = app_qs.filter(scholarship_type__in=sel_types)

    # 2. Application Status
    app_status = request.GET.get('status')
    if app_status:
        app_qs = app_qs.filter(status=app_status)

    # 3. Program Level
    program = request.GET.get('program_level')
    if program:
        app_qs = app_qs.filter(student__program_level=program)

    # 4. Semester
    semester = request.GET.get('semester')
    if semester:
        app_qs = app_qs.filter(student__current_semester=semester)

    # 5. Gender
    gender = request.GET.get('gender')
    if gender:
        app_qs = app_qs.filter(student__personalinfo__gender=gender)

    # 6. Community
    community = request.GET.get('community')
    if community:
        app_qs = app_qs.filter(student__personalinfo__community=community)

    # 7. Max Income Filter
    max_income = request.GET.get('max_income')
    if max_income:
        try:
            app_qs = app_qs.filter(annual_income__lte=int(max_income))
        except ValueError:
            pass

    # 8. Hosteller vs Day Scholar
    hostel_status = request.GET.get('is_hosteler')
    if hostel_status == 'yes':
        app_qs = app_qs.filter(student__personalinfo__is_hosteler=True)
    elif hostel_status == 'no':
        app_qs = app_qs.filter(student__personalinfo__is_hosteler=False)

    # 9. 7.5% Govt School Quota
    is_7_5 = request.GET.get('is_7_5')
    if is_7_5 == 'yes':
        app_qs = app_qs.filter(Q(scholarship_type='GOVT_7_5') | Q(student__scholarshipinfo__is_7_5_reservation=True))

    # 10. First Graduate
    is_fg = request.GET.get('is_fg')
    if is_fg == 'yes':
        app_qs = app_qs.filter(Q(scholarship_type='FG') | Q(student__scholarshipinfo__is_first_graduate=True))

    # 11. Search Query (Name, Roll, App No)
    q = request.GET.get('q', '').strip()
    if q:
        app_qs = app_qs.filter(
            Q(student__student_name__icontains=q) |
            Q(student__roll_number__icontains=q) |
            Q(application_no__icontains=q)
        )

    # --- Export to PDF / CSV ---
    if request.GET.get('export') == 'pdf':
        return export_scholarship_pdf_response(
            app_qs,
            title="Scholarship Applications Summary & Audit Report",
            staff=staff,
            filename="scholarship_applications_audit.pdf"
        )

    if request.GET.get('export') == 'csv':
        return export_scholarship_csv_response(
            app_qs,
            filename="scholarship_applications_audit.csv"
        )

    context = {
        'staff': staff,
        'mode': 'applications',
        'applications': app_qs,
        'pending_count': pending_count,
        'approved_count': approved_count,
        'disbursed_count': disbursed_count,
        'not_received_count': not_received_count,
        'rejected_count': rejected_count,
        'type_choices': SCHOLARSHIP_TYPE_CHOICES,
        'available_academic_years': available_academic_years,
        'filters': {
            'academic_year': academic_year,
            'scholarship_types': sel_types,
            'scholarship_type': request.GET.get('scholarship_type', ''),
            'status': app_status,
            'program_level': program,
            'semester': semester,
            'gender': gender,
            'community': community,
            'max_income': max_income,
            'is_hosteler': hostel_status,
            'is_7_5': is_7_5,
            'is_fg': is_fg,
            'q': q,
        }
    }
    return render(request, 'staff/scholarship_manager.html', context)


def manage_substitutions(request):
    """View for staff to request substitutes for their classes on a specific date."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    from .models import Timetable, ClassSubstitutionRequest, Subject
    import datetime
    
    date_str = request.GET.get('date', datetime.date.today().strftime('%Y-%m-%d'))
    try:
        selected_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        selected_date = datetime.date.today()
        
    day_name = selected_date.strftime('%A')
    
    from .utils import filter_active_timetable_qs
    # Get regular classes (excluding disabled semesters, unpublished drafts, and out-of-range dates)
    my_timetable = filter_active_timetable_qs(
        Timetable.objects.filter(staff=staff, day=day_name),
        target_date=selected_date,
    ).order_by('period')
    
    # Get existing requests for this date
    existing_requests = ClassSubstitutionRequest.objects.filter(requester=staff, date=selected_date)
    existing_requests_dict = {req.period: req for req in existing_requests}
    
    # Combine data
    classes_data = []
    for entry in my_timetable:
        classes_data.append({
            'period': entry.period,
            'subject': entry.subject,
            'request': existing_requests_dict.get(entry.period)
        })
        
    other_staff = Staff.objects.filter(is_active=True).exclude(staff_id=staff.staff_id).order_by('name')
    
    if request.method == 'POST':
        action = request.POST.get('action')
        if action in ['request_substitute', 'request_alternate']:
            period = int(request.POST.get('period'))
            substitute_id = request.POST.get('substitute_id') or request.POST.get('alternate_id')
            subject_id = request.POST.get('subject_id')
            attendance_option = request.POST.get('attendance_option', 'WITH_ATTENDANCE').strip()
            if attendance_option not in ['WITH_ATTENDANCE', 'WITHOUT_ATTENDANCE']:
                attendance_option = 'WITH_ATTENDANCE'
            
            substitute = get_object_or_404(Staff, staff_id=substitute_id)
            subject = get_object_or_404(Subject, id=subject_id)
            
            # Create or update request
            ClassSubstitutionRequest.objects.update_or_create(
                requester=staff,
                date=selected_date,
                period=period,
                defaults={
                    'substitute': substitute,
                    'subject': subject,
                    'attendance_option': attendance_option,
                    'status': 'Pending'
                }
            )
            from django.conf import settings
            from django.core.mail import send_mail
            mode_label = "With Attendance" if attendance_option == 'WITH_ATTENDANCE' else "Without Attendance"
            messages.success(request, f"Alternate request ({mode_label}) sent to {substitute.name}.")
            # Notify Substitute
            from .utils import send_staff_notification
            send_staff_notification(substitute, "📅 Alternate Request", f"{staff.name} requested you as alternate ({mode_label}) for Period {period} on {selected_date}.", url="/staffs/substitutions/incoming/")
            try:
                send_mail(
                    "Class Alternate Request",
                    f"Hello {substitute.name},\n\n{staff.name} has requested you to cover their class ({mode_label}) on {selected_date}, Period {period}.\n\nPlease log in to accept or reject this request.\n\nLink: http://127.0.0.1:8000/staffs/substitutions/incoming/",
                    settings.DEFAULT_FROM_EMAIL,
                    [substitute.email],
                    fail_silently=True
                )
            except Exception:
                pass
            
            return redirect(f'/staffs/substitutions/manage/?date={selected_date}')
            
        elif action == 'cancel_request':
            req_id = request.POST.get('request_id')
            req = get_object_or_404(ClassSubstitutionRequest, id=req_id, requester=staff)
            req.delete()
            messages.success(request, "Alternate request cancelled.")
            return redirect(f'/staffs/substitutions/manage/?date={selected_date}')
            
    return render(request, 'staff/manage_substitutions.html', {
        'staff': staff,
        'selected_date': selected_date,
        'classes_data': classes_data,
        'other_staff': other_staff
    })

def incoming_substitutions(request):
    """View for substitute staff to see incoming requests and accept/reject."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = Staff.objects.get(staff_id=request.session['staff_id'])
    from .models import ClassSubstitutionRequest
    
    incoming_requests = ClassSubstitutionRequest.objects.filter(substitute=staff, status='Pending').order_by('date', 'period')
    history = ClassSubstitutionRequest.objects.filter(substitute=staff).exclude(status='Pending').order_by('-date', 'period')
    
    if request.method == 'POST':
        action = request.POST.get('action')
        req_id = request.POST.get('request_id')
        req = get_object_or_404(ClassSubstitutionRequest, id=req_id, substitute=staff)
        
        from .utils import send_staff_notification
        from django.conf import settings
        from django.core.mail import send_mail
        
        if action == 'accept':
            req.status = 'Approved'
            req.save()
            messages.success(request, f"You have accepted the alternate request for Period {req.period} on {req.date}.")
            send_staff_notification(req.requester, "✅ Alternate Accepted", f"{staff.name} accepted your request for Period {req.period} on {req.date}.", url="/staffs/substitutions/manage/")
            try:
                send_mail(
                    "Alternate Request Accepted",
                    f"Hello {req.requester.name},\n\n{staff.name} has accepted your alternate request for {req.date}, Period {req.period}.",
                    settings.DEFAULT_FROM_EMAIL,
                    [req.requester.email],
                    fail_silently=True
                )
            except Exception:
                pass

        elif action == 'reject':
            req.status = 'Rejected'
            req.rejection_reason = request.POST.get('rejection_reason', '')
            req.save()
            messages.success(request, f"You have rejected the alternate request for Period {req.period} on {req.date}.")
            send_staff_notification(req.requester, "❌ Alternate Rejected", f"{staff.name} rejected your request for Period {req.period} on {req.date}.", url="/staffs/substitutions/manage/")
            try:
                send_mail(
                    "Alternate Request Rejected",
                    f"Hello {req.requester.name},\n\n{staff.name} has rejected your alternate request for {req.date}, Period {req.period}.\nReason: {req.rejection_reason}\n\nPlease request another staff member.",
                    settings.DEFAULT_FROM_EMAIL,
                    [req.requester.email],
                    fail_silently=True
                )
            except Exception:
                pass
            
        return redirect('staffs:incoming_substitutions')
        
    return render(request, 'staff/incoming_substitutions.html', {
        'staff': staff,
        'incoming_requests': incoming_requests,
        'history': history
    })

def assigned_substitutions(request):
    """View assigned substitution classes for the logged-in staff."""
    import datetime
    from .models import ClassSubstitutionRequest
    from .utils import get_calendar_holiday_dates
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    today = datetime.date.today()
    holiday_dates = get_calendar_holiday_dates()
    # Get all approved requests where this staff is the substitute
    assigned_classes = list(ClassSubstitutionRequest.objects.filter(
        substitute=staff,
        status='Approved'
    ).order_by('-date', 'period')) # Newest first
    for req_obj in assigned_classes:
        req_obj.is_holiday = req_obj.date in holiday_dates

    return render(request, 'staff/assigned_substitutions.html', {
        'staff': staff,
        'assigned_classes': assigned_classes,
        'today': today
    })


def _get_effective_tt_staff(tt_entry):
    """Returns the effective Staff assigned to a Timetable entry."""
    if not tt_entry:
        return None
    if tt_entry.staff:
        return tt_entry.staff
    if tt_entry.subject:
        if tt_entry.batch == 'B' and tt_entry.subject.staff_batch_b:
            return tt_entry.subject.staff_batch_b
        return tt_entry.subject.staff
    return None


def _staff_tt_q(staff_obj):
    """Q filter matching Timetable entries owned by staff_obj directly or via subject fallback."""
    return (
        Q(staff=staff_obj) |
        Q(staff__isnull=True, subject__staff=staff_obj) |
        Q(staff__isnull=True, subject__staff_batch_b=staff_obj)
    )


def _validate_permanent_swap(requester, target_staff, req_tt, target_tt):
    """Validates whether two Timetable slots can be permanently swapped mutually."""
    from .models import SemesterSetting
    if not req_tt or not req_tt.subject:
        return "Your selected timetable slot does not exist or has no subject assigned."
    if not target_tt or not target_tt.subject:
        return "The partner faculty member's selected timetable slot does not exist or has no subject assigned."
    if not SemesterSetting.is_semester_enabled(req_tt.semester):
        return f"Semester {req_tt.semester} is currently disabled."
    if not SemesterSetting.is_semester_enabled(target_tt.semester):
        return f"Semester {target_tt.semester} is currently disabled."
    if requester == target_staff:
        return "You cannot swap timetable hours with yourself."
    if req_tt.id == target_tt.id:
        return "Both selected timetable slots are identical."

    req_owner = _get_effective_tt_staff(req_tt)
    target_owner = _get_effective_tt_staff(target_tt)
    if req_owner != requester:
        return f"You are no longer assigned to {req_tt.day} Period {req_tt.period} (Sem {req_tt.semester})."
    if target_owner != target_staff:
        return f"{target_staff.name} is no longer assigned to {target_tt.day} Period {target_tt.period} (Sem {target_tt.semester})."

    if req_tt.academic_year != target_tt.academic_year:
        return f"Academic year mismatch ({req_tt.academic_year} vs {target_tt.academic_year}). Permanent swaps require the same academic year."
    if req_tt.semester != target_tt.semester:
        return (
            f"Semester mismatch (Sem {req_tt.semester} vs Sem {target_tt.semester}). "
            f"Permanent timetable swaps are only allowed within the same semester."
        )
    if req_tt.batch != target_tt.batch:
        return (
            f"Batch mismatch (Batch {req_tt.batch} vs Batch {target_tt.batch}). "
            f"Both slots must apply to the same batch."
        )
    if req_tt.day == target_tt.day and req_tt.period == target_tt.period:
        return "Both selected slots are already on the same day and period."

    disabled_sems = SemesterSetting.get_disabled_semesters()
    req_clash = Timetable.objects.filter(
        academic_year=req_tt.academic_year,
        day=target_tt.day,
        period=target_tt.period
    ).exclude(semester__in=disabled_sems).filter(_staff_tt_q(requester)).exclude(id__in=[req_tt.id, target_tt.id]).select_related('subject').first()
    if req_clash:
        clash_code = req_clash.subject.code if req_clash.subject else "another class"
        return (
            f"Schedule conflict: {requester.name} already has {clash_code} (Sem {req_clash.semester}) "
            f"on {target_tt.day} Period {target_tt.period}."
        )

    target_clash = Timetable.objects.filter(
        academic_year=target_tt.academic_year,
        day=req_tt.day,
        period=req_tt.period
    ).exclude(semester__in=disabled_sems).filter(_staff_tt_q(target_staff)).exclude(id__in=[req_tt.id, target_tt.id]).select_related('subject').first()
    if target_clash:
        clash_code = target_clash.subject.code if target_clash.subject else "another class"
        return (
            f"Schedule conflict: {target_staff.name} already has {clash_code} (Sem {target_clash.semester}) "
            f"on {req_tt.day} Period {req_tt.period}."
        )

    return None


def manage_hour_swaps(request):
    """View for staff to request temporary (date-specific) or permanent (weekly timetable) mutual hour swaps."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    from .models import Timetable, StaffHourSwapRequest, Subject
    import datetime
    import json
    
    # Requester's selected date (Date 1)
    req_date_str = request.GET.get('date', datetime.date.today().strftime('%Y-%m-%d'))
    try:
        selected_date = datetime.datetime.strptime(req_date_str, '%Y-%m-%d').date()
    except ValueError:
        selected_date = datetime.date.today()

    initial_mode = 'permanent' if request.GET.get('mode') == 'permanent' else 'temporary'
    day_name = selected_date.strftime('%A')
    
    from .utils import filter_active_timetable_qs
    today_date_val = timezone.localtime(timezone.now()).date()

    # My scheduled classes on Date 1 (temporary mode) and across the entire week (permanent mode)
    my_timetable = filter_active_timetable_qs(
        Timetable.objects.filter(
            _staff_tt_q(staff),
            day=day_name,
            subject__isnull=False
        ),
        target_date=selected_date,
    ).select_related('subject').order_by('period')

    day_order_map = {'Monday': 1, 'Tuesday': 2, 'Wednesday': 3, 'Thursday': 4, 'Friday': 5}
    my_weekly_timetable = list(
        filter_active_timetable_qs(
            Timetable.objects.filter(
                _staff_tt_q(staff),
                subject__isnull=False
            ),
            target_date=today_date_val,
        ).select_related('subject').order_by('semester', 'period')
    )
    my_weekly_timetable.sort(key=lambda e: (day_order_map.get(e.day, 9), e.period, e.semester))
    
    # Sent and received temporary swaps for selected_date, plus recent permanent swaps sent
    swaps_sent = StaffHourSwapRequest.objects.filter(
        requester=staff, swap_type='temporary', requester_date=selected_date
    ).select_related('target_staff', 'requester_subject', 'target_subject')
    swaps_received = StaffHourSwapRequest.objects.filter(
        target_staff=staff, swap_type='temporary', target_date=selected_date
    ).select_related('requester', 'requester_subject', 'target_subject')
    permanent_swaps_sent = StaffHourSwapRequest.objects.filter(
        requester=staff, swap_type='permanent'
    ).select_related('target_staff', 'requester_subject', 'target_subject').order_by('-created_at')[:10]
    
    # All active other staff members
    other_staff = Staff.objects.filter(is_active=True).exclude(staff_id=staff.staff_id).order_by('name')
    
    # Build complete weekly schedule map for all other staff by day of week (Monday..Friday)
    # Structure: { staff_id: { "Monday": [...], "Tuesday": [...], ... } }
    staff_weekly_schedules = {}
    all_other_tt = filter_active_timetable_qs(
        Timetable.objects.filter(subject__isnull=False),
        target_date=today_date_val,
    ).select_related(
        'staff', 'subject', 'subject__staff', 'subject__staff_batch_b'
    ).order_by('period')
    for tt in all_other_tt:
        eff_staff = _get_effective_tt_staff(tt)
        if not eff_staff or eff_staff.staff_id == staff.staff_id:
            continue
        sid = eff_staff.staff_id
        if sid not in staff_weekly_schedules:
            staff_weekly_schedules[sid] = {}
        d_name = tt.day
        if d_name not in staff_weekly_schedules[sid]:
            staff_weekly_schedules[sid][d_name] = []
        
        staff_weekly_schedules[sid][d_name].append({
            'tt_id': tt.id,
            'day': tt.day,
            'period': tt.period,
            'subject_id': tt.subject.id if tt.subject else None,
            'subject_name': tt.subject.name if tt.subject else 'Free Period',
            'subject_code': tt.subject.code if tt.subject else '',
            'semester': tt.semester,
            'batch': tt.batch,
            'academic_year': tt.academic_year,
        })
            
    staff_weekly_schedules_json = json.dumps(staff_weekly_schedules)
    
    if request.method == 'POST':
        action = request.POST.get('action')
        
        if action == 'request_hour_swap':
            try:
                requester_date_str = request.POST.get('requester_date', req_date_str)
                requester_date_obj = datetime.datetime.strptime(requester_date_str, '%Y-%m-%d').date()
                req_period = int(request.POST.get('requester_period'))
                
                target_staff_id = request.POST.get('target_staff_id')
                target_date_str = request.POST.get('target_date', requester_date_str)
                target_date_obj = datetime.datetime.strptime(target_date_str, '%Y-%m-%d').date()
                target_period = int(request.POST.get('target_period'))
                
                reason = request.POST.get('reason', '').strip()
                attendance_credit = request.POST.get('attendance_credit', 'SWAPPED_TEACHER')
            except (TypeError, ValueError):
                messages.error(request, "Invalid period or date parameters specified.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}')
            
            target_staff = get_object_or_404(Staff, staff_id=target_staff_id)
            req_day_name = requester_date_obj.strftime('%A')
            target_day_name = target_date_obj.strftime('%A')
            
            # Find requester's subject for requester_date (req_period)
            req_tt = filter_active_timetable_qs(
                Timetable.objects.filter(_staff_tt_q(staff), day=req_day_name, period=req_period, subject__isnull=False),
                target_date=requester_date_obj,
            ).first()
            if not req_tt or not req_tt.subject:
                messages.error(request, f"You do not have an active scheduled class on Period {req_period} ({req_day_name}) to swap.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}')
            
            # Find target staff's subject for target_date (target_period)
            target_tt = filter_active_timetable_qs(
                Timetable.objects.filter(_staff_tt_q(target_staff), day=target_day_name, period=target_period, subject__isnull=False),
                target_date=target_date_obj,
            ).first()
            if not target_tt or not target_tt.subject:
                messages.error(request, f"{target_staff.name} does not have an active scheduled class on Period {target_period} ({target_day_name}) to swap with.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}')
            
            # Create or update pending temporary swap request
            swap_obj = StaffHourSwapRequest.objects.filter(
                requester=staff,
                swap_type='temporary',
                requester_date=requester_date_obj,
                requester_period=req_period,
                status='Pending'
            ).first()
            if swap_obj:
                swap_obj.target_staff = target_staff
                swap_obj.requester_day = req_day_name
                swap_obj.requester_subject = req_tt.subject
                swap_obj.requester_timetable = req_tt
                swap_obj.target_date = target_date_obj
                swap_obj.target_day = target_day_name
                swap_obj.target_period = target_period
                swap_obj.target_subject = target_tt.subject
                swap_obj.target_timetable = target_tt
                swap_obj.academic_year = req_tt.academic_year
                swap_obj.semester = req_tt.semester
                swap_obj.batch = req_tt.batch
                swap_obj.reason = reason
                swap_obj.attendance_credit = attendance_credit
                swap_obj.save()
            else:
                swap_obj = StaffHourSwapRequest.objects.create(
                    swap_type='temporary',
                    requester=staff,
                    target_staff=target_staff,
                    requester_date=requester_date_obj,
                    requester_day=req_day_name,
                    requester_period=req_period,
                    requester_subject=req_tt.subject,
                    requester_timetable=req_tt,
                    target_date=target_date_obj,
                    target_day=target_day_name,
                    target_period=target_period,
                    target_subject=target_tt.subject,
                    target_timetable=target_tt,
                    academic_year=req_tt.academic_year,
                    semester=req_tt.semester,
                    batch=req_tt.batch,
                    reason=reason,
                    attendance_credit=attendance_credit,
                    status='Pending'
                )
            
            from .utils import send_staff_notification
            from django.conf import settings
            from django.core.mail import send_mail
            
            msg_txt = f"Hour Swap request sent to {target_staff.name}: Your P{req_period} on {requester_date_obj.strftime('%d-%b')} <-> {target_staff.name}'s P{target_period} on {target_date_obj.strftime('%d-%b')}."
            messages.success(request, msg_txt)
            
            send_staff_notification(
                target_staff, 
                "Mutual Hour Swap Request", 
                f"{staff.name} requested to swap Period {req_period} ({req_tt.subject.code}) on {requester_date_obj} with your Period {target_period} ({target_tt.subject.code}) on {target_date_obj}.",
                url="/staffs/hour-swap/incoming/",
                notification_type='hour_swap'
            )
            try:
                send_mail(
                    "Class Hour Swap Request",
                    f"Hello {target_staff.name},\n\n{staff.name} has requested a mutual hour swap:\n"
                    f"- {staff.name}'s Class: {requester_date_obj.strftime('%d-%b-%Y')} ({req_day_name}) Period {req_period} ({req_tt.subject.name})\n"
                    f"- Your Class in Exchange: {target_date_obj.strftime('%d-%b-%Y')} ({target_day_name}) Period {target_period} ({target_tt.subject.name})\n\n"
                    f"Please log in to accept or reject this swap request.\n\nLink: http://127.0.0.1:8000/staffs/hour-swap/incoming/",
                    settings.DEFAULT_FROM_EMAIL,
                    [target_staff.email],
                    fail_silently=True
                )
            except Exception:
                pass
                
            return redirect(f'/staffs/hour-swap/manage/?date={selected_date}')

        elif action == 'request_permanent_swap':
            req_tt_id = request.POST.get('requester_timetable_id')
            target_staff_id = request.POST.get('target_staff_id')
            target_tt_id = request.POST.get('target_timetable_id')
            reason = request.POST.get('reason', '').strip()

            if not req_tt_id or not target_staff_id or not target_tt_id:
                messages.error(request, "Please select your weekly slot, the partner faculty member, and their weekly slot.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}&mode=permanent')

            req_tt = Timetable.objects.select_related('subject', 'staff').filter(id=req_tt_id).first()
            target_staff = get_object_or_404(Staff, staff_id=target_staff_id)
            target_tt = Timetable.objects.select_related('subject', 'staff').filter(id=target_tt_id).first()

            validation_error = _validate_permanent_swap(staff, target_staff, req_tt, target_tt)
            if validation_error:
                messages.error(request, validation_error)
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}&mode=permanent')

            existing_pending = StaffHourSwapRequest.objects.filter(
                swap_type='permanent',
                requester=staff,
                target_staff=target_staff,
                requester_timetable=req_tt,
                target_timetable=target_tt,
                status='Pending'
            ).first()
            if existing_pending:
                existing_pending.reason = reason
                existing_pending.save(update_fields=['reason', 'updated_at'])
                messages.info(request, "An identical permanent swap request is already pending; your note has been updated.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}&mode=permanent')

            StaffHourSwapRequest.objects.create(
                swap_type='permanent',
                requester=staff,
                target_staff=target_staff,
                requester_date=None,
                requester_day=req_tt.day,
                requester_period=req_tt.period,
                requester_subject=req_tt.subject,
                requester_timetable=req_tt,
                target_date=None,
                target_day=target_tt.day,
                target_period=target_tt.period,
                target_subject=target_tt.subject,
                target_timetable=target_tt,
                academic_year=req_tt.academic_year,
                semester=req_tt.semester,
                batch=req_tt.batch,
                reason=reason,
                status='Pending',
            )

            from .utils import send_staff_notification
            from django.conf import settings
            from django.core.mail import send_mail

            messages.success(
                request,
                f"Permanent Timetable Swap request sent to {target_staff.name} (Sem {req_tt.semester}: "
                f"{req_tt.day} P{req_tt.period} <-> {target_tt.day} P{target_tt.period})."
            )

            send_staff_notification(
                target_staff,
                f"Permanent Timetable Swap Request (Sem {req_tt.semester})",
                f"{staff.name} proposed a permanent weekly swap for Sem {req_tt.semester}: "
                f"their {req_tt.day} P{req_tt.period} ({req_tt.subject.code}) <-> "
                f"your {target_tt.day} P{target_tt.period} ({target_tt.subject.code}).",
                url="/staffs/hour-swap/incoming/",
                notification_type='permanent_swap'
            )
            if target_staff.email:
                try:
                    send_mail(
                        f"Permanent Timetable Swap Request - Sem {req_tt.semester}",
                        f"Hello {target_staff.name},\n\n{staff.name} has requested a permanent weekly timetable swap for Semester {req_tt.semester} ({req_tt.academic_year}):\n"
                        f"- {staff.name}'s current slot: {req_tt.day} Period {req_tt.period} ({req_tt.subject.code} - {req_tt.subject.name})\n"
                        f"- Your current slot: {target_tt.day} Period {target_tt.period} ({target_tt.subject.code} - {target_tt.subject.name})\n\n"
                        f"If you accept, {staff.name} will take {target_tt.day} Period {target_tt.period} permanently, "
                        f"you will take {req_tt.day} Period {req_tt.period} permanently, and the Timetable Incharge will be notified.\n\n"
                        f"Review here: http://127.0.0.1:8000/staffs/hour-swap/incoming/",
                        settings.DEFAULT_FROM_EMAIL,
                        [target_staff.email],
                        fail_silently=True
                    )
                except Exception:
                    pass

            return redirect(f'/staffs/hour-swap/manage/?date={selected_date}&mode=permanent')
            
        elif action == 'cancel_swap':
            swap_id = request.POST.get('swap_id')
            swap_req = get_object_or_404(StaffHourSwapRequest, id=swap_id, requester=staff)
            if swap_req.status != 'Pending':
                messages.error(request, "Only pending swap requests can be cancelled.")
            else:
                mode_q = '&mode=permanent' if swap_req.swap_type == 'permanent' else ''
                swap_req.delete()
                messages.success(request, "Swap request cancelled.")
                return redirect(f'/staffs/hour-swap/manage/?date={selected_date}{mode_q}')
            return redirect(f'/staffs/hour-swap/manage/?date={selected_date}')
            
    # All historical swaps for this staff
    swap_history = StaffHourSwapRequest.objects.filter(
        Q(requester=staff) | Q(target_staff=staff)
    ).select_related('requester', 'target_staff', 'requester_subject', 'target_subject').order_by('-created_at', '-requester_date')[:25]

    return render(request, 'staff/manage_hour_swaps.html', {
        'staff': staff,
        'selected_date': selected_date,
        'day_name': day_name,
        'initial_mode': initial_mode,
        'my_timetable': my_timetable,
        'my_weekly_timetable': my_weekly_timetable,
        'other_staff': other_staff,
        'swaps_sent': swaps_sent,
        'swaps_received': swaps_received,
        'permanent_swaps_sent': permanent_swaps_sent,
        'swap_history': swap_history,
        'staff_weekly_schedules_json': staff_weekly_schedules_json,
    })


def incoming_hour_swaps(request):
    """View for target staff to see incoming temporary & permanent hour swap requests and accept/reject."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    from .models import StaffHourSwapRequest, Timetable, PublishedTimetableVersion
    from django.db import transaction
    from django.db.models import Q
    
    incoming_requests = StaffHourSwapRequest.objects.filter(
        target_staff=staff, status='Pending'
    ).select_related('requester', 'requester_subject', 'target_subject', 'requester_timetable', 'target_timetable').order_by('-created_at')
    history = StaffHourSwapRequest.objects.filter(
        Q(target_staff=staff) | Q(requester=staff)
    ).exclude(status='Pending').select_related('requester', 'target_staff', 'requester_subject', 'target_subject').order_by('-updated_at', '-requester_date')
    
    if request.method == 'POST':
        action = request.POST.get('action')
        swap_id = request.POST.get('swap_id')
        swap_req = get_object_or_404(StaffHourSwapRequest, id=swap_id, target_staff=staff)
        
        from .utils import send_staff_notification, log_audit
        from django.conf import settings
        from django.core.mail import send_mail
        
        if action == 'accept':
            if swap_req.status != 'Pending':
                messages.warning(request, "This swap request has already been processed.")
                return redirect('staffs:incoming_hour_swaps')

            if swap_req.swap_type == 'permanent':
                with transaction.atomic():
                    req_tt = Timetable.objects.select_for_update().filter(
                        id=swap_req.requester_timetable_id
                    ).first()
                    target_tt = Timetable.objects.select_for_update().filter(
                        id=swap_req.target_timetable_id
                    ).first()

                    validation_error = _validate_permanent_swap(swap_req.requester, staff, req_tt, target_tt)
                    if validation_error:
                        messages.error(request, f"Cannot apply permanent swap: {validation_error}")
                        return redirect('staffs:incoming_hour_swaps')

                    orig_req_subject = req_tt.subject
                    orig_target_subject = target_tt.subject
                    ay = req_tt.academic_year
                    sem = req_tt.semester

                    # Swap the scheduled hours permanently in Timetable
                    req_tt.subject = orig_target_subject
                    req_tt.staff = staff
                    target_tt.subject = orig_req_subject
                    target_tt.staff = swap_req.requester
                    req_tt.save(update_fields=['subject', 'staff'])
                    target_tt.save(update_fields=['subject', 'staff'])

                    swap_req.status = 'Approved'
                    swap_req.save(update_fields=['status', 'updated_at'])

                    # Supersede any other pending permanent swaps involving either slot
                    StaffHourSwapRequest.objects.filter(
                        swap_type='permanent',
                        status='Pending'
                    ).exclude(id=swap_req.id).filter(
                        Q(requester_timetable_id__in=[req_tt.id, target_tt.id]) |
                        Q(target_timetable_id__in=[req_tt.id, target_tt.id])
                    ).update(
                        status='Cancelled',
                        rejection_reason='Superseded by an approved permanent timetable swap.'
                    )

                    # Archive a new PublishedTimetableVersion snapshot if published/versioned
                    prev_ver = PublishedTimetableVersion.objects.filter(
                        academic_year=ay, semester=sem, is_active=True
                    ).first() or PublishedTimetableVersion.objects.filter(
                        academic_year=ay, semester=sem
                    ).first()
                    if prev_ver or req_tt.is_published or target_tt.is_published:
                        create_timetable_version_snapshot(
                            academic_year=ay,
                            semester=sem,
                            staff_user=staff,
                            from_date_val=prev_ver.from_date if prev_ver else req_tt.from_date,
                            to_date_val=prev_ver.to_date if prev_ver else req_tt.to_date,
                            version_name=f"Permanent Swap ({swap_req.requester.name} ↔ {staff.name})"
                        )

                log_audit(
                    request,
                    action='PERMANENT_HOUR_SWAP',
                    actor_type='Staff',
                    actor_id=staff.staff_id,
                    actor_name=staff.name,
                    object_type='Timetable',
                    object_id=f"{ay}:Sem{sem}",
                    message=(
                        f"Permanent swap approved between {swap_req.requester.name} ({orig_req_subject.code}: "
                        f"{req_tt.day} P{req_tt.period} -> {target_tt.day} P{target_tt.period}) and "
                        f"{staff.name} ({orig_target_subject.code}: {target_tt.day} P{target_tt.period} -> {req_tt.day} P{req_tt.period})."
                    )
                )

                messages.success(
                    request,
                    f"Permanent timetable swap accepted! Semester {sem} timetable updated everywhere and Timetable Incharge notified."
                )

                send_staff_notification(
                    swap_req.requester,
                    f"Permanent Swap Accepted (Sem {sem})",
                    f"{staff.name} accepted your permanent timetable swap for Sem {sem}. "
                    f"Your {orig_req_subject.code} class is now every {target_tt.day} P{target_tt.period}, "
                    f"and {staff.name}'s {orig_target_subject.code} class is now every {req_tt.day} P{req_tt.period}.",
                    url="/staffs/my-timetable/",
                    notification_type='permanent_swap'
                )
                if swap_req.requester.email:
                    try:
                        send_mail(
                            f"Permanent Timetable Swap Accepted - Sem {sem}",
                            f"Hello {swap_req.requester.name},\n\n{staff.name} has accepted your permanent weekly timetable swap for Semester {sem} ({ay}).\n\n"
                            f"Updated Weekly Schedule:\n"
                            f"- You now teach {orig_req_subject.code} ({orig_req_subject.name}) on {target_tt.day} Period {target_tt.period}.\n"
                            f"- {staff.name} now teaches {orig_target_subject.code} ({orig_target_subject.name}) on {req_tt.day} Period {req_tt.period}.\n\n"
                            f"This update is now reflected across Master Timetable, Staff Timetables, Student Timetable, and Today's Schedule.",
                            settings.DEFAULT_FROM_EMAIL,
                            [swap_req.requester.email],
                            fail_silently=True
                        )
                    except Exception:
                        pass

                # Notify Timetable Incharge(s) (fallback to HOD if no TT Incharge is assigned)
                tt_incharges = list(Staff.objects.filter(is_active=True).filter(
                    Q(is_timetable_incharge=True) |
                    Q(role='Timetable Incharge') |
                    Q(secondary_roles__icontains='Timetable Incharge')
                ).distinct())
                if not tt_incharges:
                    tt_incharges = list(Staff.objects.filter(is_active=True).filter(
                        Q(role='HOD') | Q(secondary_roles__icontains='HOD')
                    ).distinct())

                tt_url = f"/staffs/hod/published-timetables/?academic_year={ay}&semester={sem}"
                tt_msg = (
                    f"Mutual permanent timetable swap applied for Sem {sem} ({ay}): "
                    f"{swap_req.requester.name} ({orig_req_subject.code}) moved from {req_tt.day} P{req_tt.period} "
                    f"to {target_tt.day} P{target_tt.period}; "
                    f"{staff.name} ({orig_target_subject.code}) moved from {target_tt.day} P{target_tt.period} "
                    f"to {req_tt.day} P{req_tt.period}."
                )
                for tt_ic in tt_incharges:
                    send_staff_notification(
                        tt_ic,
                        f"Permanent Timetable Swap Applied (Sem {sem})",
                        tt_msg,
                        url=tt_url,
                        notification_type='permanent_swap'
                    )
                    if tt_ic.email:
                        try:
                            send_mail(
                                f"Permanent Timetable Swap Applied - Sem {sem}",
                                f"Hello {tt_ic.name},\n\n{tt_msg}\n\nView Updated Master Timetable: http://127.0.0.1:8000{tt_url}",
                                settings.DEFAULT_FROM_EMAIL,
                                [tt_ic.email],
                                fail_silently=True
                            )
                        except Exception:
                            pass
            else:
                swap_req.status = 'Approved'
                swap_req.save()
                messages.success(request, f"You accepted the hour swap request with {swap_req.requester.name} ({swap_req.requester_date.strftime('%d-%b')} P{swap_req.requester_period} <-> {swap_req.target_date.strftime('%d-%b')} P{swap_req.target_period}).")
                
                send_staff_notification(
                    swap_req.requester, 
                    "Hour Swap Accepted", 
                    f"{staff.name} accepted your hour swap request ({swap_req.requester_date.strftime('%d-%b')} P{swap_req.requester_period} <-> {swap_req.target_date.strftime('%d-%b')} P{swap_req.target_period}).",
                    url="/staffs/hour-swap/manage/",
                    notification_type='hour_swap'
                )
                try:
                    send_mail(
                        "Hour Swap Request Accepted",
                        f"Hello {swap_req.requester.name},\n\n{staff.name} has accepted your hour swap request.\n\n"
                        f"Schedule updates:\n"
                        f"- {staff.name} will teach your Period {swap_req.requester_period} ({swap_req.requester_subject.name}) on {swap_req.requester_date}\n"
                        f"- You will teach {staff.name}'s Period {swap_req.target_period} ({swap_req.target_subject.name}) on {swap_req.target_date}\n",
                        settings.DEFAULT_FROM_EMAIL,
                        [swap_req.requester.email],
                        fail_silently=True
                    )
                except Exception:
                    pass

        elif action == 'reject':
            swap_req.status = 'Rejected'
            swap_req.rejection_reason = request.POST.get('rejection_reason', '')
            swap_req.save()
            is_perm = (swap_req.swap_type == 'permanent')
            notif_type = 'permanent_swap' if is_perm else 'hour_swap'
            notif_title = "Permanent Swap Rejected" if is_perm else "Hour Swap Rejected"
            notif_msg = (
                f"{staff.name} rejected your permanent timetable swap request (Sem {swap_req.semester})."
                if is_perm else
                f"{staff.name} rejected your hour swap request."
            )
            messages.success(request, f"You rejected the {'permanent timetable swap' if is_perm else 'hour swap'} request from {swap_req.requester.name}.")
            
            send_staff_notification(
                swap_req.requester, 
                notif_title, 
                notif_msg,
                url="/staffs/hour-swap/manage/" + ("?mode=permanent" if is_perm else ""),
                notification_type=notif_type
            )
            try:
                send_mail(
                    notif_title,
                    f"Hello {swap_req.requester.name},\n\n{staff.name} has rejected your {'permanent timetable swap' if is_perm else 'hour swap'} request.\nReason: {swap_req.rejection_reason}",
                    settings.DEFAULT_FROM_EMAIL,
                    [swap_req.requester.email],
                    fail_silently=True
                )
            except Exception:
                pass
            
        return redirect('staffs:incoming_hour_swaps')
        
    return render(request, 'staff/incoming_hour_swaps.html', {
        'staff': staff,
        'incoming_requests': incoming_requests,
        'history': history
    })



def _get_portfolio_summary_stats(staff):
    import datetime
    # Dynamic Visual Stats Calculations
    all_confs = staff.conferences.all()
    conf_attended_national = all_confs.filter(participation_type='Attended', national_international='National').count()
    conf_attended_international = all_confs.filter(participation_type='Attended', national_international='International').count()
    conf_conducted_national = all_confs.filter(participation_type='Presented', national_international='National').count()
    conf_conducted_international = all_confs.filter(participation_type='Presented', national_international='International').count()
    conf_total = all_confs.count()

    all_sems = staff.seminar_list.all()
    seminars_attended = all_sems.filter(event_type='Seminar', participation_role='Attended').exclude(title__icontains='symposi').count()
    seminars_conducted = all_sems.filter(event_type='Seminar', participation_role='Conducted').exclude(title__icontains='symposi').count()
    seminars_total = seminars_attended + seminars_conducted
    
    symposia_attended = all_sems.filter(title__icontains='symposi', participation_role='Attended').count()
    symposia_conducted = all_sems.filter(title__icontains='symposi', participation_role='Conducted').count()
    symposia_total = symposia_attended + symposia_conducted
    
    workshops_attended = all_sems.filter(event_type='Workshop', participation_role='Attended').count()
    workshops_conducted = all_sems.filter(event_type='Workshop', participation_role='Conducted').count()
    workshops_total = workshops_attended + workshops_conducted

    students_guided = staff.student_guided_list.all()
    pg_completed = students_guided.filter(degree_type='PG', status='Completed').count()
    pg_ongoing = students_guided.filter(degree_type='PG', status='Ongoing').count()
    
    guided_phd_completed = students_guided.filter(degree_type='PhD', status='Completed').count()
    guided_phd_ongoing = students_guided.filter(degree_type='PhD', status='Ongoing').count()
    active_phd = staff.supervised_scholars.filter(status='Ongoing').count()
    phd_completed = guided_phd_completed
    phd_ongoing = guided_phd_ongoing + active_phd

    # Calculate Guidance Percentages
    pg_total = pg_completed + pg_ongoing
    pg_completed_pct = round((pg_completed / pg_total * 100)) if pg_total > 0 else 0
    pg_ongoing_pct = round((pg_ongoing / pg_total * 100)) if pg_total > 0 else 0
    
    phd_total = phd_completed + phd_ongoing
    phd_completed_pct = round((phd_completed / phd_total * 100)) if phd_total > 0 else 0
    phd_ongoing_pct = round((phd_ongoing / phd_total * 100)) if phd_total > 0 else 0

    # Publication & Indexing Stats
    journals = staff.journals.all()
    journals_count = journals.count()
    scopus_count = journals.filter(is_scopus=True).count()
    wos_count = journals.filter(is_wos=True).count()
    sci_count = journals.filter(is_sci=True).count()
    scie_count = journals.filter(is_scie=True).count()
    ugc_count = journals.filter(is_ugc=True).count()

    books_count = staff.books.count()
    total_publications = journals_count + conf_conducted_national + conf_conducted_international + books_count

    # Patents & Research Projects
    patents = staff.patents.all()
    patents_count = patents.count()
    patents_granted = patents.filter(status='Granted').count()
    patents_published = patents.filter(status='Published').count()
    patents_applied = patents.filter(status='Applied').count()

    research_projects = staff.research_projects.all()
    projects_count = research_projects.count()
    projects_active = research_projects.filter(status='Ongoing').count()
    projects_completed = research_projects.filter(status='Completed').count()

    # Academic & Professional Stats
    qualifications_count = staff.qualifications.count()
    highest_qual = staff.qualifications.order_by('-year_completed').first()
    highest_degree_name = highest_qual.degree if highest_qual else "Faculty"

    awards_count = staff.award_list.count()
    memberships_count = staff.memberships.count()

    # Calculated Service / Experience (Years & Months)
    experience_years = 0
    experience_months = 0
    if staff.date_of_joining:
        today = datetime.date.today()
        total_months = (today.year - staff.date_of_joining.year) * 12 + (today.month - staff.date_of_joining.month)
        experience_years = max(0, total_months // 12)
        experience_months = max(0, total_months % 12)

    _comp = get_staff_profile_completion_data(staff)
    profile_completion_percentage = _comp['percentage']

    return {
        'conf_total': conf_total,
        'conf_attended_national': conf_attended_national,
        'conf_attended_international': conf_attended_international,
        'conf_conducted_national': conf_conducted_national,
        'conf_conducted_international': conf_conducted_international,
        'conf_attended_total': conf_attended_national + conf_attended_international,
        'conf_conducted_total': conf_conducted_national + conf_conducted_international,
        'seminars_total': seminars_total,
        'seminars_attended': seminars_attended,
        'seminars_conducted': seminars_conducted,
        'symposia_total': symposia_total,
        'symposia_attended': symposia_attended,
        'symposia_conducted': symposia_conducted,
        'workshops_total': workshops_total,
        'workshops_attended': workshops_attended,
        'workshops_conducted': workshops_conducted,
        'pg_completed': pg_completed,
        'pg_ongoing': pg_ongoing,
        'pg_total': pg_total,
        'phd_completed': phd_completed,
        'phd_ongoing': phd_ongoing,
        'phd_total': phd_total,
        'scholars_guided_total': phd_total + pg_total,
        'scholars_completed_total': phd_completed + pg_completed,
        'scholars_ongoing_total': phd_ongoing + pg_ongoing,
        'pg_completed_pct': pg_completed_pct,
        'pg_ongoing_pct': pg_ongoing_pct,
        'phd_completed_pct': phd_completed_pct,
        'phd_ongoing_pct': phd_ongoing_pct,
        'journals_count': journals_count,
        'scopus_count': scopus_count,
        'wos_count': wos_count,
        'sci_count': sci_count,
        'scie_count': scie_count,
        'sci_scie_total': sci_count + scie_count,
        'ugc_count': ugc_count,
        'books_count': books_count,
        'total_publications': total_publications,
        'patents_count': patents_count,
        'patents_granted': patents_granted,
        'patents_published': patents_published,
        'patents_applied': patents_applied,
        'projects_count': projects_count,
        'projects_active': projects_active,
        'projects_completed': projects_completed,
        'qualifications_count': qualifications_count,
        'highest_degree_name': highest_degree_name,
        'awards_count': awards_count,
        'memberships_count': memberships_count,
        'experience_years': experience_years,
        'experience_months': experience_months,
        'profile_completion_percentage': profile_completion_percentage,
    }

def staff_profile(request):
    """View to display the logged-in staff's profile."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    ctx = {'staff': staff, 'is_own_profile': True}
    ctx.update(_get_portfolio_summary_stats(staff))
    return render(request, 'staff/profile.html', ctx)

def view_faculty_profile(request, staff_id):
    """View to display a specific faculty member's profile, visible to other staff (e.g., HOD)."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    try:
        viewer = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    target_staff = get_object_or_404(Staff, staff_id=staff_id)

    ctx = {
        'staff': target_staff,
        'viewer': viewer,
        'is_own_profile': (viewer.staff_id == target_staff.staff_id)
    }
    ctx.update(_get_portfolio_summary_stats(target_staff))
    return render(request, 'staff/profile.html', ctx)


def staff_edit_profile(request):
    """View to edit staff professional profile."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    if request.method == 'POST':
        staff.address = request.POST.get('address', '')
        staff.mobile_number = request.POST.get('mobile_number', '') or None
        staff.blood_group = request.POST.get('blood_group', '') or None
        staff.gender = request.POST.get('gender', '') or None
        dob = request.POST.get('date_of_birth')
        staff.date_of_birth = dob if dob else None
        doj = request.POST.get('date_of_joining')
        staff.date_of_joining = doj if doj else None
        staff.specialization = request.POST.get('specialization', '')

        # Profile Picture Upload/Clear
        clear_photo = request.POST.get('clear_photo') == 'true'
        if clear_photo:
            if staff.photo:
                try:
                    staff.photo.delete(save=False)
                except Exception as e:
                    print(f"Error deleting old photo: {e}")
            staff.photo = None
        else:
            photo = request.FILES.get('photo')
            if photo:
                from django.core.exceptions import ValidationError
                from ssm.validators import validate_file_size
                try:
                    validate_file_size(photo)
                    if staff.photo:
                        try:
                            staff.photo.delete(save=False)
                        except Exception as e:
                            print(f"Error deleting old photo: {e}")
                    staff.photo = photo
                except ValidationError as e:
                    messages.error(request, f"Profile Picture: {e.message}")
                    return render(request, 'staff/staff_edit_profile.html', {'staff': staff})

        # Joining/Onboarding Documents
        joining_order = request.FILES.get('joining_order')
        if joining_order:
            staff.joining_order = joining_order
        appointment_order = request.FILES.get('appointment_order')
        if appointment_order:
            staff.appointment_order = appointment_order
        board_order = request.FILES.get('board_order')
        if board_order:
            staff.board_order = board_order
        joining_letter = request.FILES.get('joining_letter')
        if joining_letter:
            staff.joining_letter = joining_letter
        sslc_marksheet = request.FILES.get('sslc_marksheet')
        if sslc_marksheet:
            staff.sslc_marksheet = sslc_marksheet
        hsc_marksheet = request.FILES.get('hsc_marksheet')
        if hsc_marksheet:
            staff.hsc_marksheet = hsc_marksheet

        # New Fields
        staff.research_interests = request.POST.get('research_interests', '')
        staff.google_scholar_link = request.POST.get('google_scholar_link', '') or None
        staff.linkedin_link = request.POST.get('linkedin_link', '') or None
        staff.orcid_link = request.POST.get('orcid_link', '') or None
        staff.research_gate_link = request.POST.get('research_gate_link', '') or None

        staff.save()
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Staff', object_id=staff.staff_id, message='Updated profile details')
        messages.success(request, "Profile updated successfully.")
        return redirect('staffs:staff_profile')

    return render(request, 'staff/staff_edit_profile.html', {'staff': staff})

def _get_staff_for_portfolio(request):
    """Helper to get logged-in staff for portfolio views."""
    if 'staff_id' not in request.session:
        return None
    try:
        return get_object_or_404(Staff, staff_id=request.session['staff_id'])
    except Exception:
        return None


def staff_portfolio(request):
    """View to manage staff publications, awards, honours, and research guidance."""
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')

    if staff.role == 'Office Staff':
        messages.info(request, "Portfolio management is applicable only for teaching faculty.")
        return redirect('staffs:staff_profile')

    publications = staff.publication_list.all().order_by('-year', '-id')
    awards = staff.award_list.all().order_by('-year', '-id')
    students_guided = staff.student_guided_list.all().order_by('-year', '-id')
    
    # Combined Seminars, Workshops, Conferences & Symposia + FDP & Trainings
    all_seminar_entries = list(staff.seminar_list.all().order_by('-date_from', '-year', '-id'))

    academic_types = {'Conference', 'Seminar', 'Workshop', 'Symposia'}
    training_types = {'FDP', 'STTP', 'Summer/Winter School', 'Orientation Programme', 'Refresher Course / Training', 'Summer/Winter Orientation'}

    academic_events_attended = [e for e in all_seminar_entries if e.event_type in academic_types and e.participation_role == 'Attended']
    academic_events_conducted = [e for e in all_seminar_entries if e.event_type in academic_types and e.participation_role == 'Conducted']

    training_events_attended = [e for e in all_seminar_entries if e.event_type in training_types and e.participation_role == 'Attended']
    training_events_conducted = [e for e in all_seminar_entries if e.event_type in training_types and e.participation_role == 'Conducted']

    # Segregated breakdown counts for Academic & Training events
    academic_attended_counts = {
        'seminars': sum(1 for e in academic_events_attended if e.event_type == 'Seminar'),
        'workshops': sum(1 for e in academic_events_attended if e.event_type == 'Workshop'),
        'conferences': sum(1 for e in academic_events_attended if e.event_type == 'Conference'),
        'symposia': sum(1 for e in academic_events_attended if e.event_type == 'Symposia'),
    }
    academic_conducted_counts = {
        'seminars': sum(1 for e in academic_events_conducted if e.event_type == 'Seminar'),
        'workshops': sum(1 for e in academic_events_conducted if e.event_type == 'Workshop'),
        'conferences': sum(1 for e in academic_events_conducted if e.event_type == 'Conference'),
        'symposia': sum(1 for e in academic_events_conducted if e.event_type == 'Symposia'),
    }

    training_attended_counts = {
        'fdp': sum(1 for e in training_events_attended if e.event_type == 'FDP'),
        'sttp': sum(1 for e in training_events_attended if e.event_type == 'STTP'),
        'school': sum(1 for e in training_events_attended if 'School' in e.event_type),
        'orientation_refresher': sum(1 for e in training_events_attended if any(k in e.event_type for k in ['Orientation', 'Refresher'])),
    }
    training_conducted_counts = {
        'fdp': sum(1 for e in training_events_conducted if e.event_type == 'FDP'),
        'sttp': sum(1 for e in training_events_conducted if e.event_type == 'STTP'),
        'school': sum(1 for e in training_events_conducted if 'School' in e.event_type),
        'orientation_refresher': sum(1 for e in training_events_conducted if any(k in e.event_type for k in ['Orientation', 'Refresher'])),
    }

    # Legacy models
    conferences = staff.conferences.filter(participation_type='Presented').order_by('-year_of_publication', '-created_at')
    attended_conferences = staff.conferences.filter(participation_type='Attended').order_by('-year_of_publication', '-created_at')
    journals = staff.journals.all().order_by('-published_year', '-created_at')
    books = staff.books.all().order_by('-year_of_publication', '-created_at')
    
    qualifications = staff.qualifications.all().order_by('-year_completed', '-id')
    designations = staff.past_designations.filter(is_additional=False).order_by('-from_date', '-id')
    additional_posts = staff.past_designations.filter(is_additional=True).order_by('-from_date', '-id')
    memberships = staff.memberships.all().order_by('-year', '-id')
    patents = staff.patents.all().order_by('-application_year', '-created_at')
    research_projects = staff.research_projects.all().order_by('-start_date', '-id')
    nptel_certificates = staff.nptel_certificates.all().order_by('-created_at', '-id')

    # Dynamic PhD Scholar Guidance — auto-fetched from ResearchScholarProfile.supervisor FK
    from students.models import PhDProgress
    stage_map = dict(PhDProgress.CURRENT_STAGE_CHOICES)

    supervised_scholars_raw = staff.supervised_scholars.select_related(
        'student', 'student__phd_progress', 'student__personalinfo'
    ).all()

    phd_scholars_data = []
    for profile in supervised_scholars_raw:
        student = profile.student
        try:
            progress = student.phd_progress
            current_stage_key = progress.current_stage
            current_stage_label = stage_map.get(current_stage_key, current_stage_key)
            stats = progress.progress_stats
        except AttributeError:
            progress = None
            current_stage_key = 'RAC_REVIEW'
            current_stage_label = 'RAC Review'
            stats = {}

        photo = None
        if hasattr(student, 'studentdocuments') and student.studentdocuments and student.studentdocuments.student_photo:
            photo = student.studentdocuments.student_photo

        phd_scholars_data.append({
            'profile': profile,
            'student': student,
            'name': student.student_name,
            'roll_number': student.roll_number,
            'photo': photo,
            'scholar_type': profile.scholar_type or 'PhD Scholar',
            'admission_date': profile.admission_date,
            'completion_year': profile.completion_year,
            'status': profile.status,
            'current_stage_label': current_stage_label,
            'stats': stats,
            'overall_percent': stats.get('overall_percent', 0),
            'is_completed': (current_stage_key == 'COMPLETED' or profile.status == 'Completed'),
        })

    ctx = {
        'staff': staff,
        'publications': publications,
        'awards': awards,
        'seminars': all_seminar_entries,
        'academic_events_attended': academic_events_attended,
        'academic_events_conducted': academic_events_conducted,
        'training_events_attended': training_events_attended,
        'training_events_conducted': training_events_conducted,
        'academic_attended_counts': academic_attended_counts,
        'academic_conducted_counts': academic_conducted_counts,
        'training_attended_counts': training_attended_counts,
        'training_conducted_counts': training_conducted_counts,
        'students_guided': students_guided,
        'phd_scholars': phd_scholars_data,
        'conferences': conferences,
        'attended_conferences': attended_conferences,
        'journals': journals,
        'books': books,
        'qualifications': qualifications,
        'designations': designations,
        'additional_posts': additional_posts,
        'memberships': memberships,
        'patents': patents,
        'research_projects': research_projects,
        'nptel_certificates': nptel_certificates,
    }
    ctx.update(_get_portfolio_summary_stats(staff))
    return render(request, 'staff/staff_portfolio.html', ctx)


def generate_biodata_pdf(request):
    """View to generate a printable PDF of a staff member's biodata."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    target_staff_id = request.GET.get('staff_id')
    try:
        if target_staff_id:
            staff = Staff.objects.get(staff_id=target_staff_id)
        else:
            staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    publications = staff.publication_list.all()
    awards = staff.award_list.all()
    seminars = staff.seminar_list.all()
    students_guided = staff.student_guided_list.all()
    
    # New Models
    conferences = staff.conferences.all().order_by('-year_of_publication', '-created_at')
    journals = staff.journals.all().order_by('-published_year', '-created_at')
    books = staff.books.all().order_by('-year_of_publication', '-created_at')
    
    qualifications = staff.qualifications.all().order_by('-year_completed')
    designations = staff.past_designations.all()
    memberships = staff.memberships.all()
    patents = staff.patents.all().order_by('-application_year', '-created_at')
    research_projects = staff.research_projects.all()
    nptel_certificates = staff.nptel_certificates.all().order_by('-created_at', '-id')

    # Dynamic PhD Scholar Guidance
    from students.models import PhDProgress
    stage_map = dict(PhDProgress.CURRENT_STAGE_CHOICES)

    supervised_scholars_raw = staff.supervised_scholars.select_related(
        'student', 'student__phd_progress', 'student__personalinfo'
    ).all()

    phd_scholars_data = []
    for profile in supervised_scholars_raw:
        student = profile.student
        try:
            progress = student.phd_progress
            current_stage_key = progress.current_stage
            current_stage_label = stage_map.get(current_stage_key, current_stage_key)
        except AttributeError:
            current_stage_label = 'RAC Review'

        phd_scholars_data.append({
            'roll_number': student.roll_number,
            'name': student.student_name,
            'scholar_type': profile.get_scholar_type_display() if hasattr(profile, 'get_scholar_type_display') else profile.scholar_type,
            'admission_date': profile.admission_date,
            'status': profile.status,
            'current_stage_label': current_stage_label,
        })

    # Photo handling for PDF (base64 encoded so remote storages like Cloudflare R2 / S3 work seamlessly)
    staff_photo_b64 = None
    if staff.photo:
        try:
            with staff.photo.open('rb') as f:
                photo_bytes = f.read()
            import mimetypes
            import base64
            mime_type, _ = mimetypes.guess_type(staff.photo.name)
            if not mime_type:
                mime_type = 'image/jpeg'
            staff_photo_b64 = f"data:{mime_type};base64,{base64.b64encode(photo_bytes).decode('utf-8')}"
        except Exception:
            try:
                staff_photo_b64 = staff.photo.url
            except Exception:
                staff_photo_b64 = None

    context = {
        'staff': staff,
        'staff_photo_b64': staff_photo_b64,
        'publications': publications,
        'awards': awards,
        'seminars': seminars,
        'students_guided': students_guided,
        'phd_scholars': phd_scholars_data,
        'conferences': conferences,
        'journals': journals,
        'books': books,
        'qualifications': qualifications,
        'designations': designations,
        'memberships': memberships,
        'patents': patents,
        'research_projects': research_projects,
        'nptel_certificates': nptel_certificates,
    }

    from django.template.loader import get_template
    from django.http import HttpResponse
    from xhtml2pdf import pisa

    template_path = 'staff/staff_biodata_template.html'
    template = get_template(template_path)
    html = template.render(context)

    response = HttpResponse(content_type='application/pdf')
    filename = f"{staff.name.replace(' ', '_')}_BioData.pdf"
    response['Content-Disposition'] = f'attachment; filename="{filename}"'

    pisa_status = pisa.CreatePDF(html, dest=response)
    if pisa_status.err:
        return HttpResponse('We had some errors <pre>' + html + '</pre>')
    return response


def portfolio_add_publication(request):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    if request.method == 'POST':
        StaffPublication.objects.create(
            staff=staff,
            title=request.POST.get('title', '').strip(),
            venue_or_journal=request.POST.get('venue_or_journal', '').strip(),
            year=request.POST.get('year', '').strip(),
            pub_type=request.POST.get('pub_type', 'Journal'),
        )
        from .utils import log_audit
        log_audit(request, 'create', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Publication', message='Added new publication')
        messages.success(request, "Publication added.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'publication', 'item': None, 'title': 'Add Publication',
    })


def portfolio_edit_publication(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffPublication, pk=pk, staff=staff)
    if request.method == 'POST':
        item.title = request.POST.get('title', '').strip()
        item.venue_or_journal = request.POST.get('venue_or_journal', '').strip()
        item.year = request.POST.get('year', '').strip()
        item.pub_type = request.POST.get('pub_type', 'Journal')
        item.save()
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Publication', object_id=str(item.pk), message='Updated publication')
        messages.success(request, "Publication updated.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'publication', 'item': item, 'title': 'Edit Publication',
    })


def portfolio_delete_publication(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffPublication, pk=pk, staff=staff)
    if request.method == 'POST':
        item.delete()
        from .utils import log_audit
        log_audit(request, 'delete', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Publication', object_id=str(pk), message='Deleted publication')
        messages.success(request, "Publication removed.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_confirm_delete.html', {
        'staff': staff, 'item': item, 'item_label': item.title, 'cancel_url': 'staffs:staff_portfolio',
    })


def portfolio_add_award(request):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    if request.method == 'POST':
        item = StaffAwardHonour.objects.create(
            title=request.POST.get('title', '').strip(),
            awarded_by=request.POST.get('awarded_by', '').strip(),
            description=request.POST.get('description', '').strip(),
            year=request.POST.get('year', '').strip(),
            category=request.POST.get('category', 'Award'),
            supporting_document=request.FILES.get('supporting_document'),
        )
        item.staff.add(staff)
        from .utils import log_audit
        log_audit(request, 'create', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Award', message='Added new award/honour')
        messages.success(request, "Entry added.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'award', 'item': None, 'title': 'Add Award / Honour / Membership',
    })


def portfolio_edit_award(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffAwardHonour, pk=pk, staff=staff)
    if request.method == 'POST':
        item.title = request.POST.get('title', '').strip()
        item.awarded_by = request.POST.get('awarded_by', '').strip()
        item.description = request.POST.get('description', '').strip()
        item.year = request.POST.get('year', '').strip()
        item.category = request.POST.get('category', 'Award')
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
        item.save()
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Award', object_id=str(item.pk), message='Updated award/honour')
        messages.success(request, "Entry updated.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'award', 'item': item, 'title': 'Edit Award / Honour / Membership',
    })


def portfolio_add_seminar(request):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    if request.method == 'POST':
        sem = StaffSeminar(
            title=request.POST.get('title', '').strip(),
            event_type=request.POST.get('event_type', 'Seminar'),
            venue_or_description=request.POST.get('venue_or_description', '').strip(),
            organized_by=request.POST.get('organized_by', '').strip(),
            sponsoring_agency=request.POST.get('sponsoring_agency', '').strip(),
            national_international=request.POST.get('national_international', 'National'),
            proceedings_title=request.POST.get('proceedings_title', '').strip(),
            date_from=request.POST.get('date_from') or None,
            date_to=request.POST.get('date_to') or None,
            year=request.POST.get('year', '').strip(),
            supporting_document=request.FILES.get('supporting_document'),
            order_certificate=request.FILES.get('order_certificate'),
            mode=request.POST.get('mode', 'Offline'),
            participation_role=request.POST.get('participation_role', 'Attended'),
        )
        sem._temp_staff_id = staff.staff_id
        sem.save()
        
        # Link co-authors
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        sem.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'create', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Seminar', message='Added new seminar/workshop/event entry')
        messages.success(request, "Event entry added successfully.")
        return redirect('staffs:staff_portfolio')
        
    all_staffs = Staff.objects.all().order_by('name')
    initial_event_type = request.GET.get('event_type', 'Seminar')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'seminar', 'item': None, 'title': 'Add Seminar / Workshop / Conference / Symposia / Training', 'all_staffs': all_staffs, 'initial_event_type': initial_event_type,
    })


def portfolio_edit_seminar(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    sem = get_object_or_404(StaffSeminar, pk=pk)
    if request.method == 'POST':
        sem.title = request.POST.get('title', '').strip()
        sem.event_type = request.POST.get('event_type', 'Seminar')
        sem.venue_or_description = request.POST.get('venue_or_description', '').strip()
        sem.organized_by = request.POST.get('organized_by', '').strip()
        sem.sponsoring_agency = request.POST.get('sponsoring_agency', '').strip()
        sem.national_international = request.POST.get('national_international', 'National')
        sem.proceedings_title = request.POST.get('proceedings_title', '').strip()
        sem.date_from = request.POST.get('date_from') or None
        sem.date_to = request.POST.get('date_to') or None
        sem.year = request.POST.get('year', '').strip()
        sem.mode = request.POST.get('mode', 'Offline')
        sem.participation_role = request.POST.get('participation_role', 'Attended')
        
        if 'supporting_document' in request.FILES:
            sem.supporting_document = request.FILES['supporting_document']
        if 'order_certificate' in request.FILES:
            sem.order_certificate = request.FILES['order_certificate']
            
        sem.save()
        
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        sem.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Seminar', object_id=str(sem.pk), message='Updated seminar/event entry')
        messages.success(request, "Event entry updated successfully.")
        return redirect('staffs:staff_portfolio')
        
    all_staffs = Staff.objects.all().order_by('name')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'seminar', 'item': sem, 'title': 'Edit Event Entry', 'all_staffs': all_staffs,
    })

# --- New Portfolio Views (Conferences, Journals, Books) ---

def _get_guided_scholars_for_staff(staff):
    """
    Helper to fetch ONLY students/scholars guided by or assigned to this staff member:
    1. Current & Completed PhD Scholars supervised by staff (ResearchScholarProfile).
    2. PhD Scholars where staff is a RAC Committee Member (RACMember).
    3. All Guided Students recorded in StaffStudentGuided (both Previous and Current PG/PhD).
    """
    from students.models import Student, ResearchScholarProfile, RACMember
    from django.db.models import Q
    guided_scholars = []
    seen_pks = set()

    # 1. PhD Scholars supervised by this staff (Current & Completed)
    for profile in staff.supervised_scholars.select_related('student').all():
        student = profile.student
        if student and student.pk not in seen_pks:
            seen_pks.add(student.pk)
            guided_scholars.append({
                'pk': student.pk,
                'student_name': student.student_name,
                'roll_number': student.roll_number or '',
                'type': f"PhD Scholar ({profile.status})",
                'status': profile.status
            })

    # 2. PhD Scholars where staff is a RAC Committee Member
    rac_memberships = RACMember.objects.filter(staff=staff).select_related('scholar')
    for rac in rac_memberships:
        student = rac.scholar
        if student and student.pk not in seen_pks:
            seen_pks.add(student.pk)
            status = 'Ongoing'
            if hasattr(student, 'scholar_profile') and student.scholar_profile:
                status = student.scholar_profile.status
            guided_scholars.append({
                'pk': student.pk,
                'student_name': student.student_name,
                'roll_number': student.roll_number or '',
                'type': f"PhD Scholar (RAC Member - {status})",
                'status': status
            })

    # 3. Students guided by this staff (from StaffStudentGuided - Previous & Current)
    for g in staff.student_guided_list.all():
        stu_match = None
        if g.roll_number and g.roll_number.strip():
            stu_match = Student.objects.filter(roll_number__iexact=g.roll_number.strip()).first()
        if not stu_match and g.student_name and g.student_name.strip():
            stu_match = Student.objects.filter(student_name__iexact=g.student_name.strip()).first()

        if stu_match and g.roll_number and g.roll_number.strip() and stu_match.roll_number != g.roll_number.strip():
            if not Student.objects.filter(roll_number__iexact=g.roll_number.strip()).exclude(pk=stu_match.pk).exists():
                stu_match.roll_number = g.roll_number.strip()
                stu_match.save()

        # If no Student object exists yet for this guided student, get or create a lightweight Student record
        if not stu_match:
            roll_val = g.roll_number.strip() if (g.roll_number and g.roll_number.strip()) else f"GS{g.pk:04d}"
            stu_match, _ = Student.objects.get_or_create(
                roll_number=roll_val,
                defaults={
                    'student_name': g.student_name.strip() if g.student_name else 'Guided Student',
                    'current_semester': 8 if g.degree_type == 'PG' else 10,
                    'program_level': g.degree_type or 'PG',
                }
            )

        if stu_match and stu_match.pk not in seen_pks:
            seen_pks.add(stu_match.pk)
            spec_str = f" - {g.specialization}" if g.specialization else ""
            guided_scholars.append({
                'pk': stu_match.pk,
                'student_name': stu_match.student_name,
                'roll_number': g.roll_number.strip() if (g.roll_number and g.roll_number.strip()) else (stu_match.roll_number or ''),
                'type': f"{g.degree_type}{spec_str} ({g.status})",
                'status': g.status
            })

    return guided_scholars

def _save_item_students(item, request):
    co_students = request.POST.getlist('co_students') or request.POST.getlist('student') or request.POST.getlist('students')
    selected_students = []
    from students.models import Student
    for sid in co_students:
        if sid:
            try:
                stu = Student.objects.get(pk=sid)
                if stu not in selected_students:
                    selected_students.append(stu)
            except (Student.DoesNotExist, ValueError):
                pass
    item.student = selected_students[0] if selected_students else None
    item.save()
    if hasattr(item, 'students'):
        item.students.set(selected_students)

def _get_item_student_pks(item):
    if not item:
        return set()
    if hasattr(item, 'students') and item.students.exists():
        return set(item.students.values_list('pk', flat=True))
    if item.student:
        return {item.student.pk}
    return set()

def portfolio_add_conference(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    
    if request.method == 'POST':
        from .models import ConferenceParticipation
        item = ConferenceParticipation(
            participation_type=request.POST.get('participation_type', 'Presented'),
            national_international=request.POST.get('national_international', 'National'),
            author_name=request.POST.get('author_name', '').strip(),
            year_of_publication=request.POST.get('year_of_publication', ''),
            title_of_paper=request.POST.get('title_of_paper', ''),
            title_of_proceedings=request.POST.get('title_of_proceedings', ''),
            date_from=request.POST.get('date_from') or None,
            date_to=request.POST.get('date_to') or None,
            location=request.POST.get('location', ''),
            page_numbers_from=request.POST.get('page_numbers_from', ''),
            page_numbers_to=request.POST.get('page_numbers_to', ''),
            place_of_publication=request.POST.get('place_of_publication', ''),
            publisher_proceedings=request.POST.get('publisher_proceedings', ''),
            supporting_document=request.FILES.get('supporting_document'),
        )
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Link co-authors and preserve custom author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
            item.save()
        item.staff.set(selected_staffs)
        
        messages.success(request, "Conference entry added successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'conference', 'item': None, 'title': 'Add Conference Participation', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': set(),
    })

def portfolio_add_journal(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')

    if request.method == 'POST':
        from .models import JournalPublication
        item = JournalPublication(
            national_international=request.POST.get('national_international', 'National'),
            published_month=request.POST.get('published_month', ''),
            published_year=request.POST.get('published_year', ''),
            author_name=request.POST.get('author_name', '').strip(),
            title_of_paper=request.POST.get('title_of_paper', ''),
            journal_name=request.POST.get('journal_name', ''),
            volume_number=request.POST.get('volume_number', ''),
            issue_number=request.POST.get('issue_number', ''),
            year_of_publication_doi=request.POST.get('year_of_publication_doi', ''),
            page_numbers_from=request.POST.get('page_numbers_from', ''),
            page_numbers_to=request.POST.get('page_numbers_to', ''),
            is_scopus=request.POST.get('is_scopus') == 'on',
            is_wos=request.POST.get('is_wos') == 'on',
            is_sci=request.POST.get('is_sci') == 'on',
            is_scie=request.POST.get('is_scie') == 'on',
            is_ugc=request.POST.get('is_ugc') == 'on',
            supporting_document=request.FILES.get('supporting_document'),
        )
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Link co-authors and preserve custom author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
            item.save()
        item.staff.set(selected_staffs)
                
        messages.success(request, "Journal publication added successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'journal', 'item': None, 'title': 'Add Journal Publication', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': set(),
    })

def portfolio_add_book(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')

    if request.method == 'POST':
        from .models import BookPublication
        item = BookPublication(
            type=request.POST.get('type', 'Book'),
            author_name=request.POST.get('author_name', '').strip(),
            title_of_book=request.POST.get('title_of_book', ''),
            publisher_name=request.POST.get('publisher_name', ''),
            publisher_address=request.POST.get('publisher_address', ''),
            isbn_issn_number=request.POST.get('isbn_issn_number', ''),
            page_numbers_from=request.POST.get('page_numbers_from', ''),
            page_numbers_to=request.POST.get('page_numbers_to', ''),
            month_of_publication=request.POST.get('month_of_publication', ''),
            year_of_publication=request.POST.get('year_of_publication', ''),
            url_address=request.POST.get('url_address') or None,
            supporting_document=request.FILES.get('supporting_document'),
        )
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Link co-authors and preserve custom author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
            item.save()
        item.staff.set(selected_staffs)
                
        messages.success(request, "Book/Article entry added successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'book', 'item': None, 'title': 'Add Book / Article', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': set(),
    })

from .forms import StaffQualificationForm, StaffPastDesignationForm, StaffMembershipForm, StaffResearchProjectForm, StaffNPTELCertificateForm

def portfolio_add_research_project(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    
    if request.method == 'POST':
        form = StaffResearchProjectForm(request.POST, request.FILES)
        if form.is_valid():
            project = form.save(commit=False)
            project.staff = staff
            project.save()
            messages.success(request, "Research Project added successfully.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffResearchProjectForm()
        
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Add Research Project'
    })

def portfolio_edit_research_project(request, pk):
    from .models import StaffResearchProject
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffResearchProject, pk=pk, staff=staff)
    if request.method == 'POST':
        form = StaffResearchProjectForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, "Research Project updated successfully.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffResearchProjectForm(instance=item)
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Edit Research Project'
    })


def portfolio_add_nptel(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')

    if request.method == 'POST':
        form = StaffNPTELCertificateForm(request.POST, request.FILES)
        if form.is_valid():
            cert = form.save(commit=False)
            cert.staff = staff
            cert.save()
            messages.success(request, "NPTEL certificate added successfully.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffNPTELCertificateForm()

    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Add NPTEL Certificate'
    })


def portfolio_edit_nptel(request, pk):
    from .models import StaffNPTELCertificate
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffNPTELCertificate, pk=pk, staff=staff)
    if request.method == 'POST':
        form = StaffNPTELCertificateForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, "NPTEL certificate updated successfully.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffNPTELCertificateForm(instance=item)
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Edit NPTEL Certificate'
    })

def portfolio_add_qualification(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    
    if request.method == 'POST':
        form = StaffQualificationForm(request.POST, request.FILES)
        if form.is_valid():
            qual = form.save(commit=False)
            qual.staff = staff
            qual.approval_status = 'Approved'
            qual.save()
            messages.success(request, "Qualification added successfully.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffQualificationForm()
        
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Add Qualification'
    })

def portfolio_edit_qualification(request, pk):
    from .models import StaffQualification
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffQualification, pk=pk, staff=staff)
    if request.method == 'POST':
        form = StaffQualificationForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            qual = form.save(commit=False)
            qual.approval_status = 'Approved'
            qual.save()
            messages.success(request, "Qualification updated.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffQualificationForm(instance=item)
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Edit Qualification'
    })

def sync_staff_additional_designation(staff_member):
    """
    Sync both primary designation and additional posts based on approved Present designations.
    """
    # 1. Sync Primary Designation (is_additional=False)
    latest_present_primary = staff_member.past_designations.filter(
        approval_status='Approved',
        to_date__isnull=True,
        is_additional=False
    ).order_by('-from_date', '-id').first()

    if latest_present_primary:
        staff_member.designation = latest_present_primary.designation
    else:
        staff_member.designation = ''  # No approved present designation → clear it

    # 2. Sync Additional Designation (is_additional=True)
    latest_present_additional = staff_member.past_designations.filter(
        approval_status='Approved',
        to_date__isnull=True,
        is_additional=True
    ).order_by('-from_date', '-id').first()

    if latest_present_additional:
        staff_member.additional_designation = latest_present_additional.designation
    else:
        staff_member.additional_designation = None

    staff_member.save(update_fields=['designation', 'additional_designation'])


def portfolio_add_designation(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    is_additional = request.GET.get('type') == 'additional'
    if request.method == 'POST':
        form = StaffPastDesignationForm(request.POST, request.FILES)
        if form.is_valid():
            des = form.save(commit=False)
            des.staff = staff
            des.approval_status = 'Pending' if not des.to_date else 'Approved'
            des.is_additional = is_additional
            des.save()
            sync_staff_additional_designation(staff)
            messages.success(request, "Designation added.")
            return redirect('staffs:staff_portfolio')
    else:
        initial_data = {}
        if request.GET.get('type') == 'additional':
            initial_data['is_present'] = True
        form = StaffPastDesignationForm(initial=initial_data)
    
    title = 'Add Additional Post' if request.GET.get('type') == 'additional' else 'Add Designation'
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': title
    })

def portfolio_edit_designation(request, pk):
    from .models import StaffPastDesignation
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffPastDesignation, pk=pk, staff=staff)
    if request.method == 'POST':
        form = StaffPastDesignationForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            des = form.save(commit=False)
            des.approval_status = 'Pending' if not des.to_date else 'Approved'
            des.save()
            sync_staff_additional_designation(staff)
            messages.success(request, "Designation updated.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffPastDesignationForm(instance=item)
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Edit Designation'
    })

def portfolio_add_membership(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    if request.method == 'POST':
        form = StaffMembershipForm(request.POST, request.FILES)
        if form.is_valid():
            mem = form.save(commit=False)
            mem.staff = staff
            mem.save()
            messages.success(request, "Membership added.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffMembershipForm()
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Add Membership'
    })

def portfolio_edit_membership(request, pk):
    from .models import StaffMembership
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffMembership, pk=pk, staff=staff)
    if request.method == 'POST':
        form = StaffMembershipForm(request.POST, request.FILES, instance=item)
        if form.is_valid():
            form.save()
            messages.success(request, "Membership updated.")
            return redirect('staffs:staff_portfolio')
    else:
        form = StaffMembershipForm(instance=item)
    return render(request, 'staff/portfolio_generic_form.html', {
        'staff': staff, 'form': form, 'title': 'Edit Membership'
    })


def portfolio_delete_entry(request, model_name, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')
    
    from .models import ConferenceParticipation, JournalPublication, BookPublication, StaffAwardHonour, StaffSeminar, StaffStudentGuided, StaffPublication, StaffQualification, StaffPastDesignation, StaffMembership, StaffPatent, StaffResearchProject, StaffNPTELCertificate
    
    model_map = {
        'conference': ConferenceParticipation,
        'journal': JournalPublication,
        'book': BookPublication,
        'award': StaffAwardHonour,
        'seminar': StaffSeminar,
        'student_guided': StaffStudentGuided,
        'qualification': StaffQualification,
        'designation': StaffPastDesignation,
        'membership': StaffMembership,
        'patent': StaffPatent,
        'research_project': StaffResearchProject,
        'nptel': StaffNPTELCertificate,
    }
    
    ModelClass = model_map.get(model_name)
    if ModelClass:
        item = get_object_or_404(ModelClass, pk=pk, staff=staff)
        if model_name in ['journal', 'book', 'conference', 'seminar', 'patent'] and item.staff.count() > 1:
            item.staff.remove(staff)
        else:
            item.delete()
        if model_name == 'designation':
            sync_staff_additional_designation(staff)
        messages.success(request, "Entry deleted.")
    
    return redirect('staffs:staff_portfolio')

def portfolio_add_patent(request):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')

    if request.method == 'POST':
        from .models import StaffPatent
        item = StaffPatent(
            title=request.POST.get('title', '').strip(),
            application_number=request.POST.get('application_number', '').strip(),
            patent_type=request.POST.get('patent_type', 'Indian'),
            status=request.POST.get('status', 'Applied'),
            application_year=request.POST.get('application_year', '').strip(),
            grant_year=request.POST.get('grant_year', '').strip(),
            inventors=request.POST.get('inventors', '').strip(),
            funding_agency=request.POST.get('funding_agency', '').strip(),
            description=request.POST.get('description', '').strip(),
        )
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Link co-inventors and preserve inventors field
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.inventors:
            item.inventors = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
            item.save()
        item.staff.set(selected_staffs)
        
        messages.success(request, "Patent added successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'patent', 'item': None, 'title': 'Add Patent', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': set(),
    })


def portfolio_edit_patent(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff: return redirect('staffs:stafflogin')

    from .models import StaffPatent
    item = get_object_or_404(StaffPatent, pk=pk, staff=staff)

    if request.method == 'POST':
        item.title = request.POST.get('title', '').strip()
        item.application_number = request.POST.get('application_number', '').strip()
        item.patent_type = request.POST.get('patent_type', 'Indian')
        item.status = request.POST.get('status', 'Applied')
        item.application_year = request.POST.get('application_year', '').strip()
        item.grant_year = request.POST.get('grant_year', '').strip()
        item.inventors = request.POST.get('inventors', '').strip()
        item.funding_agency = request.POST.get('funding_agency', '').strip()
        item.description = request.POST.get('description', '').strip()

        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Update co-inventors and inventors field
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.inventors:
            item.inventors = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
        item.save()
        item.staff.set(selected_staffs)
        
        messages.success(request, "Patent updated successfully.")
        return redirect('staffs:staff_portfolio')

    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'patent', 'item': item, 'title': 'Edit Patent', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': _get_item_student_pks(item),
    })


def portfolio_edit_conference(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    
    from .models import ConferenceParticipation
    item = get_object_or_404(ConferenceParticipation, pk=pk, staff=staff)
    
    if request.method == 'POST':
        item.participation_type = request.POST.get('participation_type', 'Presented')
        item.national_international = request.POST.get('national_international', 'National')
        item.author_name = request.POST.get('author_name', '').strip()
        item.year_of_publication = request.POST.get('year_of_publication', '').strip()
        item.title_of_paper = request.POST.get('title_of_paper', '').strip()
        item.title_of_proceedings = request.POST.get('title_of_proceedings', '').strip()
        item.date_from = request.POST.get('date_from') or None
        item.date_to = request.POST.get('date_to') or None
        item.location = request.POST.get('location', '').strip()
        item.page_numbers_from = request.POST.get('page_numbers_from', '').strip()
        item.page_numbers_to = request.POST.get('page_numbers_to', '').strip()
        item.place_of_publication = request.POST.get('place_of_publication', '').strip()
        item.publisher_proceedings = request.POST.get('publisher_proceedings', '').strip()
        
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
            
        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Link co-authors and preserve author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
        item.save()
        item.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, 
                  object_type='Conference', object_id=str(item.pk), message='Updated conference entry')
        messages.success(request, "Conference entry updated successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'conference', 'item': item, 'title': 'Edit Conference Participation', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': _get_item_student_pks(item),
    })


def portfolio_edit_journal(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    
    from .models import JournalPublication
    item = get_object_or_404(JournalPublication, pk=pk, staff=staff)
    
    if request.method == 'POST':
        item.national_international = request.POST.get('national_international', 'National')
        item.published_month = request.POST.get('published_month', '').strip()
        item.published_year = request.POST.get('published_year', '').strip()
        item.author_name = request.POST.get('author_name', '').strip()
        item.title_of_paper = request.POST.get('title_of_paper', '').strip()
        item.journal_name = request.POST.get('journal_name', '').strip()
        item.volume_number = request.POST.get('volume_number', '').strip()
        item.issue_number = request.POST.get('issue_number', '').strip()
        item.year_of_publication_doi = request.POST.get('year_of_publication_doi', '').strip()
        item.page_numbers_from = request.POST.get('page_numbers_from', '').strip()
        item.page_numbers_to = request.POST.get('page_numbers_to', '').strip()
        item.is_scopus = request.POST.get('is_scopus') == 'on'
        item.is_wos = request.POST.get('is_wos') == 'on'
        item.is_sci = request.POST.get('is_sci') == 'on'
        item.is_scie = request.POST.get('is_scie') == 'on'
        item.is_ugc = request.POST.get('is_ugc') == 'on'
        
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']

        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Update ManyToMany co-authors and preserve author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
        item.save()
        item.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, 
                  object_type='Journal', object_id=str(item.pk), message='Updated journal publication')
        messages.success(request, "Journal publication updated successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'journal', 'item': item, 'title': 'Edit Journal Publication', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': _get_item_student_pks(item),
    })


def portfolio_edit_book(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    
    from .models import BookPublication
    item = get_object_or_404(BookPublication, pk=pk, staff=staff)
    
    if request.method == 'POST':
        item.type = request.POST.get('type', 'Book')
        item.author_name = request.POST.get('author_name', '').strip()
        item.title_of_book = request.POST.get('title_of_book', '').strip()
        item.publisher_name = request.POST.get('publisher_name', '').strip()
        item.publisher_address = request.POST.get('publisher_address', '').strip()
        item.isbn_issn_number = request.POST.get('isbn_issn_number', '').strip()
        item.page_numbers_from = request.POST.get('page_numbers_from', '').strip()
        item.page_numbers_to = request.POST.get('page_numbers_to', '').strip()
        item.month_of_publication = request.POST.get('month_of_publication', '').strip()
        item.year_of_publication = request.POST.get('year_of_publication', '').strip()
        item.url_address = request.POST.get('url_address') or None
        
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']

        item._temp_staff_id = staff.staff_id
        item.save()
        _save_item_students(item, request)
        
        # Update ManyToMany co-authors and preserve author_name
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        if not item.author_name:
            item.author_name = ", ".join([f"{s.salutation} {s.name}".strip() for s in selected_staffs])
        item.save()
        item.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, 
                  object_type='Book', object_id=str(item.pk), message='Updated book/article entry')
        messages.success(request, "Book/Article entry updated successfully.")
        return redirect('staffs:staff_portfolio')
    
    all_staffs = Staff.objects.all().order_by('name')
    guided_scholars = _get_guided_scholars_for_staff(staff)
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'book', 'item': item, 'title': 'Edit Book / Popular Article', 'all_staffs': all_staffs, 'guided_scholars': guided_scholars, 'item_student_pks': _get_item_student_pks(item),
    })



def portfolio_edit_seminar(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffSeminar, pk=pk, staff=staff)
    if request.method == 'POST':
        item.title = request.POST.get('title', '').strip()
        item.event_type = request.POST.get('event_type', 'Seminar')
        item.venue_or_description = request.POST.get('venue_or_description', '').strip()
        item.organized_by = request.POST.get('organized_by', '').strip()
        item.date_from = request.POST.get('date_from') or None
        item.date_to = request.POST.get('date_to') or None
        item.year = request.POST.get('year', '').strip()
        item.mode = request.POST.get('mode', 'Offline')
        item.participation_role = request.POST.get('participation_role', 'Attended')
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
        if 'order_certificate' in request.FILES:
            item.order_certificate = request.FILES['order_certificate']
        item._temp_staff_id = staff.staff_id
        item.save()
        
        # Link co-authors
        co_authors = request.POST.getlist('co_authors')
        selected_staffs = [staff]
        for cid in co_authors:
            if cid != staff.staff_id:
                try:
                    co_staff = Staff.objects.get(staff_id=cid)
                    selected_staffs.append(co_staff)
                except Staff.DoesNotExist:
                    pass
        item.staff.set(selected_staffs)
        
        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Seminar', object_id=str(item.pk), message='Updated seminar')
        messages.success(request, "Entry updated.")
        return redirect('staffs:staff_portfolio')
        
    all_staffs = Staff.objects.all().order_by('name')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'seminar', 'item': item, 'title': 'Edit Seminar / Workshop / Conference', 'all_staffs': all_staffs,
    })


def portfolio_delete_seminar(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffSeminar, pk=pk, staff=staff)
    if request.method == 'POST':
        item.delete()
        from .utils import log_audit
        log_audit(request, 'delete', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Seminar', object_id=str(pk), message='Deleted seminar')
        messages.success(request, "Entry removed.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_confirm_delete.html', {
        'staff': staff, 'item': item, 'item_label': item.title, 'cancel_url': 'staffs:staff_portfolio',
    })


def portfolio_delete_award(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffAwardHonour, pk=pk, staff=staff)
    if request.method == 'POST':
        item.delete()
        from .utils import log_audit
        log_audit(request, 'delete', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='Award', object_id=str(pk), message='Deleted award/honour')
        messages.success(request, "Entry removed.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_confirm_delete.html', {
        'staff': staff, 'item': item, 'item_label': item.title, 'cancel_url': 'staffs:staff_portfolio',
    })


def portfolio_add_student(request):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    if request.method == 'POST':
        viva_date_str = request.POST.get('viva_date', '').strip()
        new_name = request.POST.get('student_name', '').strip()
        new_roll = request.POST.get('roll_number', '').strip()

        g = StaffStudentGuided.objects.create(
            staff=staff,
            student_name=new_name,
            degree_type=request.POST.get('degree_type', 'PG'),
            status=request.POST.get('status', 'Ongoing'),
            year=request.POST.get('year', '').strip(),
            viva_date=viva_date_str if viva_date_str else None,
            supporting_document=request.FILES.get('supporting_document'),
            department=request.POST.get('department', '').strip(),
            specialization=request.POST.get('specialization', '').strip(),
            roll_number=new_roll,
            thesis_title=request.POST.get('thesis_title', '').strip(),
            thesis_document=request.FILES.get('thesis_document'),
            papers_pdf=request.FILES.get('papers_pdf'),
        )

        from students.models import Student
        stu = None
        if new_roll:
            stu = Student.objects.filter(roll_number__iexact=new_roll).first()
        if not stu and new_name:
            stu = Student.objects.filter(student_name__iexact=new_name).first()

        if stu:
            updated = False
            if new_roll and stu.roll_number != new_roll:
                if not Student.objects.filter(roll_number__iexact=new_roll).exclude(pk=stu.pk).exists():
                    stu.roll_number = new_roll
                    updated = True
            if new_name and stu.student_name != new_name:
                stu.student_name = new_name
                updated = True
            if updated:
                stu.save()
        else:
            roll_val = new_roll if new_roll else f"GS{g.pk:04d}"
            Student.objects.get_or_create(
                roll_number=roll_val,
                defaults={
                    'student_name': new_name if new_name else 'Guided Student',
                    'current_semester': 8 if g.degree_type == 'PG' else 10,
                    'program_level': g.degree_type or 'PG',
                }
            )

        from .utils import log_audit
        log_audit(request, 'create', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='StudentGuided', message='Added new student guidance')
        messages.success(request, "Student added.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'student', 'item': None, 'title': 'Add Student Guided',
    })


def portfolio_edit_student(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffStudentGuided, pk=pk, staff=staff)
    if request.method == 'POST':
        old_roll = (item.roll_number or '').strip()
        old_name = (item.student_name or '').strip()

        new_name = request.POST.get('student_name', '').strip()
        new_roll = request.POST.get('roll_number', '').strip()

        item.student_name = new_name
        item.degree_type = request.POST.get('degree_type', 'PG')
        item.status = request.POST.get('status', 'Ongoing')
        item.year = request.POST.get('year', '').strip()
        viva_date_str = request.POST.get('viva_date', '').strip()
        item.viva_date = viva_date_str if viva_date_str else None
        item.department = request.POST.get('department', '').strip()
        item.specialization = request.POST.get('specialization', '').strip()
        item.roll_number = new_roll
        item.thesis_title = request.POST.get('thesis_title', '').strip()
        if 'supporting_document' in request.FILES:
            item.supporting_document = request.FILES['supporting_document']
        if 'thesis_document' in request.FILES:
            item.thesis_document = request.FILES['thesis_document']
        if 'papers_pdf' in request.FILES:
            item.papers_pdf = request.FILES['papers_pdf']
        item.save()

        # Keep Student model object roll_number & student_name in sync
        from students.models import Student
        stu = None
        if old_roll:
            stu = Student.objects.filter(roll_number__iexact=old_roll).first()
        if not stu and old_name:
            stu = Student.objects.filter(student_name__iexact=old_name).first()
        if not stu and new_roll:
            stu = Student.objects.filter(roll_number__iexact=new_roll).first()
        if not stu and new_name:
            stu = Student.objects.filter(student_name__iexact=new_name).first()

        if stu:
            updated = False
            if new_roll and stu.roll_number != new_roll:
                if not Student.objects.filter(roll_number__iexact=new_roll).exclude(pk=stu.pk).exists():
                    stu.roll_number = new_roll
                    updated = True
            if new_name and stu.student_name != new_name:
                stu.student_name = new_name
                updated = True
            if updated:
                stu.save()

        from .utils import log_audit
        log_audit(request, 'update', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='StudentGuided', object_id=str(item.pk), message='Updated student guidance')
        messages.success(request, "Student entry updated.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_form.html', {
        'staff': staff, 'form_type': 'student', 'item': item, 'title': 'Edit Student Guided',
    })


def portfolio_delete_student(request, pk):
    staff = _get_staff_for_portfolio(request)
    if not staff:
        return redirect('staffs:stafflogin')
    item = get_object_or_404(StaffStudentGuided, pk=pk, staff=staff)
    if request.method == 'POST':
        item.delete()
        from .utils import log_audit
        log_audit(request, 'delete', actor_type='staff', actor_id=staff.staff_id, actor_name=staff.name, object_type='StudentGuided', object_id=str(pk), message='Deleted student guidance')
        messages.success(request, "Student entry removed.")
        return redirect('staffs:staff_portfolio')
    return render(request, 'staff/portfolio_confirm_delete.html', {
        'staff': staff, 'item': item, 'item_label': f"{item.student_name} ({item.degree_type})", 'cancel_url': 'staffs:staff_portfolio',
    })

def archive_semester_data(student, archived_by=None, source='PROMOTION', academic_year=None):
    """
    Archive marks (StudentGPA) and course-wise attendance snapshots
    (SemesterAttendanceArchive) for all subjects in the student's current semester.
    """
    from staffs.models import Subject
    from staffs.utils import archive_student_semester_attendance
    from students.models import StudentMarks, StudentAttendance, StudentGPA
    import datetime

    # 1. Permanently persist course-wise attendance snapshots into SemesterAttendanceArchive
    _, att_metrics = archive_student_semester_attendance(
        student=student,
        semester=student.current_semester,
        academic_year=academic_year,
        archived_by=archived_by,
        source=source,
    )

    # Get all subjects for the student's current semester
    subjects = Subject.objects.filter(semester=student.current_semester)

    # Create/Get GPA record for this semester
    student_gpa, created = StudentGPA.objects.get_or_create(
        student=student,
        semester=student.current_semester,
        defaults={'gpa': 0.0, 'total_credits': 0.0}
    )

    # Reset subject_data to avoid stale/duplicate entries if re-run
    student_gpa.subject_data = []

    total_points = 0
    total_sc = 0

    for subject in subjects:
        # 1. Use unified attendance metrics (Present + OD, excluding Holiday)
        metric = att_metrics.get(subject.id)
        if metric is not None:
            total_classes = metric['total_classes']
            attended_classes = metric['attended_count']
            attendance_percentage = metric['attendance_percentage']
        else:
            qs = StudentAttendance.objects.filter(student=student, subject=subject)
            total_classes = qs.exclude(status='Holiday').count()
            attended_classes = qs.filter(status__in=['Present', 'OD']).count()
            attendance_percentage = round((attended_classes / total_classes) * 100, 1) if total_classes > 0 else 0.0

        # 2. Get Internals & Calculate Grade Point
        internal_marks = 0
        try:
            marks_record = StudentMarks.objects.get(student=student, subject=subject)
            internal_marks = marks_record.internal_marks or 0
        except StudentMarks.DoesNotExist:
            pass  # Keep internal as 0

        # Simple Grade Point Logic
        score = internal_marks
        grade = 'RA'
        grade_point = 0

        if score >= 90:
            grade_point = 10
            grade = 'O'
        elif score >= 80:
            grade_point = 9
            grade = 'A+'
        elif score >= 70:
            grade_point = 8
            grade = 'A'
        elif score >= 60:
            grade_point = 7
            grade = 'B+'
        elif score >= 50:
            grade_point = 6
            grade = 'B'
        else:
            grade_point = 0
            grade = 'RA'

        # Append data
        new_entry = {
            'code': subject.code,
            'name': subject.name,
            'credits': getattr(subject, 'credits', 3),
            'internal_marks': internal_marks,
            'attended_classes': attended_classes,
            'total_classes': total_classes,
            'attendance_percentage': attendance_percentage,
            'points': grade_point,
            'grade': grade,
            'archived_at': str(datetime.date.today())
        }
        student_gpa.subject_data.append(new_entry)

        # Accumulate for GPA
        creds = getattr(subject, 'credits', 3)
        total_points += (grade_point * creds)
        total_sc += creds

    # Finalize GPA
    student_gpa.gpa = round(total_points / total_sc, 2) if total_sc > 0 else 0.0
    student_gpa.total_credits = total_sc
    student_gpa.save()


def manage_semesters(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from .utils import archive_semester_attendance_bulk, resolve_academic_year
    from students.models import SemesterAttendanceArchive

    current_staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not current_staff:
        return redirect('staffs:stafflogin')

    selected_semester = request.GET.get('semester') or request.POST.get('semester')
    students = []

    if request.method == 'POST':
        student_ids = request.POST.getlist('student_ids')
        action = request.POST.get('action')
        academic_year = request.POST.get('academic_year', '').strip() or None

        if action == 'archive_attendance':
            if not (current_staff.is_hod or current_staff.is_admin or current_staff.is_staff_admin):
                messages.error(request, "Only HOD / Staff Admin can manually save department attendance records.")
                return redirect('staffs:manage_semesters')
            target_sem = request.POST.get('archive_semester', '').strip()
            sem_int = int(target_sem) if target_sem.isdigit() else None
            stats = archive_semester_attendance_bulk(
                semester=sem_int,
                academic_year=academic_year,
                archived_by=current_staff,
                source='MANUAL_HOD',
            )
            AuditLog.objects.create(
                action='create',
                actor_type='staff',
                actor_id=current_staff.staff_id,
                actor_name=current_staff.name,
                object_type='SemesterAttendanceArchive',
                object_id=f"Sem {sem_int or 'All'} ({stats['academic_year']})",
                message=f"Saved {stats['records_saved']} course-attendance snapshots across {stats['students_processed']} students.",
            )
            messages.success(
                request,
                f"Saved {stats['records_saved']} attendance record(s) across {stats['students_processed']} student(s) for Academic Year {stats['academic_year']}."
            )
            return redirect(f"{request.path}?semester={selected_semester}" if selected_semester else request.path)

        if student_ids and action:
            from django.db.models import F

            if action == 'promote':
                # Loop through students to archive data individually BEFORE promoting
                count = 0
                for roll in student_ids:
                    try:
                        student = Student.objects.get(roll_number=roll)
                        if student.current_semester <= 8:
                            # ARCHIVE DATA FIRST (both StudentGPA & SemesterAttendanceArchive)
                            archive_semester_data(
                                student,
                                archived_by=current_staff,
                                source='PROMOTION',
                                academic_year=academic_year,
                            )

                            # PROMOTE
                            student.current_semester += 1
                            student.save()
                            count += 1
                    except Student.DoesNotExist:
                        continue

                messages.success(request, f"Successfully promoted {count} students and permanently archived their attendance & semester data.")

            elif action == 'demote':
                # Only demote if current_semester > 1.
                Student.objects.filter(roll_number__in=student_ids, current_semester__gt=1).update(current_semester=F('current_semester') - 1)
                messages.success(request, "Successfully demoted selected students.")

            return redirect(f"{request.path}?semester={selected_semester}" if selected_semester else request.path)
        else:
            messages.warning(request, "No students selected or invalid action.")

    display_semester_selector = True
    header_text = "Filter by Current Semester"

    # Restrict for Class Incharge (unless acting as HOD/Admin)
    if current_staff.has_role('Class Incharge') and current_staff.assigned_semester and not (current_staff.is_hod or current_staff.is_admin):
        selected_semester = str(current_staff.assigned_semester)
        display_semester_selector = False
        batch_str = f" (Batch {current_staff.assigned_batch})" if current_staff.assigned_batch in ['A', 'B'] else ""
        header_text = f"Managing Semester {selected_semester}{batch_str} (Assigned)"

    if selected_semester:
        students = Student.objects.filter(current_semester=selected_semester).exclude(program_level='PHD')
        if current_staff.has_role('Class Incharge') and current_staff.assigned_batch in ['A', 'B'] and not (current_staff.is_hod or current_staff.is_admin):
            students = students.filter(lab_batch=current_staff.assigned_batch)

    sem_for_ay = int(selected_semester) if (selected_semester and str(selected_semester).isdigit()) else None

    return render(request, 'staff/manage_semesters.html', {
        'staff': current_staff,
        'students': students,
        'selected_semester': selected_semester,
        'display_semester_selector': display_semester_selector,
        'header_text': header_text,
        'is_hod_or_admin': current_staff.is_hod or current_staff.is_admin or current_staff.is_staff_admin,
        'default_academic_year': resolve_academic_year(semester=sem_for_ay),
        'archive_count': SemesterAttendanceArchive.objects.count(),
    })


def hod_save_attendance_records(request):
    """Manual HOD action to snapshot & persist semester attendance records into the database."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or not (staff.is_hod or staff.is_admin or staff.is_staff_admin):
        messages.error(request, "Access Denied: Only HOD or Staff Admin can save department attendance snapshots.")
        return redirect('staffs:staff_dashboard')

    if request.method == 'POST':
        from .utils import archive_semester_attendance_bulk
        raw_sem = request.POST.get('semester', '').strip()
        sem_int = int(raw_sem) if raw_sem.isdigit() and 1 <= int(raw_sem) <= 8 else None
        academic_year = request.POST.get('academic_year', '').strip() or None

        stats = archive_semester_attendance_bulk(
            semester=sem_int,
            academic_year=academic_year,
            archived_by=staff,
            source='MANUAL_HOD',
        )
        AuditLog.objects.create(
            action='create',
            actor_type='staff',
            actor_id=staff.staff_id,
            actor_name=staff.name,
            object_type='SemesterAttendanceArchive',
            object_id=f"Sem {sem_int or 'All'} ({stats['academic_year']})",
            message=f"Manual HOD save: {stats['records_saved']} snapshots across {stats['students_processed']} students.",
        )
        messages.success(
            request,
            f"Saved {stats['records_saved']} attendance record(s) across {stats['students_processed']} student(s) for Academic Year {stats['academic_year']}."
        )

    next_url = request.POST.get('next') or request.META.get('HTTP_REFERER')
    if next_url and str(next_url).startswith('/'):
        return redirect(next_url)
    return redirect('staffs:historical_attendance')

# --- Staff Password Reset Logic ---

def staff_password_reset_identify(request):
    """Step 1: User provides their Staff ID."""
    staff = None
    if request.method == 'POST':
        staff_id = request.POST.get('staff_id')
        try:
            staff = Staff.objects.get(staff_id=staff_id)
            request.session['reset_staff_pk'] = staff.pk
            return redirect('staffs:password_reset_verify')
        except Staff.DoesNotExist:
            messages.error(request, 'No staff found with that Staff ID.')

    return render(request, 'staff/password_reset/p1.html', {'staff': staff})

def staff_password_reset_verify(request):
    """Step 2: User verifies with Mobile and Email (OTP)."""
    staff_pk = request.session.get('reset_staff_pk')
    if not staff_pk:
        return redirect('staffs:password_reset_identify')

    try:
        staff = Staff.objects.get(pk=staff_pk)
    except Staff.DoesNotExist:
        return redirect('staffs:password_reset_identify')

    if request.method == 'POST':
        action = request.POST.get('action')
        # Only OTP supported
        if action == 'send_otp':
            mobile_number = request.POST.get('staff_mobile')
            email_address = request.POST.get('staff_email')
            
            # Validation: Check if Mobile AND Email match
            if (staff.mobile_number == mobile_number and 
                staff.email == email_address):
                
                # Generate OTP
                import random
                from django.utils import timezone
                import datetime
                
                otp = str(random.randint(100000, 999999))
                
                # Store in session with expiry
                request.session['staff_reset_otp'] = otp
                request.session['staff_reset_otp_expiry'] = (timezone.now() + datetime.timedelta(minutes=10)).isoformat()
                
                # Send Email
                from django.core.mail import send_mail
                from django.template.loader import render_to_string
                from django.utils.html import strip_tags
                from django.conf import settings
                
                # Reuse student template or create generic? Using student generic one but passing staff name
                # 'emails/password_reset_email.html' expects 'otp' and 'student_name'. 
                # We can pass 'student_name' as staff.name to reuse it.
                
                html_content = render_to_string('emails/password_reset_email.html', {
                    'otp': otp,
                    'student_name': staff.name 
                })
                plain_message = strip_tags(html_content)

                try:
                    send_mail(
                        subject = "Password Reset OTP – Annamalai University - IT Department Staff Portal",
                        message = plain_message,
                        from_email=settings.DEFAULT_FROM_EMAIL,
                        recipient_list=[staff.email],
                        html_message=html_content,
                        fail_silently=False,
                    )
                    messages.success(request, f'OTP sent to registered email.')
                except Exception as e:
                    messages.error(request, f'Failed to send email: {str(e)}')
                
                return render(request, 'staff/password_reset/p2_otp.html', {
                    'email_mask': staff.email
                })
            else:
                 messages.error(request, 'Mobile Number or Email Address does not match our records.')

    return render(request, 'staff/password_reset/p2.html', {'staff': staff})

def staff_password_reset_otp_verify(request):
    """Step 2.5: Verify the entered OTP."""
    if request.method == 'POST':
        entered_otp = request.POST.get('otp')
        session_otp = request.session.get('staff_reset_otp')
        expiry_str = request.session.get('staff_reset_otp_expiry')
        
        if not session_otp or not expiry_str:
            messages.error(request, 'No OTP found or session expired. Please request a new one.')
            return redirect('staffs:password_reset_verify') 

        # Check expiry
        from django.utils import timezone
        import datetime
        expiry_time = datetime.datetime.fromisoformat(expiry_str)       
        if timezone.now() > expiry_time:
            messages.error(request, 'OTP has expired. Please request a new one.')
            return redirect('staffs:password_reset_identify')

        if entered_otp == session_otp:
            # Success
            request.session['staff_reset_verified'] = True
            # clear OTP session
            del request.session['staff_reset_otp']
            del request.session['staff_reset_otp_expiry']
            return redirect('staffs:password_reset_confirm')
        else:
            messages.error(request, 'Invalid OTP. Please try again.')
            # Re-render the OTP page
            staff_pk = request.session.get('reset_staff_pk')
            staff = Staff.objects.get(pk=staff_pk)
            return render(request, 'staff/password_reset/p2_otp.html', {
                 'email_mask': staff.email
            })
            
    return redirect('staffs:password_reset_identify')

def staff_password_reset_confirm(request):
    """Step 3: If verified, the user sets a new password."""
    staff_pk = request.session.get('reset_staff_pk')
    is_verified = request.session.get('staff_reset_verified')

    if not staff_pk or not is_verified:
        return redirect('staffs:password_reset_identify')

    try:
        staff = Staff.objects.get(pk=staff_pk)
    except Staff.DoesNotExist:
        return redirect('staffs:password_reset_identify')

    if request.method == 'POST':
        password = request.POST.get('password')
        confirm_password = request.POST.get('confirm_password')

        if not password or password != confirm_password:
            messages.error(request, 'Passwords do not match or are empty.')
            return render(request, 'staff/password_reset/p3.html', {'staff': staff})

        staff.set_password(password)
        staff.save()

        # Cleanup Session
        keys_to_delete = ['reset_staff_pk', 'staff_reset_verified', 'staff_reset_otp', 'staff_reset_otp_expiry']
        for key in keys_to_delete:
            if key in request.session:
                del request.session[key]
        
        messages.success(request, 'Your password has been reset successfully!')
        return redirect('staffs:stafflogin')
        
    return render(request, 'staff/password_reset/p3.html', {'staff': staff})


def generate_student(request):
    """
    Admin view to bulk generate student records with temporary passwords and export to CSV.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    if request.method == 'POST':
        action = request.POST.get('action', 'preview')
        
        try:
            # Logic to handle suffix-based generation
            
            if action == 'preview':
                start_roll = request.POST.get('start_roll')
                end_suffix = request.POST.get('end_suffix') # e.g. 110
                
                if not start_roll or not end_suffix:
                    messages.error(request, "Start Roll Number and End Suffix are required.")
                    return render(request, 'staff/generate_student.html')
                
                n = len(end_suffix)
                if n > len(start_roll):
                     messages.error(request, "End Suffix cannot be longer than Start Roll Number.")
                     return render(request, 'staff/generate_student.html')
                
                start_suffix_str = start_roll[-n:]
                if not start_suffix_str.isdigit() or not end_suffix.isdigit():
                     messages.error(request, "Roll number suffix must be numeric.")
                     return render(request, 'staff/generate_student.html')
    
                start_seq = int(start_suffix_str)
                end_seq = int(end_suffix)
                prefix = start_roll[:-n]
    
                if end_seq < start_seq:
                    messages.error(request, f"End Suffix ({end_seq}) cannot be less than the start sequence ({start_seq}).")
                    return render(request, 'staff/generate_student.html')
                
                count = end_seq - start_seq + 1
                if count > 500:
                     messages.error(request, f"Cannot generate {count} students at once (Limit: 500).")
                     return render(request, 'staff/generate_student.html')
                
                preview_list = []
                for seq in range(start_seq, end_seq + 1):
                     roll_str = f"{prefix}{str(seq).zfill(n)}"
                     # Check if exists
                     exists = Student.objects.filter(roll_number=roll_str).exists()
                     preview_list.append({'roll': roll_str, 'exists': exists})
                
                context = {
                    'show_preview': True,
                    'preview_list': preview_list,
                    'start_roll': start_roll,
                    'end_suffix': end_suffix,
                }
                return render(request, 'staff/generate_student.html', context)
            
            elif action == 'generate':
                selected_rolls = request.POST.getlist('selected_rolls')
                
                if not selected_rolls:
                    messages.error(request, "No students selected for generation.")
                    return redirect('staffs:generate_student')

                import csv
                import random
                from django.http import HttpResponse

                # Prepare CSV Response
                response = HttpResponse(content_type='text/csv')
                filename = f"generated_students_{len(selected_rolls)}_records.csv"
                response['Content-Disposition'] = f'attachment; filename="{filename}"'
                
                writer = csv.writer(response)
                writer.writerow(['Roll Number', 'Temp Password'])
                
                created_count = 0
                
                with transaction.atomic():
                    for roll_str in selected_rolls:
                        student, created = Student.objects.get_or_create(
                            roll_number=roll_str,
                            defaults={
                                'is_profile_complete': False,
                                'is_password_changed': False
                            }
                        )
                        
                        if created:
                            # New student: Generate and set password
                            temp_pass = "Pass" + str(random.randint(1000, 9999))
                            student.set_password(temp_pass)
                            student.save()
                            csv_pass_display = temp_pass
                            created_count += 1
                        else:
                            # Existing student: Do NOT change password
                            csv_pass_display = "Existing Password"
                            
                        # Format using formula to force string in Excel
                        writer.writerow([f'="{roll_str}"', csv_pass_display])
                
                # Set cookie to signal client that download has started
                response.set_cookie('download_complete', 'true', max_age=20)
                return response
            
            elif action == 'generate_single':
                single_roll = request.POST.get('single_roll').strip()
                
                if not single_roll:
                     messages.error(request, "Please enter a Roll Number.")
                     return redirect('staffs:generate_student')
                     
                import csv
                import random
                from django.http import HttpResponse
                
                # Prepare CSV Response (Single)
                response = HttpResponse(content_type='text/csv')
                filename = f"generated_student_{single_roll}.csv"
                response['Content-Disposition'] = f'attachment; filename="{filename}"'
                
                writer = csv.writer(response)
                writer.writerow(['Roll Number', 'Temp Password'])
                
                with transaction.atomic():
                    # Get or Create
                    student, created = Student.objects.get_or_create(
                         roll_number=single_roll,
                         defaults={
                                'is_profile_complete': False,
                                'is_password_changed': False
                         }
                    )
                    
                    # ALWAYS generate new password for Single Generation (Reset/Create)
                    temp_pass = "Pass" + str(random.randint(1000, 9999))
                    student.set_password(temp_pass)
                    student.save()
                    
                    # Write to CSV
                    writer.writerow([f'="{single_roll}"', temp_pass])
                
                # Set cookie
                response.set_cookie('download_complete', 'true', max_age=20)
                return response

            
            # Audit Log
            from .utils import log_audit
            log_audit(request, 'create', actor_type='staff', actor_id=request.session['staff_id'], 
                      object_type='StudentBatch', object_id=f"{start_roll}-{end_seq}", 
                      message=f'Bulk generated {created_count} students')

            return response
            
        except Exception as e:
            messages.error(request, f"Error generating students: {str(e)}")
            
    return render(request, 'staff/generate_student.html')

from django.contrib.auth.decorators import login_required
# @login_required(login_url='staffs:stafflogin')
@login_required(login_url='staffs:stafflogin')
def hod_manage_bonafide(request):
    """Specific view for HOD to approve/reject bonafide requests."""
    # Debug print removed for production cleanliness, but logic restored.
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
        # STRICT ROLE CHECK DISABLED to prevent lockout for non-exact 'HOD' roles
        # if staff.role.strip() != 'HOD':
        #     messages.error(request, "Access Denied.")
        #     return redirect('staffs:staff_dashboard')
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    try:
        from students.models import BonafideRequest
        from django.shortcuts import get_object_or_404
        from django.http import HttpResponse

        if request.method == 'POST':
            action = request.POST.get('action')
            request_id = request.POST.get('request_id')
            rejection_reason = request.POST.get('rejection_reason', '')
            
            req = get_object_or_404(BonafideRequest, id=request_id)
            
            if action == 'approve':
                 if req.status == 'Pending HOD Approval':
                     req.status = 'Approved by HOD'
                     req.save()
                     messages.success(request, f"Approved request for {req.student.student_name}. Sent to Office.")
            elif action == 'reject':
                 req.status = 'Rejected'
                 req.rejection_reason = rejection_reason
                 req.save()
                 messages.warning(request, f"Rejected request for {req.student.student_name}.")
            
            return redirect('staffs:hod_manage_bonafide')

        # GET Logic
        # DEBUG: Verify imports
        try:
            pending_hod = BonafideRequest.objects.filter(status='Pending HOD Approval').order_by('-created_at')
            history = BonafideRequest.objects.filter(status__in=['Approved by HOD', 'Ready for Collection', 'Collected', 'Rejected']).order_by('-created_at')[:50]
        except Exception as db_err:
             return HttpResponse(f"<h1>DB Error in Bonafide View</h1><p>{str(db_err)}</p>")

        return render(request, 'staff/manage_bonafide_hod.html', {
            'staff': staff,
            'pending_hod': pending_hod,
            'history': history,
        })
    except Exception as e:
        import traceback
        return HttpResponse(f"<h1>Critical Error in HOD Bonafide View</h1><pre>{traceback.format_exc()}</pre>")

@login_required(login_url='staffs:stafflogin')
def office_manage_bonafide(request):
    """Specific view for Office Staff to process bonafide requests."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
        if staff.role.strip() != 'Office Staff':
            messages.error(request, "Access Denied: You are not authorized as Office Staff.")
            return redirect('staffs:staff_dashboard')
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    from students.models import BonafideRequest
    from django.http import FileResponse
    from io import BytesIO
    from .utils import generate_bonafide_pdf, generate_bulk_bonafide_pdf
    from django.shortcuts import get_object_or_404

    if request.method == 'POST':
        action = request.POST.get('action')
        request_id = request.POST.get('request_id')
        
        if action == 'mark_ready':
             req = get_object_or_404(BonafideRequest, id=request_id)
             if req.status == 'Approved by HOD':
                 req.status = 'Ready for Collection'
                 req.save()
                 messages.success(request, f"Marked request for {req.student.student_name} as Ready for Collection.")
                 
        elif action == 'mark_collected':
             req = get_object_or_404(BonafideRequest, id=request_id)
             if req.status == 'Ready for Collection':
                 req.status = 'Collected'
                 req.save()
                 messages.success(request, f"Marked request for {req.student.student_name} as Collected.")
                 
        elif action == 'download_single':
             req = get_object_or_404(BonafideRequest, id=request_id)
             buffer = BytesIO()
             generate_bonafide_pdf(buffer, req)
             buffer.seek(0)
             return FileResponse(buffer, as_attachment=True, filename=f"bonafide_{req.student.roll_number}.pdf")
             
        elif action == 'download_bulk':
             request_ids = request.POST.getlist('request_ids')
             if request_ids:
                 reqs = BonafideRequest.objects.filter(id__in=request_ids)
                 buffer = BytesIO()
                 generate_bulk_bonafide_pdf(buffer, reqs)
                 buffer.seek(0)
                 return FileResponse(buffer, as_attachment=True, filename="bulk_bonafide_certificates.pdf")
        
        return redirect('staffs:office_manage_bonafide')

    # GET Logic
    approved_hod = BonafideRequest.objects.filter(status='Approved by HOD').order_by('-updated_at')
    ready_collection = BonafideRequest.objects.filter(status='Ready for Collection').order_by('-updated_at')
    history = BonafideRequest.objects.filter(status__in=['Collected', 'Rejected']).order_by('-updated_at')[:50]

    return render(request, 'staff/manage_bonafide_office.html', {
        'staff': staff,
        'approved_hod': approved_hod,
        'ready_collection': ready_collection,
        'history': history,
    })

# --- Student Remarks System ---

def remark_student_list(request):
    """Lists students for authorized staff to add/view remarks."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    
    # Security: Ensure authorized staff roles can view/add remarks
    is_authorized = (
        staff.has_role('Class Incharge') or
        staff.has_role('Student Coordinator') or
        staff.has_role('Attendance Incharge') or
        staff.has_role('HOD') or
        staff.is_staff_admin or
        staff.is_teaching_staff
    )
    if not is_authorized:
        messages.error(request, "Access restricted to authorized faculty and staff.")
        return redirect('staffs:staff_dashboard')

    active_role = request.session.get('active_role')
    is_class_ic_restricted = (
        not staff.is_staff_admin and 
        (staff.role == 'Class Incharge' or active_role == 'Class Incharge') and 
        staff.assigned_semester is not None
    )

    selected_sem = request.GET.get('semester')
    if is_class_ic_restricted:
        selected_sem = str(staff.assigned_semester)
        students = Student.objects.filter(current_semester=staff.assigned_semester)
        if staff.assigned_batch in ['A', 'B']:
            students = students.filter(lab_batch=staff.assigned_batch)
        students = students.order_by('roll_number')
    elif selected_sem and selected_sem.isdigit():
        students = Student.objects.filter(current_semester=int(selected_sem)).order_by('roll_number')
    else:
        students = Student.objects.all().order_by('current_semester', 'roll_number')

    return render(request, 'staff/remark_student_list.html', {
        'staff': staff, 
        'students': students,
        'selected_sem': int(selected_sem) if selected_sem and str(selected_sem).isdigit() else None,
        'is_class_ic_restricted': is_class_ic_restricted,
    })

def remark_history(request, roll_number):
    """View and add remarks for a specific student with violation types, incident details, and parent email notification."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    student = get_object_or_404(Student, roll_number=roll_number)
    
    from students.models import StudentRemark
    from staffs.utils import send_parent_notification_email

    if request.method == 'POST':
        remark_type = request.POST.get('remark_type')
        custom_violation_text = request.POST.get('custom_violation_text', '').strip()
        incident_date = request.POST.get('incident_date')
        description = request.POST.get('description', '').strip()
        evidence_document = request.FILES.get('evidence_document')
        apology_letter = request.FILES.get('apology_letter')
        send_email = request.POST.get('send_email') == 'on'
        
        # Validation
        if not remark_type:
            messages.error(request, 'Please select a violation type.')
        elif remark_type == 'OTHERS' and not custom_violation_text:
            messages.error(request, 'Please provide custom violation text for "Others".')
        elif not incident_date:
            messages.error(request, 'Please provide the incident date.')
        else:
            # Create the remark
            remark = StudentRemark.objects.create(
                student=student,
                staff=staff,
                remark_type=remark_type,
                custom_violation_text=custom_violation_text if remark_type == 'OTHERS' else None,
                incident_date=incident_date,
                description=description if description else None,
                evidence_document=evidence_document,
                apology_letter=apology_letter
            )
            
            # Send email notification if requested
            if send_email:
                violation_label = custom_violation_text if remark_type == 'OTHERS' else dict(StudentRemark.REMARK_TYPE_CHOICES)[remark_type]
                email_sent = send_parent_notification_email(student, [violation_label], staff.name)
                
                if email_sent:
                    from django.utils import timezone
                    remark.parent_notified = True
                    remark.notification_sent_at = timezone.now()
                    remark.save()
                    messages.success(request, 'Remark added and parent notified via email.')
                else:
                    messages.warning(request, 'Remark added, but email notification failed (parent email may be missing).')
            else:
                messages.success(request, 'Remark added successfully.')
            
            return redirect('staffs:remark_history', roll_number=roll_number)

    # Get all remarks for this student
    remarks = student.remarks.all().select_related('staff').order_by('-created_at')
    
    # Get violation type choices for the form
    violation_choices = StudentRemark.REMARK_TYPE_CHOICES

    return render(request, 'staff/remark_history.html', {
        'staff': staff,
        'student': student,
        'remarks': remarks,
        'violation_choices': violation_choices
    })

def attendance_deficit_list(request):
    """View to list students with < 70% attendance or view subject-wise reports."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    
    # Access Control: Allow Class Incharge, Student Coordinator, Attendance Incharge, HOD, and Admins
    is_authorized = (
        staff.has_role('Class Incharge') or
        staff.has_role('Student Coordinator') or
        staff.has_role('Attendance Incharge') or
        staff.has_role('HOD') or
        staff.is_staff_admin
    )
    if not is_authorized:
        messages.error(request, "Access Restricted to Class Incharges, Attendance Incharges, Student Coordinators, and Admins.")
        return redirect('staffs:staff_dashboard')
        
    import datetime
    import calendar
    from .models import Subject, Timetable
    from students.models import StudentAttendance, Student
    
    # --- Filter & Parameters ---
    view_type = request.GET.get('view', 'deficit')  # 'deficit' or 'subject_wise'
    month_offset = int(request.GET.get('month_offset', 0))
    selected_sem_raw = request.GET.get('semester')
    
    active_role = request.session.get('active_role')
    is_class_ic_restricted = (
        not staff.is_staff_admin and 
        (staff.role == 'Class Incharge' or active_role == 'Class Incharge') and 
        staff.assigned_semester is not None
    )
    
    selected_sem = None
    if is_class_ic_restricted:
        selected_sem = staff.assigned_semester
    elif selected_sem_raw and selected_sem_raw.isdigit():
        selected_sem = int(selected_sem_raw)

    today = datetime.date.today()
    target_date = today
    for _ in range(month_offset):
        target_date = target_date.replace(day=1) - datetime.timedelta(days=1)
        
    target_month = target_date.month
    target_year = target_date.year
    month_name = calendar.month_name[target_month]

    # --- Subject-Wise View ---
    from .utils import get_calendar_holiday_dates
    cal_holiday_dates = get_calendar_holiday_dates()

    if view_type == 'subject_wise':
        subjects_qs = Subject.objects.all().order_by('semester', 'code')
        if selected_sem:
            subjects_qs = subjects_qs.filter(semester=selected_sem)
            
        subject_reports = []
        for subj in subjects_qs:
            att_qs = StudentAttendance.objects.filter(
                subject=subj,
                date__year=target_year,
                date__month=target_month
            ).exclude(status='Holiday')
            if cal_holiday_dates:
                att_qs = att_qs.exclude(date__in=cal_holiday_dates)
            total_records = att_qs.count()
            present_records = att_qs.filter(status__in=['Present', 'OD']).count()
            avg_pct = int((present_records / total_records) * 100) if total_records > 0 else 0
            
            subject_reports.append({
                'id': subj.id,
                'code': subj.code,
                'name': subj.name,
                'semester': subj.semester,
                'type': subj.subject_type,
                'instructor': subj.staff.name if subj.staff else 'Unassigned',
                'total_records': total_records,
                'present_records': present_records,
                'avg_pct': avg_pct
            })
            
        return render(request, 'staff/attendance_deficit_list.html', {
            'staff': staff,
            'view_type': 'subject_wise',
            'subject_reports': subject_reports,
            'month_name': f"{month_name} {target_year}",
            'month_offset': month_offset,
            'selected_sem': selected_sem,
            'is_class_ic_restricted': is_class_ic_restricted,
        })

    # --- Deficit Mailer Logic ---
    students = Student.objects.all()
    if selected_sem:
        students = students.filter(current_semester=selected_sem)
        if staff.has_role('Class Incharge') and staff.assigned_batch in ['A', 'B'] and selected_sem == staff.assigned_semester:
            students = students.filter(lab_batch=staff.assigned_batch)
    students = students.select_related('personalinfo')
    
    working_dates_qs = StudentAttendance.objects.filter(
        date__year=target_year,
        date__month=target_month
    ).exclude(status='Holiday')
    if selected_sem:
        working_dates_qs = working_dates_qs.filter(subject__semester=selected_sem)
    if cal_holiday_dates:
        working_dates_qs = working_dates_qs.exclude(date__in=cal_holiday_dates)
    working_dates_qs = working_dates_qs.values_list('date', flat=True).distinct()
    
    working_days_count = working_dates_qs.count()
    deficit_students = []
    
    if working_days_count > 0:
        for student in students:
            stu_month_qs = StudentAttendance.objects.filter(
                student=student,
                date__year=target_year,
                date__month=target_month
            ).exclude(status='Holiday')
            if cal_holiday_dates:
                stu_month_qs = stu_month_qs.exclude(date__in=cal_holiday_dates)

            total_sessions = stu_month_qs.count()
            if total_sessions == 0:
                continue

            attended_sessions = stu_month_qs.filter(status__in=['Present', 'OD']).count()
            
            percentage = int((attended_sessions / total_sessions) * 100)
            if percentage < 70:
                parent_email = None
                if hasattr(student, 'personalinfo'):
                    parent_email = student.personalinfo.parent_email
                    
                deficit_students.append({
                    'roll': student.roll_number,
                    'name': student.student_name,
                    'semester': student.current_semester,
                    'present': attended_sessions,
                    'total': total_sessions,
                    'percentage': percentage,
                    'parent_email': parent_email
                })
    
    return render(request, 'staff/attendance_deficit_list.html', {
        'staff': staff,
        'view_type': 'deficit',
        'deficit_students': deficit_students,
        'month_name': f"{month_name} {target_year}",
        'working_days': working_days_count,
        'month_offset': month_offset,
        'selected_sem': selected_sem,
        'is_class_ic_restricted': is_class_ic_restricted,
    })

def send_deficit_email(request):
    """Action to send the deficit email."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    if request.method == 'POST':
        student_roll = request.POST.get('student_roll')
        month_offset = request.POST.get('month_offset')
        selected_sem = request.POST.get('semester')
        
        staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
        student = get_object_or_404(Student, roll_number=student_roll)
        
        is_authorized = (
            staff.has_role('Class Incharge') or
            staff.has_role('Student Coordinator') or
            staff.has_role('Attendance Incharge') or
            staff.has_role('HOD') or
            staff.is_staff_admin
        )
        if not is_authorized:
            messages.error(request, "Access Denied.")
            return redirect('staffs:staff_dashboard')

        import datetime
        import calendar
        from students.models import StudentAttendance
        from .models import MailLog
        
        today = datetime.date.today()
        offset = int(month_offset) if month_offset else 0
        target_date = today
        for _ in range(offset):
            target_date = target_date.replace(day=1) - datetime.timedelta(days=1)
            
        target_month = target_date.month
        target_year = target_date.year
        month_name = f"{calendar.month_name[target_month]} {target_year}"
        
        attendance_records = StudentAttendance.objects.filter(
            subject__semester=student.current_semester,
            date__year=target_year,
            date__month=target_month,
            student=student
        ).select_related('subject')
        
        total_hours = 0
        attended_hours = 0
        for record in attendance_records:
            hours = 3 if record.subject.subject_type == 'Lab' else 1
            total_hours += hours
            if record.status == 'Present':
                attended_hours += hours
        
        percentage = 0
        if total_hours > 0:
            percentage = int((attended_hours / total_hours) * 100)
            
        from .utils import send_attendance_deficit_email
        if send_attendance_deficit_email(student, month_name, percentage, total_hours, attended_hours, staff.name):
            MailLog.objects.create(
                student=student,
                staff=staff,
                remark_type='Attendance Deficit',
                month=month_name,
                year=str(target_year)
            )
            messages.success(request, f"Alert sent to {student.student_name}'s parent.")
        else:
            messages.error(request, "Failed to send email. Check if parent email exists.")
            
        from django.urls import reverse
        sem_param = f"&semester={selected_sem}" if selected_sem else ""
        return redirect(f"{reverse('staffs:attendance_deficit_list')}?month_offset={offset}{sem_param}")
        
    from django.urls import reverse
    return redirect('staffs:attendance_deficit_list')

# --- Notification Tool ---
from webpush import send_group_notification

def send_custom_notification(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    # Determine Base Template
    if staff.role == 'Class Incharge':
        base_template = 'staff/staffdash_class.html'
    elif staff.role == 'Course Incharge':
        base_template = 'staff/staffdash_course.html'
    elif staff.role == 'Scholarship Officer':
        base_template = 'staff/staffdash_scholarship.html'
    elif staff.role == 'Office Staff':
        base_template = 'staff/staffdash_office.html'
    else: # HOD
        base_template = 'staff/staffdash_hod.html'

    # Get student list (filtered by role)
    students = Student.objects.all().order_by('roll_number')
    if staff.has_role('Class Incharge') and staff.assigned_semester:
        students = students.filter(current_semester=staff.assigned_semester)
        if staff.assigned_batch in ['A', 'B']:
            students = students.filter(lab_batch=staff.assigned_batch)

    if request.method == 'POST':
        message = request.POST.get('message')
        
        if message:
             count = 0
             success_count = 0
             
             # Iterate and send to all
             for student in students:
                 group_name = f"student_{student.roll_number}"
                 payload = {
                     "head": "New Notification",
                     "body": message,
                     "icon": "/static/images/logo.png",
                     "url": request.build_absolute_uri('/students/dashboard/') 
                 }
                 try:
                     send_group_notification(group_name=group_name, payload=payload, ttl=1000)
                     success_count += 1
                 except Exception:
                     # Failures might happen if group doesn't exist (no subscription yet)
                     pass 
                 count += 1
            
             # If HOD or Office Staff, also send to ALL Staff
             if staff.role in ['HOD', 'Office Staff']:
                 all_staff = Staff.objects.all()
                 staff_count = 0
                 for s in all_staff:
                     # different payload url for staff?
                     from .utils import send_staff_notification
                     send_staff_notification(s, "New Notification", message, url="/staffs/")
                     staff_count += 1
                 # Add to success count purely for display (though existing count tracks students)
                 # We can just append to message
                 messages.success(request, f"Notification sent to {success_count} students and {staff_count} staff members.")
             else:
                 messages.success(request, f"Notification sent to {success_count} devices (out of {count} students).")
        else:
             messages.error(request, "Please enter a message.")
             
        return redirect('staffs:send_custom_notification')

    return render(request, 'staff/send_notification.html', {
        'students': students,
        'base_template': base_template, 
        'staff': staff
    })

def manage_scholar_attendance(request):
    staff_id = request.session.get('staff_id')
    if not staff_id:
        return redirect('stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=staff_id)
    active_role = request.session.get('active_role')
    
    if staff.is_hod or staff.is_staff_admin or staff.is_admin or active_role == 'HOD':
        rs_scholars = Student.objects.filter(program_level='PHD')
    else:
        rs_scholars = Student.objects.filter(scholar_profile__supervisor=staff, program_level='PHD')
        
    rs_ids = list(rs_scholars.values_list('pk', flat=True))
    
    # Get attendance records
    pending_attendance = ScholarAttendance.objects.filter(scholar_id__in=rs_ids, status='Pending').order_by('-date', '-time_marked')
    history_attendance = ScholarAttendance.objects.filter(scholar_id__in=rs_ids).exclude(status='Pending').order_by('-date', '-time_marked')[:50]
    
    context = {
        'staff': staff,
        'pending_attendance': pending_attendance,
        'history_attendance': history_attendance
    }
    return render(request, 'staff/scholar_attendance.html', context)

def update_scholar_attendance(request, attendance_id):
    staff_id = request.session.get('staff_id')
    if not staff_id:
        return redirect('stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=staff_id)
    attendance = get_object_or_404(ScholarAttendance, id=attendance_id)
    active_role = request.session.get('active_role')
    
    # Verify ownership / authorization
    is_supervisor = getattr(attendance.scholar, 'scholar_profile', None) and attendance.scholar.scholar_profile.supervisor == staff
    is_admin_or_hod = staff.is_hod or staff.is_staff_admin or staff.is_admin or active_role == 'HOD'
    
    if not (is_supervisor or is_admin_or_hod):
        messages.error(request, "You are not authorized to update this attendance record.")
        return redirect('staffs:manage_scholar_attendance')
        
    action = request.POST.get('action')
    reason = request.POST.get('reason', '')
    
    if action == 'Approve':
        attendance.status = 'Approved'
        messages.success(request, f"Attendance approved for {attendance.scholar.student_name}.")
    elif action == 'Reject':
        attendance.status = 'Rejected'
        attendance.rejection_reason = reason
        messages.warning(request, f"Attendance rejected for {attendance.scholar.student_name}.")
        
    attendance.save()
    
    # Email notification to Scholar
    try:
        from django.core.mail import send_mail
        from django.conf import settings
        subject = f"Attendance {attendance.status} - {attendance.date}"
        message_body = f"Dear {attendance.scholar.student_name},\n\nYour attendance for {attendance.date.strftime('%d %B %Y')} has been {attendance.status} by your supervisor {staff.name}."
        if action == 'Reject' and reason:
            message_body += f"\n\nReason: {reason}"
        message_body += "\n\nThank you,\nAnnamalai University SSMSystem"
        
        if attendance.scholar.student_email:
            send_mail(subject, message_body, settings.DEFAULT_FROM_EMAIL, [attendance.scholar.student_email], fail_silently=True)
    except Exception as e:
        pass
        
    return redirect('staffs:manage_scholar_attendance')

def manage_scholar_leave(request):
    """Staff/Guide view to manage RS leave requests assigned to them."""
    staff_id = request.session.get('staff_id')
    if not staff_id:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=staff_id)
    from students.models import LeaveRequest, ResearchScholarProfile

    # Scholars supervised by this staff member
    assigned_scholars = Student.objects.filter(
        scholar_profile__supervisor=staff,
        program_level='PHD'
    )

    pending_leaves = LeaveRequest.objects.filter(
        student__in=assigned_scholars,
        status='Pending Guide'
    ).order_by('created_at')

    history_leaves = LeaveRequest.objects.filter(
        student__in=assigned_scholars
    ).exclude(status='Pending Guide').order_by('-updated_at')[:50]

    return render(request, 'staff/scholar_leave_management.html', {
        'staff': staff,
        'pending_leaves': pending_leaves,
        'history_leaves': history_leaves,
    })


def update_scholar_leave_status(request, leave_id):
    """Approve or reject an RS leave request."""
    staff_id = request.session.get('staff_id')
    if not staff_id:
        return redirect('staffs:stafflogin')

    if request.method == 'POST':
        from students.models import LeaveRequest
        leave = get_object_or_404(LeaveRequest, id=leave_id)
        staff = get_object_or_404(Staff, staff_id=staff_id)

        # Security: only the assigned supervisor may act
        profile = getattr(leave.student, 'scholar_profile', None)
        if not profile or profile.supervisor != staff:
            messages.error(request, "You are not authorised to manage this leave request.")
            return redirect('staffs:manage_scholar_leave')

        action = request.POST.get('action')
        reason = request.POST.get('rejection_reason', '').strip()

        if action == 'approve':
            leave.status = 'Approved'
            messages.success(request, "Leave approved for " + leave.student.student_name + ".")
        elif action == 'reject':
            leave.status = 'Rejected'
            leave.rejection_reason = reason
            leave.rejected_by = staff.name + " (Guide)"
            messages.warning(request, "Leave rejected for " + leave.student.student_name + ".")

        leave.save()

        # Email scholar
        try:
            from django.core.mail import send_mail
            from django.conf import settings
            if leave.student.student_email:
                subj = "Leave Request " + leave.status + " - " + leave.start_date.strftime('%d %b %Y')
                body = (
                    "Dear " + leave.student.student_name + ",\n\n"
                    "Your leave request (" + leave.get_leave_type_display() + ") from "
                    + leave.start_date.strftime('%d %B %Y') + " to " + leave.end_date.strftime('%d %B %Y')
                    + " has been " + leave.status + " by your supervisor " + staff.name + "."
                )
                if action == 'reject' and reason:
                    body += "\n\nReason: " + reason
                body += "\n\nAnnamalai University SSMSystem"
                send_mail(subj, body, settings.DEFAULT_FROM_EMAIL, [leave.student.student_email], fail_silently=True)
        except Exception:
            pass

    return redirect('staffs:manage_scholar_leave')


def staff_view_scholar_profile(request, roll_number):
    """Displays complete details of a single research scholar for staff/HOD."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    student = get_object_or_404(Student, roll_number=roll_number, program_level='PHD')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    
    # helper to get object or None
    def get_or_none(model, **kwargs):
        try:
            return model.objects.get(**kwargs)
        except model.DoesNotExist:
            return None

    from students.models import (
        PersonalInfo, UGDetails, PGDetails, PhDDetails,
        RACMember, ZerothReview, RCWReview, PhDProgress
    )

    profile = get_or_none(ResearchScholarProfile, student=student)
    
    # Security: HOD / Admin sees all, others see only their assigned scholars
    if not staff.is_staff_admin and (not profile or profile.supervisor != staff):
        messages.error(request, "You are not authorised to view this scholar's profile.")
        return redirect('staffs:staff_dashboard')

    phd_progress, _ = PhDProgress.objects.get_or_create(scholar=student)

    context = {
        'student': student,
        'profile': profile,
        'personalinfo': get_or_none(PersonalInfo, student=student),
        'ug': get_or_none(UGDetails, student=student),
        'pg': get_or_none(PGDetails, student=student),
        'phd': get_or_none(PhDDetails, student=student),
        'rac_members': RACMember.objects.filter(scholar=student),
        'zeroth_review': get_or_none(ZerothReview, scholar=student),
        'rcw_reviews': RCWReview.objects.filter(scholar=student).order_by('-date', '-time'),
        'phd_progress': phd_progress,
        'phd_stats': phd_progress.progress_stats,
        'phd_deadline_info': phd_progress.current_deadline_info,
    }

    return render(request, 'staff/scholar_profile_detail.html', context)


def hod_portfolio_approvals(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: HOD / Admin only.")
        return redirect('staffs:staff_dashboard')
    
    from .models import StaffPastDesignation
    pending_designations = StaffPastDesignation.objects.filter(approval_status='Pending', is_additional=False).select_related('staff')
    pending_additional_posts = StaffPastDesignation.objects.filter(approval_status='Pending', is_additional=True).select_related('staff')
    
    return render(request, 'staff/hod_portfolio_approvals.html', {
        'staff': staff,
        'pending_quals': [],
        'pending_designations': pending_designations,
        'pending_additional_posts': pending_additional_posts,
        'pending_desigs': list(pending_designations) + list(pending_additional_posts),
    })

def approve_qualification(request, pk):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: HOD / Admin only.")
        return redirect('staffs:staff_dashboard')
    
    from .models import StaffQualification
    qual = get_object_or_404(StaffQualification, pk=pk)
    qual.approval_status = 'Approved'
    qual.save()
    messages.success(request, f"Approved qualification {qual.degree} for {qual.staff.name}.")
    return redirect('staffs:hod_portfolio_approvals')

def reject_qualification(request, pk):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: HOD / Admin only.")
        return redirect('staffs:staff_dashboard')
    
    from .models import StaffQualification
    qual = get_object_or_404(StaffQualification, pk=pk)
    qual.approval_status = 'Rejected'
    qual.save()
    messages.success(request, f"Rejected qualification {qual.degree} for {qual.staff.name}.")
    return redirect('staffs:hod_portfolio_approvals')

def approve_designation(request, pk):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: HOD / Admin only.")
        return redirect('staffs:staff_dashboard')
    
    from .models import StaffPastDesignation
    desig = get_object_or_404(StaffPastDesignation, pk=pk)
    desig.approval_status = 'Approved'
    desig.save()
    
    # Sync staff additional designation
    sync_staff_additional_designation(desig.staff)
    
    messages.success(request, f"Approved designation {desig.designation} for {desig.staff.name}.")
    return redirect('staffs:hod_portfolio_approvals')

def reject_designation(request, pk):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: HOD / Admin only.")
        return redirect('staffs:staff_dashboard')
    
    from .models import StaffPastDesignation
    desig = get_object_or_404(StaffPastDesignation, pk=pk)
    desig.approval_status = 'Rejected'
    desig.save()
    
    # Sync staff additional designation
    sync_staff_additional_designation(desig.staff)
    
    messages.success(request, f"Rejected designation {desig.designation} for {desig.staff.name}.")
    return redirect('staffs:hod_portfolio_approvals')


def hod_assign_post(request, staff_id):
    messages.error(request, "Direct additional post assignment from HOD dashboard is disabled. Staff must add their designation in their portfolio and upload verification documents for approval.")
    return redirect('staffs:staff_list')


def hod_manage_labs(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')
        
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: Only HOD or Admin can manage labs and classes.")
        return redirect('staffs:staff_dashboard')

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create':
            name = request.POST.get('name', '').strip()
            short_name = request.POST.get('short_name', '').strip()
            staff_id = request.POST.get('staff_id', '').strip()
            assistant_staff_id = request.POST.get('assistant_staff_id', '').strip()
            from_date = request.POST.get('from_date', '').strip() or None
            to_date = request.POST.get('to_date', '').strip() or None
            
            if not name or not short_name:
                messages.error(request, "Lab Name and Lab Short Name are required.")
            else:
                try:
                    assigned_staff = None
                    if staff_id:
                        assigned_staff = Staff.objects.get(staff_id=staff_id)
                    assigned_assistant = None
                    if assistant_staff_id:
                        assigned_assistant = Staff.objects.get(staff_id=assistant_staff_id)
                    
                    Lab.objects.create(
                        name=name, 
                        short_name=short_name, 
                        staff=assigned_staff,
                        assistant_staff=assigned_assistant,
                        from_date=from_date,
                        to_date=to_date
                    )
                    messages.success(request, f"Lab '{name}' created successfully.")
                    return redirect('staffs:hod_manage_labs')
                except Staff.DoesNotExist:
                    messages.error(request, "Selected staff member does not exist.")
                except Exception as e:
                    messages.error(request, f"Error creating lab: {str(e)}")
        
        elif action == 'edit':
            lab_id = request.POST.get('lab_id')
            name = request.POST.get('name', '').strip()
            short_name = request.POST.get('short_name', '').strip()
            staff_id = request.POST.get('staff_id', '').strip()
            assistant_staff_id = request.POST.get('assistant_staff_id', '').strip()
            from_date = request.POST.get('from_date', '').strip() or None
            to_date = request.POST.get('to_date', '').strip() or None
            
            try:
                lab = Lab.objects.get(id=lab_id)
                assigned_staff = None
                if staff_id:
                    assigned_staff = Staff.objects.get(staff_id=staff_id)
                assigned_assistant = None
                if assistant_staff_id:
                    assigned_assistant = Staff.objects.get(staff_id=assistant_staff_id)
                
                lab.name = name
                lab.short_name = short_name
                lab.staff = assigned_staff
                lab.assistant_staff = assigned_assistant
                lab.from_date = from_date
                lab.to_date = to_date
                lab.save()
                messages.success(request, f"Lab '{name}' updated successfully.")
                return redirect('staffs:hod_manage_labs')
            except Lab.DoesNotExist:
                messages.error(request, "Lab not found.")
            except Exception as e:
                messages.error(request, f"Error updating lab: {str(e)}")

        elif action == 'create_class':
            class_name = request.POST.get('class_name', '').strip()
            room_name = request.POST.get('room_name', '').strip()
            semester_raw = request.POST.get('semester', '').strip()
            from_date = request.POST.get('from_date', '').strip() or None
            to_date = request.POST.get('to_date', '').strip() or None

            semester = int(semester_raw) if semester_raw and semester_raw.isdigit() else None

            if not class_name or not room_name:
                messages.error(request, "Class Name and Class Room Name are required.")
            else:
                try:
                    ClassMapping.objects.create(
                        class_name=class_name,
                        room_name=room_name,
                        semester=semester,
                        from_date=from_date,
                        to_date=to_date
                    )
                    
                    messages.success(request, f"Class Mapping '{class_name}' ({room_name}) created successfully.")
                    return redirect('staffs:hod_manage_labs')
                except Exception as e:
                    messages.error(request, f"Error creating class mapping: {str(e)}")

        elif action == 'edit_class':
            class_id = request.POST.get('class_id')
            class_name = request.POST.get('class_name', '').strip()
            room_name = request.POST.get('room_name', '').strip()
            semester_raw = request.POST.get('semester', '').strip()
            from_date = request.POST.get('from_date', '').strip() or None
            to_date = request.POST.get('to_date', '').strip() or None

            semester = int(semester_raw) if semester_raw and semester_raw.isdigit() else None

            try:
                cm = ClassMapping.objects.get(id=class_id)

                cm.class_name = class_name
                cm.room_name = room_name
                cm.semester = semester
                cm.from_date = from_date
                cm.to_date = to_date
                cm.save()

                messages.success(request, f"Class Mapping '{class_name}' updated successfully.")
                return redirect('staffs:hod_manage_labs')
            except ClassMapping.DoesNotExist:
                messages.error(request, "Class mapping not found.")
            except Exception as e:
                messages.error(request, f"Error updating class mapping: {str(e)}")
                
    labs = Lab.objects.all().select_related('staff', 'assistant_staff').order_by('name')
    class_mappings = ClassMapping.objects.all().order_by('semester', 'class_name')
    all_staff = Staff.objects.filter(is_active=True).order_by('name')
    
    return render(request, 'staff/manage_labs.html', {
        'staff': staff,
        'labs': labs,
        'class_mappings': class_mappings,
        'all_staff': all_staff
    })


def hod_delete_lab(request, lab_id):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')
        
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: Only HOD or Admin can delete labs.")
        return redirect('staffs:staff_dashboard')
        
    try:
        lab = Lab.objects.get(id=lab_id)
        name = lab.name
        lab.delete()
        messages.success(request, f"Lab '{name}' deleted successfully.")
    except Lab.DoesNotExist:
        messages.error(request, "Lab not found.")
    except Exception as e:
        messages.error(request, f"Error deleting lab: {str(e)}")
        
    return redirect('staffs:hod_manage_labs')


def hod_delete_class_mapping(request, class_id):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    try:
        staff = Staff.objects.get(staff_id=request.session['staff_id'])
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')
        
    if not staff.is_staff_admin:
        messages.error(request, "Access Denied: Only HOD or Admin can delete class mappings.")
        return redirect('staffs:staff_dashboard')
        
    try:
        cm = ClassMapping.objects.get(id=class_id)
        name = cm.class_name
        cm.delete()
        messages.success(request, f"Class mapping '{name}' deleted successfully.")
    except ClassMapping.DoesNotExist:
        messages.error(request, "Class mapping not found.")
    except Exception as e:
        messages.error(request, f"Error deleting class mapping: {str(e)}")
        
    return redirect('staffs:hod_manage_labs')



def manage_phd_stages(request):
    """View to search, filter by stages, view details, and upload documents for Ph.D. scholars."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    
    from students.models import Student, PhDProgress, ResearchScholarProfile
    from django.db.models import Q
    
    # Scholars matching query and supervisor status
    if staff.is_staff_admin:
        students_qs = Student.objects.filter(program_level='PHD').select_related('scholar_profile', 'phd_progress')
    else:
        students_qs = Student.objects.filter(scholar_profile__supervisor=staff, program_level='PHD').select_related('scholar_profile', 'phd_progress')

    # Apply search filter
    q = request.GET.get('q', '').strip()
    if q:
        students_qs = students_qs.filter(
            Q(student_name__icontains=q) | Q(roll_number__icontains=q)
        )
        
    # Get dynamic counts per stage (before stage filter is applied)
    stage_counts = {}
    stage_choices = PhDProgress.CURRENT_STAGE_CHOICES
    for choice, name in stage_choices:
        # We need to compute counts using the supervisor/HOD restricted set
        count_qs = Student.objects.filter(program_level='PHD')
        if not staff.is_staff_admin:
            count_qs = count_qs.filter(scholar_profile__supervisor=staff)
        if q:
            count_qs = count_qs.filter(
                Q(student_name__icontains=q) | Q(roll_number__icontains=q)
            )
        # We check count of students in this stage (handling default 'RAC_REVIEW' when no progress record exists yet)
        if choice == 'RAC_REVIEW':
            stage_counts[choice] = count_qs.filter(
                Q(phd_progress__current_stage=choice) | Q(phd_progress__isnull=True)
            ).count()
        else:
            stage_counts[choice] = count_qs.filter(phd_progress__current_stage=choice).count()

    # Apply stage filter
    stage_filter = request.GET.get('stage', '').strip()
    if stage_filter:
        if stage_filter == 'RAC_REVIEW':
            students_qs = students_qs.filter(
                Q(phd_progress__current_stage=stage_filter) | Q(phd_progress__isnull=True)
            )
        else:
            students_qs = students_qs.filter(phd_progress__current_stage=stage_filter)

    # Process selected student
    selected_student = None
    selected_roll = request.GET.get('student_roll', '').strip()
    if selected_roll:
        selected_student = students_qs.filter(roll_number=selected_roll).first()
    if not selected_student and students_qs.exists():
        selected_student = students_qs.first()

    phd_progress = None
    if selected_student:
        phd_progress, _ = PhDProgress.objects.get_or_create(scholar=selected_student)
        
        # Handle staff uploads / actions
        if request.method == 'POST':
            # Check current stage
            stage = phd_progress.current_stage
            
            if stage == 'SYNOPSIS':
                if request.FILES.get('synopsis_panel_of_examiner'):
                    phd_progress.synopsis_panel_of_examiner = request.FILES.get('synopsis_panel_of_examiner')
                if request.FILES.get('synopsis_foreign_examiner'):
                    phd_progress.synopsis_foreign_examiner = request.FILES.get('synopsis_foreign_examiner')
                if request.FILES.get('synopsis_indian_examiner'):
                    phd_progress.synopsis_indian_examiner = request.FILES.get('synopsis_indian_examiner')
                    
            elif stage == 'THESIS_HARDBOUND':
                if request.FILES.get('hardbound_examiner_report'):
                    phd_progress.hardbound_examiner_report = request.FILES.get('hardbound_examiner_report')
                    
            elif stage == 'VIVA_VOCE':
                viva_date = request.POST.get('viva_date')
                viva_time = request.POST.get('viva_time')
                if viva_date:
                    phd_progress.viva_date = viva_date
                if viva_time:
                    phd_progress.viva_time = viva_time
                    
                if request.FILES.get('viva_fixation'):
                    phd_progress.viva_fixation = request.FILES.get('viva_fixation')
                if request.FILES.get('viva_student_order'):
                    phd_progress.viva_student_order = request.FILES.get('viva_student_order')
                if request.FILES.get('viva_internal_order'):
                    phd_progress.viva_internal_order = request.FILES.get('viva_internal_order')
                if request.FILES.get('viva_external_order'):
                    phd_progress.viva_external_order = request.FILES.get('viva_external_order')
                    
            elif stage == 'MEMO':
                if request.FILES.get('memo_copy'):
                    phd_progress.memo_copy = request.FILES.get('memo_copy')
                    
            elif stage == 'PROVISIONAL':
                if request.FILES.get('provisional_doc'):
                    phd_progress.provisional_doc = request.FILES.get('provisional_doc')
                    
            elif stage == 'DEGREE':
                if request.FILES.get('degree_doc'):
                    phd_progress.degree_doc = request.FILES.get('degree_doc')
                    
            phd_progress.save()
            phd_progress.check_and_advance_stage()
            messages.success(request, f"Details for {selected_student.student_name} updated successfully.")
            return redirect(f"{request.path}?student_roll={selected_student.roll_number}&stage={stage_filter}&q={q}")

    # Build student metadata list for display
    students_display = []
    for s in students_qs:
        prog, _ = PhDProgress.objects.get_or_create(scholar=s)
        stats = prog.progress_stats
        dl_info = prog.current_deadline_info
        students_display.append({
            'student': s,
            'progress': prog,
            'stats': stats,
            'dl_info': dl_info,
        })

    # If a student is selected, build their stats and details
    selected_stats = phd_progress.progress_stats if phd_progress else None
    selected_dl_info = phd_progress.current_deadline_info if phd_progress else None

    # Load all RCW reviews for selected scholar if any
    selected_rcw_reviews = None
    if selected_student:
        selected_rcw_reviews = selected_student.rcw_reviews.all().order_by('-date', '-time')

    # Staff list for guide assignment (HOD only)
    guide_staff_list = Staff.objects.filter(is_active=True).order_by('name') if staff.is_staff_admin else []
    rs_count = Student.objects.filter(program_level='PHD').count() if staff.is_staff_admin else students_qs.count()

    context = {
        'staff': staff,
        'students': students_display,
        'selected_student': selected_student,
        'phd_progress': phd_progress,
        'phd_stats': selected_stats,
        'phd_deadline_info': selected_dl_info,
        'rcw_reviews': selected_rcw_reviews,
        'stage_choices': stage_choices,
        'stage_counts': stage_counts,
        'q': q,
        'stage_filter': stage_filter,
        'guide_staff_list': guide_staff_list,
        'rs_count': rs_count,
    }
    
    return render(request, 'staff/manage_phd_stages.html', context)


def assign_phd_guide(request):
    """HOD-only: Assign or change the guide (supervisor) for a PhD scholar."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    hod = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not hod.is_staff_admin:
        messages.error(request, 'Only HOD or Admin can assign guides.')
        return redirect('staffs:manage_phd_stages')
    if request.method != 'POST':
        return redirect('staffs:manage_phd_stages')

    from students.models import Student, ResearchScholarProfile
    import datetime

    roll = request.POST.get('roll_number', '').strip()
    guide_id = request.POST.get('guide_staff_id', '').strip()
    redirect_back = request.POST.get('redirect_url', '').strip()

    student = get_object_or_404(Student, roll_number=roll, program_level='PHD')

    # Get or create a minimal profile if scholar hasn't completed registration yet
    profile, _ = ResearchScholarProfile.objects.get_or_create(
        student=student,
        defaults={
            'scholar_type': 'Full Time',
            'admission_date': datetime.date.today(),
            'supervisor': None,
        }
    )

    if guide_id:
        new_guide = get_object_or_404(Staff, staff_id=guide_id)
        old_guide_name = profile.supervisor.name if profile.supervisor else 'None'
        profile.supervisor = new_guide
        profile.save()
        messages.success(request, f'Guide for {student.student_name} changed from {old_guide_name} to {new_guide.name}.')
    else:
        profile.supervisor = None
        profile.save()
        messages.success(request, f'Guide removed for {student.student_name}.')

    if redirect_back:
        return redirect(redirect_back)
    from django.urls import reverse
    return redirect(reverse('staffs:manage_phd_stages') + f'?student_roll={roll}')


def rs_directory(request):
    """Department-wide Research Scholar Directory for HOD, Staff Admins, and Admins."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
        
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    active_role = request.session.get('active_role')
    
    # Restrict to HOD, Staff Admin, and Admin only
    if not (staff.is_hod or staff.is_staff_admin or staff.is_admin or active_role == 'HOD'):
        messages.error(request, "Access Denied: The Research Scholar Directory is only accessible to HOD and Staff Admins.")
        return redirect('staffs:staff_dashboard')
    
    from students.models import Student, PhDProgress, ResearchScholarProfile, LeaveRequest, ScholarAttendance
    from django.db.models import Q
    
    # Base queryset for PhD scholars
    scholars_qs = Student.objects.filter(program_level='PHD').select_related(
        'scholar_profile', 'phd_progress', 'scholar_profile__supervisor', 'studentdocuments'
    ).order_by('student_name')
    
    # Search filter (name, roll, reg number)
    q = request.GET.get('q', '').strip()
    if q:
        scholars_qs = scholars_qs.filter(
            Q(student_name__icontains=q) | 
            Q(roll_number__icontains=q) | 
            Q(register_number__icontains=q)
        )
        
    # Guide / Supervisor filter
    supervisor_id = request.GET.get('supervisor_id', '').strip()
    if supervisor_id:
        if supervisor_id == 'unassigned':
            scholars_qs = scholars_qs.filter(scholar_profile__supervisor__isnull=True)
        else:
            scholars_qs = scholars_qs.filter(scholar_profile__supervisor__staff_id=supervisor_id)
            
    # PhD stage filter
    stage = request.GET.get('stage', '').strip()
    if stage:
        if stage == 'RAC_REVIEW':
            scholars_qs = scholars_qs.filter(Q(phd_progress__current_stage='RAC_REVIEW') | Q(phd_progress__isnull=True))
        else:
            scholars_qs = scholars_qs.filter(phd_progress__current_stage=stage)
            
    # Ensure phd_progress objects exist
    for s in scholars_qs:
        if not hasattr(s, 'phd_progress') or s.phd_progress is None:
            PhDProgress.objects.get_or_create(scholar=s)
            
    # Summary stats
    total_phd_count = Student.objects.filter(program_level='PHD').count()
    unassigned_count = Student.objects.filter(program_level='PHD', scholar_profile__supervisor__isnull=True).count()
    
    # All staff who act as guides
    all_guides = Staff.objects.all().order_by('name')
    
    context = {
        'staff': staff,
        'scholars': scholars_qs,
        'total_phd_count': total_phd_count,
        'unassigned_count': unassigned_count,
        'all_guides': all_guides,
        'stage_choices': PhDProgress.CURRENT_STAGE_CHOICES,
        'filters': {
            'q': q,
            'supervisor_id': supervisor_id,
            'stage': stage,
        }
    }
    return render(request, 'staff/rs_directory.html', context)


def manage_department_tasks(request):
    """View to assign Department Tasks & Roles to staff members with checkboxes."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        messages.error(request, "Access Denied: Only HOD or Admin can manage department tasks and roles.")
        return redirect('staffs:staff_dashboard')

    from .models import DepartmentTask
    from django.db import transaction
    from django.http import JsonResponse
    from django.db.models import Max

    # Ensure default tasks exist
    DepartmentTask.seed_default_tasks()

    if request.method == 'POST':
        tasks = DepartmentTask.objects.all().prefetch_related('assigned_staff')
        with transaction.atomic():
            for task in tasks:
                selected_staff_ids = request.POST.getlist(f'task_{task.id}')
                task.assigned_staff.set(Staff.objects.filter(staff_id__in=selected_staff_ids))

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            return JsonResponse({'success': True, 'message': 'Department Tasks & Roles allocations updated successfully!'})

        messages.success(request, "Department Tasks & Roles allocations updated successfully!")
        return redirect('staffs:manage_department_tasks')

    tasks = DepartmentTask.objects.all().prefetch_related('assigned_staff').order_by('task_number')
    staff_members = Staff.objects.filter(is_active=True).order_by('name')

    categories = sorted(list(set(t.category for t in tasks if t.category)))
    total_tasks = tasks.count()
    total_staff = staff_members.count()
    assigned_tasks_count = sum(1 for t in tasks if t.assigned_staff.exists())
    unassigned_tasks_count = total_tasks - assigned_tasks_count

    max_num = tasks.aggregate(Max('task_number'))['task_number__max'] or 0
    next_task_number = max_num + 1

    context = {
        'staff': staff,
        'tasks': tasks,
        'staff_members': staff_members,
        'categories': categories,
        'total_tasks': total_tasks,
        'total_staff': total_staff,
        'assigned_tasks_count': assigned_tasks_count,
        'unassigned_tasks_count': unassigned_tasks_count,
        'next_task_number': next_task_number,
    }
    return render(request, 'staff/department_tasks.html', context)


def add_department_task(request):
    """View to dynamically add a new Department Task / Role."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            from django.http import JsonResponse
            return JsonResponse({'success': False, 'error': 'Access Denied: Only HOD or Admin can add department tasks.'}, status=403)
        messages.error(request, "Access Denied: Only HOD or Admin can add department tasks.")
        return redirect('staffs:manage_department_tasks')

    from .models import DepartmentTask
    from django.http import JsonResponse

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        category = request.POST.get('category', '').strip() or "Department Administration"
        task_number_str = request.POST.get('task_number', '').strip()
        assigned_staff_ids = request.POST.getlist('assigned_staff')

        if not name:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
                return JsonResponse({'success': False, 'error': 'Task / Role Name is required.'}, status=400)
            messages.error(request, "Task / Role Name is required.")
            return redirect('staffs:manage_department_tasks')

        task_number = None
        if task_number_str:
            try:
                task_number = int(task_number_str)
                if DepartmentTask.objects.filter(task_number=task_number).exists():
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
                        return JsonResponse({'success': False, 'error': f'Task number {task_number} is already in use.'}, status=400)
                    messages.error(request, f'Task number {task_number} is already in use.')
                    return redirect('staffs:manage_department_tasks')
            except ValueError:
                task_number = None

        task = DepartmentTask(name=name, category=category)
        if task_number is not None:
            task.task_number = task_number
        task.save()

        if assigned_staff_ids:
            assigned_staff = Staff.objects.filter(staff_id__in=assigned_staff_ids)
            task.assigned_staff.set(assigned_staff)

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            assigned_list = [{'staff_id': s.staff_id, 'name': s.name} for s in task.assigned_staff.all()]
            return JsonResponse({
                'success': True,
                'message': f'Task #{task.task_number} ("{task.name}") created successfully!',
                'task': {
                    'id': task.id,
                    'task_number': task.task_number,
                    'name': task.name,
                    'category': task.category,
                    'assigned_count': task.assigned_staff.count(),
                    'assigned_staff': assigned_list
                }
            })

        messages.success(request, f'Department Task "{task.name}" created successfully!')
        return redirect('staffs:manage_department_tasks')

    return redirect('staffs:manage_department_tasks')


def edit_department_task(request, task_id):
    """View to dynamically edit an existing Department Task / Role."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            from django.http import JsonResponse
            return JsonResponse({'success': False, 'error': 'Access Denied.'}, status=403)
        messages.error(request, "Access Denied.")
        return redirect('staffs:manage_department_tasks')

    from .models import DepartmentTask
    from django.http import JsonResponse

    task = get_object_or_404(DepartmentTask, id=task_id)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        category = request.POST.get('category', '').strip() or "Department Administration"
        task_number_str = request.POST.get('task_number', '').strip()

        if not name:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
                return JsonResponse({'success': False, 'error': 'Task / Role Name is required.'}, status=400)
            messages.error(request, "Task / Role Name is required.")
            return redirect('staffs:manage_department_tasks')

        if task_number_str:
            try:
                task_number = int(task_number_str)
                if DepartmentTask.objects.filter(task_number=task_number).exclude(id=task.id).exists():
                    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
                        return JsonResponse({'success': False, 'error': f'Task number {task_number} is already in use.'}, status=400)
                    messages.error(request, f'Task number {task_number} is already in use.')
                    return redirect('staffs:manage_department_tasks')
                task.task_number = task_number
            except ValueError:
                pass

        task.name = name
        task.category = category
        task.save()

        if 'assigned_staff' in request.POST:
            assigned_staff_ids = request.POST.getlist('assigned_staff')
            task.assigned_staff.set(Staff.objects.filter(staff_id__in=assigned_staff_ids))

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            assigned_list = [{'staff_id': s.staff_id, 'name': s.name} for s in task.assigned_staff.all()]
            return JsonResponse({
                'success': True,
                'message': f'Task #{task.task_number} updated successfully.',
                'task': {
                    'id': task.id,
                    'task_number': task.task_number,
                    'name': task.name,
                    'category': task.category,
                    'assigned_count': task.assigned_staff.count(),
                    'assigned_staff': assigned_list
                }
            })

        messages.success(request, f'Department Task "{task.name}" updated successfully!')
        return redirect('staffs:manage_department_tasks')

    return redirect('staffs:manage_department_tasks')


def delete_department_task(request, task_id):
    """View to dynamically delete a Department Task / Role."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            from django.http import JsonResponse
            return JsonResponse({'success': False, 'error': 'Access Denied.'}, status=403)
        messages.error(request, "Access Denied.")
        return redirect('staffs:manage_department_tasks')

    from .models import DepartmentTask
    from django.http import JsonResponse

    task = get_object_or_404(DepartmentTask, id=task_id)

    if request.method == 'POST':
        task_name = task.name
        task_num = task.task_number
        task.delete()

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            return JsonResponse({
                'success': True,
                'message': f'Task #{task_num} ("{task_name}") deleted successfully.'
            })

        messages.success(request, f'Task #{task_num} ("{task_name}") deleted successfully.')
        return redirect('staffs:manage_department_tasks')

    return redirect('staffs:manage_department_tasks')


def export_staff_tasks_csv(request):
    """Generates downloadable CSV report of staff members with assigned department tasks/roles."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        messages.error(request, "Access Denied.")
        return redirect('staffs:staff_dashboard')

    import csv
    from django.http import HttpResponse
    from .models import DepartmentTask

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="staff_department_roles_report.csv"'
    response.write('\ufeff')

    writer = csv.writer(response)
    writer.writerow([
        'Staff ID', 'Salutation', 'Name', 'Designation', 'Department',
        'Email', 'Mobile', 'Primary Role', 'Total Assigned Tasks', 'Assigned Additional Tasks / Roles'
    ])

    staff_qs = Staff.objects.filter(is_active=True).prefetch_related('assigned_department_tasks').order_by('name')
    for member in staff_qs:
        tasks = [f"{t.task_number}. {t.name}" for t in member.assigned_department_tasks.all()]
        writer.writerow([
            member.staff_id,
            member.salutation or '',
            member.name,
            member.designation or '',
            member.department or '',
            member.email or '',
            member.mobile_number or '',
            member.role,
            len(tasks),
            "; ".join(tasks) if tasks else "No additional tasks assigned"
        ])

    return response


def export_task_matrix_csv(request):
    """Generates downloadable CSV matrix (Staff vs 58 Department Tasks)."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff or (staff.role != 'HOD' and not staff.is_admin):
        messages.error(request, "Access Denied.")
        return redirect('staffs:staff_dashboard')

    import csv
    from django.http import HttpResponse
    from .models import DepartmentTask

    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = 'attachment; filename="department_task_allocation_matrix.csv"'
    response.write('\ufeff')

    writer = csv.writer(response)
    all_tasks = DepartmentTask.objects.all().order_by('task_number')

    header = ['Staff ID', 'Staff Name', 'Designation', 'Primary Role'] + [f"[{t.task_number}] {t.name}" for t in all_tasks]
    writer.writerow(header)

    staff_qs = Staff.objects.filter(is_active=True).prefetch_related('assigned_department_tasks').order_by('name')
    for member in staff_qs:
        assigned_ids = set(member.assigned_department_tasks.values_list('id', flat=True))
        row = [
            member.staff_id,
            member.name,
            member.designation or '',
            member.role
        ]
        for task in all_tasks:
            row.append("YES" if task.id in assigned_ids else "NO")
        writer.writerow(row)

    return response


def office_manage_document_requests(request):
    """
    Office Staff view to manage student original document / marksheet requests (X, XII, TC, etc.).
    Workflow: Pending -> Ready for Collection -> Collected (Not Returned) -> Returned.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])

    # Allow Office Staff, HOD, and Admin
    if staff.role not in ['Office Staff', 'HOD'] and not staff.is_admin:
        messages.error(request, "Access Denied: You are not authorized as Office Staff.")
        return redirect('staffs:staff_dashboard')

    from students.models import DocumentRequest
    from django.utils import timezone

    if request.method == 'POST':
        action = request.POST.get('action')
        req_id = request.POST.get('request_id')
        doc_req = get_object_or_404(DocumentRequest, id=req_id)

        if action == 'ready':
            doc_req.status = 'Ready for Collection'
            doc_req.ready_at = timezone.now()
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                doc_req.office_remarks = remarks
            doc_req.save()

            messages.success(
                request,
                f"Document request for {doc_req.student.student_name} ({doc_req.document_type}) marked as Ready for Collection."
            )

            # Send Email Notification to Student
            if doc_req.student.student_email:
                try:
                    from django.core.mail import send_mail
                    from django.conf import settings

                    subject = f"SSMS Notice: Your Original {doc_req.document_type} is Ready for Collection"
                    message = (
                        f"Dear {doc_req.student.student_name},\n\n"
                        f"Your request to borrow original document ({doc_req.document_type}) has been approved and is READY FOR COLLECTION at the Department Office.\n\n"
                        f"Request Details:\n"
                        f"- Student Roll No: {doc_req.student.roll_number}\n"
                        f"- Document: {doc_req.document_type}\n"
                        f"- Reason: {doc_req.reason}\n\n"
                        f"Important Note: This is a borrowed original document. Once collected, you are required to return it to the office after your work is completed.\n\n"
                        f"Regards,\nDepartment Office Staff\nSSMS System"
                    )
                    send_mail(
                        subject,
                        message,
                        settings.DEFAULT_FROM_EMAIL,
                        [doc_req.student.student_email],
                        fail_silently=True
                    )
                except Exception as e:
                    print(f"Failed to send email notification to student: {e}")

        elif action == 'collected':
            # Mark as Collected -> Automatically set status to 'Collected (Not Returned)'
            doc_req.status = 'Collected (Not Returned)'
            doc_req.collected_at = timezone.now()
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                doc_req.office_remarks = remarks
            doc_req.save()

            messages.info(
                request,
                f"Document marked as Collected by {doc_req.student.student_name}. Status changed to 'Collected (Not Returned)'."
            )

        elif action == 'returned':
            # Student returns physical document
            doc_req.status = 'Returned'
            doc_req.returned_at = timezone.now()
            remarks = request.POST.get('office_remarks', '').strip()
            if remarks:
                doc_req.office_remarks = remarks
            doc_req.save()

            messages.success(
                request,
                f"Original {doc_req.document_type} successfully returned by {doc_req.student.student_name}. Workflow completed!"
            )

        elif action == 'reject':
            rejection_reason = request.POST.get('rejection_reason', '').strip()
            doc_req.status = 'Rejected'
            doc_req.rejection_reason = rejection_reason or 'Request rejected by Department Office.'
            doc_req.save()

            messages.warning(
                request,
                f"Document request for {doc_req.student.student_name} ({doc_req.document_type}) was rejected."
            )

            if doc_req.student.student_email:
                try:
                    from django.core.mail import send_mail
                    from django.conf import settings

                    subject = f"SSMS Notice: Document Request Update ({doc_req.document_type})"
                    message = (
                        f"Dear {doc_req.student.student_name},\n\n"
                        f"Your request to borrow {doc_req.document_type} could not be approved.\n\n"
                        f"Reason for rejection: {doc_req.rejection_reason}\n\n"
                        f"Please contact the Department Office for further queries.\n\n"
                        f"Regards,\nDepartment Office Staff"
                    )
                    send_mail(
                        subject,
                        message,
                        settings.DEFAULT_FROM_EMAIL,
                        [doc_req.student.student_email],
                        fail_silently=True
                    )
                except Exception as e:
                    print(f"Failed to send rejection email: {e}")

        return redirect('staffs:office_manage_document_requests')

    all_requests = DocumentRequest.objects.select_related('student').order_by('-updated_at')

    pending_list = all_requests.filter(status='Pending')
    ready_list = all_requests.filter(status='Ready for Collection')
    borrowed_list = all_requests.filter(status='Collected (Not Returned)')
    completed_list = all_requests.filter(status__in=['Returned', 'Rejected'])

    context = {
        'staff': staff,
        'all_requests': all_requests,
        'pending_list': pending_list,
        'ready_list': ready_list,
        'borrowed_list': borrowed_list,
        'completed_list': completed_list,
        'pending_count': pending_list.count(),
        'ready_count': ready_list.count(),
        'borrowed_count': borrowed_list.count(),
    }
    return render(request, 'staff/office_document_requests.html', context)


def update_staff_roles(request, staff_id):
    """Allows HOD or Admin to dynamically update assigned roles for any staff member at any time."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    current_staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not current_staff or (current_staff.role != 'HOD' and not current_staff.is_admin):
        messages.error(request, "Access Denied: Only HOD or Admin can manage staff roles.")
        return redirect('staffs:staff_list')

    target_staff = get_object_or_404(Staff, staff_id=staff_id)

    if request.method == 'POST':
        primary_role = request.POST.get('primary_role') or request.POST.get('core_role')
        additional_roles = request.POST.getlist('additional_roles')

        # Fallback for legacy form submission format
        roles_list = request.POST.getlist('staff_roles')
        if not primary_role and roles_list:
            CORE_ROLES = {'HOD', 'Class Incharge', 'Course Incharge', 'Office Staff', 'Technical Officer'}
            core_in_list = [r for r in roles_list if r in CORE_ROLES]
            if core_in_list:
                primary_role = core_in_list[0]
            else:
                primary_role = roles_list[0]
            additional_roles = [r for r in roles_list if r != primary_role]

        if not primary_role:
            messages.error(request, "Please select a primary core role for the staff member.")
            return redirect(request.META.get('HTTP_REFERER', 'staffs:staff_list'))

        target_staff.role = primary_role
        
        TEACHING_ADDITIONAL = {'Scholarship Officer', 'Timetable Incharge', 'Placement Officer', 'Student Coordinator', 'Attendance Incharge'}
        NON_TEACHING_ADDITIONAL = {'Bonafide Issuing', 'Marksheet Requests', 'Marksheet & Document Requests', 'Scholarship Management'}
        
        if primary_role in ['Office Staff', 'Technical Officer']:
            valid_additional = [r for r in additional_roles if r in NON_TEACHING_ADDITIONAL]
        else:
            valid_additional = [r for r in additional_roles if r in TEACHING_ADDITIONAL]
            
        target_staff.secondary_roles = ", ".join(valid_additional) if valid_additional else ""

        all_roles_set = set([primary_role] + valid_additional)

        target_staff.is_scholarship_officer = ('Scholarship Officer' in all_roles_set or 'Scholarship Management' in all_roles_set)
        target_staff.is_timetable_incharge = ('Timetable Incharge' in all_roles_set)
        is_admin_param = request.POST.get('is_admin')
        if primary_role == 'HOD' or 'HOD' in all_roles_set or 'Admin' in additional_roles or is_admin_param == 'true':
            target_staff.is_admin = True
        else:
            target_staff.is_admin = False

        if 'Class Incharge' in all_roles_set:
            assigned_sem = request.POST.get('assigned_semester')
            assigned_b = request.POST.get('assigned_batch', 'All')
            target_staff.assigned_semester = int(assigned_sem) if (assigned_sem and assigned_sem.isdigit()) else None
            target_staff.assigned_batch = assigned_b if assigned_b in ['All', 'A', 'B'] else 'All'
        else:
            target_staff.assigned_semester = None
            target_staff.assigned_batch = 'All'

        from django.core.exceptions import ValidationError
        try:
            target_staff.full_clean()
            target_staff.save()
            messages.success(request, f"Roles updated successfully for {target_staff.salutation} {target_staff.name}!")
        except ValidationError as e:
            msg_str = ""
            if hasattr(e, 'message_dict'):
                msg_str = "; ".join([f"{k}: {', '.join(v)}" for k, v in e.message_dict.items()])
            elif hasattr(e, 'messages'):
                msg_str = "; ".join(e.messages)
            else:
                msg_str = str(e)
            messages.error(request, f"Cannot update roles: {msg_str}")

        return redirect(request.META.get('HTTP_REFERER', 'staffs:staff_list'))

    return redirect('staffs:staff_list')


def admin_portal_dashboard(request):
    """
    Dedicated Custom Admin Portal for HOD & Administrators.
    Provides complete CRUD and system management bypassing standard Django Admin.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from staffs.models import Timetable
    from students.models import BonafideRequest, DocumentRequest, LeaveRequest

    current_staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not current_staff or (current_staff.role != 'HOD' and not current_staff.is_admin):
        messages.error(request, "Access Denied: Custom Admin Portal is restricted to HOD and Administrators.")
        return redirect('staffs:staff_dashboard')

    active_section = request.GET.get('section', 'overview')
    query = request.GET.get('q', '').strip()
    sem_filter = request.GET.get('semester', '').strip()
    batch_filter = request.GET.get('batch', '').strip()
    role_filter = request.GET.get('role', '').strip()
    sort_by = request.GET.get('sort_by', 'roll_asc')

    # Handle Admin POST Actions (e.g. quick password reset, status toggle, publish timetable)
    if request.method == 'POST':
        admin_action = request.POST.get('admin_action')
        if admin_action == 'reset_password':
            target_type = request.POST.get('target_type')  # 'staff' or 'student'
            target_id = request.POST.get('target_id')
            new_pass = request.POST.get('new_password', '').strip()

            if target_type == 'staff':
                st = Staff.objects.filter(staff_id=target_id).first()
                if st and new_pass:
                    st.set_password(new_pass)
                    st.save()
                    messages.success(request, f"Password successfully updated for Staff {st.staff_id} ({st.name}).")
            elif target_type == 'student':
                std = Student.objects.filter(roll_number=target_id).first()
                if std and new_pass:
                    std.set_password(new_pass)
                    std.save()
                    messages.success(request, f"Password successfully updated for Student {std.roll_number} ({std.student_name}).")

        elif admin_action == 'toggle_staff_status':
            target_id = request.POST.get('target_id')
            st = Staff.objects.filter(staff_id=target_id).first()
            if st:
                st.is_active = not getattr(st, 'is_active', True)
                st.save()
                status_str = "Activated" if st.is_active else "Deactivated"
                messages.info(request, f"Staff {st.staff_id} ({st.name}) status updated to {status_str}.")

        elif admin_action == 'publish_timetable':
            target_sem = request.POST.get('semester')
            if target_sem:
                try:
                    sem_num = int(target_sem)
                    from .utils import auto_unpublish_expired_timetables
                    today_date_val = timezone.localtime(timezone.now()).date()
                    auto_unpublish_expired_timetables(today_date_val)
                    t_qs = Timetable.objects.filter(semester=sem_num)
                    new_val = not t_qs.filter(is_published=True).exists()
                    if new_val:
                        expired_to = t_qs.filter(to_date__isnull=False, to_date__lt=today_date_val).values_list('to_date', flat=True).first()
                        if expired_to:
                            messages.error(request, f"Cannot publish Semester {sem_num}: Effective To Date ({expired_to.strftime('%d-%b-%Y')}) has already passed. Update Effective Dates first.")
                            return redirect(f"{request.path}?section={active_section}")
                    t_qs.update(is_published=new_val)
                    if new_val:
                        try:
                            create_timetable_version_snapshot(
                                academic_year='2026-2027',
                                semester=sem_num,
                                staff_user=current_staff,
                                version_name=f"Published via Custom Admin (Sem {sem_num})"
                            )
                        except Exception:
                            pass
                    status_text = "Published" if new_val else "Unpublished"
                    messages.success(request, f"Semester {sem_num} Timetable is now {status_text}!")
                except ValueError:
                    pass

        elif admin_action == 'toggle_semester_status':
            target_sem = request.POST.get('semester')
            if target_sem:
                try:
                    sem_num = int(target_sem)
                    if 1 <= sem_num <= 8:
                        from .models import SemesterSetting
                        setting_obj, _ = SemesterSetting.objects.get_or_create(
                            semester=sem_num,
                            defaults={'is_enabled': True, 'updated_by': current_staff}
                        )
                        setting_obj.is_enabled = not setting_obj.is_enabled
                        setting_obj.updated_by = current_staff
                        setting_obj.save()
                        state_label = "Enabled" if setting_obj.is_enabled else "Disabled"
                        messages.success(request, f"Semester {sem_num} is now {state_label}!")
                except ValueError:
                    pass

        return redirect(f"{request.path}?section={active_section}")

    # Core System Summary Stats
    total_staff = Staff.objects.count()
    total_students = Student.objects.count()
    total_subjects = Subject.objects.count()
    published_tt_count = Timetable.objects.filter(is_published=True).values('semester').distinct().count()

    pending_bonafides = BonafideRequest.objects.filter(status='Pending').count()
    pending_doc_requests = DocumentRequest.objects.filter(status='Pending').count()
    pending_leaves = LeaveRequest.objects.filter(status='Pending').count()

    # Dynamic Model Auto-Discovery across installed apps
    from django.apps import apps
    from django.forms.models import modelform_factory

    all_models_by_app = {}
    for model_cls in apps.get_models():
        app_lbl = model_cls._meta.app_label
        if app_lbl in ['staffs', 'students', 'auth', 'django.contrib.admin', 'webpush']:
            if app_lbl not in all_models_by_app:
                all_models_by_app[app_lbl] = []
            all_models_by_app[app_lbl].append({
                'model_name': model_cls.__name__,
                'verbose_name': model_cls._meta.verbose_name_plural.title(),
                'app_label': app_lbl,
            })

    # Generic Dynamic Model CRUD Handling
    app_label = request.GET.get('app_label')
    model_name = request.GET.get('model_name')
    target_pk = request.GET.get('pk')

    target_model_cls = None
    target_model_meta = None
    model_objects_qs = None
    model_fields = []
    dynamic_form = None
    formatted_objects = []

    if app_label and model_name:
        try:
            target_model_cls = apps.get_model(app_label, model_name)
            target_model_meta = target_model_cls._meta
        except LookupError:
            target_model_cls = None

    if target_model_cls:
        exclude_fields = []
        if model_name in ['Student', 'Staff']:
            exclude_fields.append('password')

        # Generic POST Handling (Save & Delete for any model object)
        if request.method == 'POST':
            admin_action = request.POST.get('admin_action')

            if admin_action == 'save_model_object':
                instance = None
                if target_pk:
                    instance = target_model_cls.objects.filter(pk=target_pk).first()

                DynamicFormClass = modelform_factory(target_model_cls, fields='__all__', exclude=exclude_fields if exclude_fields else None)
                form_inst = DynamicFormClass(request.POST, request.FILES, instance=instance)
                if form_inst.is_valid():
                    obj = form_inst.save()
                    action_str = "updated" if instance else "created"
                    messages.success(request, f"{target_model_meta.verbose_name.title()} record '{obj}' successfully {action_str}!")
                    return redirect(f"{request.path}?section=model_list&app_label={app_label}&model_name={model_name}")
                else:
                    dynamic_form = form_inst
                    active_section = 'model_form'

            elif admin_action == 'delete_model_object':
                if target_pk:
                    obj = target_model_cls.objects.filter(pk=target_pk).first()
                    if obj:
                        obj_repr = str(obj)
                        obj.delete()
                        messages.warning(request, f"{target_model_meta.verbose_name.title()} record '{obj_repr}' was deleted.")
                return redirect(f"{request.path}?section=model_list&app_label={app_label}&model_name={model_name}")

            elif admin_action == 'bulk_delete_objects':
                selected_pks = request.POST.getlist('selected_pks')
                if selected_pks:
                    count, _ = target_model_cls.objects.filter(pk__in=selected_pks).delete()
                    messages.warning(request, f"Bulk Action: Deleted {count} records from {target_model_meta.verbose_name.title()}.")
                return redirect(f"{request.path}?section=model_list&app_label={app_label}&model_name={model_name}")

            elif admin_action == 'export_model_csv':
                import csv
                response = HttpResponse(content_type='text/csv')
                response['Content-Disposition'] = f'attachment; filename="{app_label}_{model_name}_export.csv"'
                writer = csv.writer(response)

                fields_to_export = [f.name for f in target_model_meta.fields if not f.is_relation or f.many_to_one]
                writer.writerow(['Representation'] + [f.replace('_', ' ').title() for f in fields_to_export])

                for obj in target_model_cls.objects.all()[:1000]:
                    row = [str(obj)]
                    for fn in fields_to_export:
                        try:
                            val = getattr(obj, fn, '')
                            if callable(val):
                                val = val()
                        except Exception:
                            val = ''
                        row.append(str(val) if val is not None else '')
                    writer.writerow(row)
                return response

        # Generic GET Handling (Roster Table & Dynamic Form)
        if active_section == 'model_list':
            model_fields = [f for f in target_model_meta.fields if not f.is_relation or f.many_to_one][:6]
            model_objects_qs = target_model_cls.objects.all()
            if query:
                char_fields = [f.name for f in target_model_meta.fields if f.get_internal_type() in ['CharField', 'TextField', 'EmailField']]
                if char_fields:
                    q_obj = Q()
                    for cf in char_fields[:4]:
                        q_obj |= Q(**{f"{cf}__icontains": query})
                    model_objects_qs = model_objects_qs.filter(q_obj)

            f_names = [f.name for f in model_fields]
            for obj in model_objects_qs[:150]:
                row_vals = []
                for fn in f_names:
                    try:
                        val = getattr(obj, fn, '—')
                        if callable(val):
                            val = val()
                    except Exception:
                        val = '—'
                    row_vals.append(str(val) if val is not None else '—')
                formatted_objects.append({
                    'pk': obj.pk,
                    'repr': str(obj),
                    'field_values': row_vals,
                })

        elif active_section == 'model_form' and dynamic_form is None:
            instance = None
            if target_pk:
                instance = target_model_cls.objects.filter(pk=target_pk).first()
            DynamicFormClass = modelform_factory(target_model_cls, fields='__all__', exclude=exclude_fields if exclude_fields else None)
            dynamic_form = DynamicFormClass(instance=instance)

    # Section Data Querying
    staff_list = None
    student_list_qs = None
    subject_list_qs = None
    timetable_summary = []
    audit_logs = []

    if active_section == 'staff':
        staff_list = Staff.objects.all().order_by('staff_id')
        if query:
            staff_list = staff_list.filter(Q(name__icontains=query) | Q(staff_id__icontains=query) | Q(email__icontains=query))
        if role_filter:
            staff_list = staff_list.filter(Q(role=role_filter) | Q(secondary_roles__icontains=role_filter))

    elif active_section == 'students':
        student_list_qs = Student.objects.all()
        if query:
            student_list_qs = student_list_qs.filter(Q(student_name__icontains=query) | Q(roll_number__icontains=query) | Q(student_email__icontains=query))
        if sem_filter:
            try:
                sem_n = int(sem_filter)
                student_list_qs = student_list_qs.filter(current_semester=sem_n)
            except ValueError:
                pass
        if batch_filter in ['A', 'B']:
            student_list_qs = student_list_qs.filter(lab_batch=batch_filter)

        if sort_by == 'roll_desc':
            student_list_qs = student_list_qs.order_by('-roll_number')
        elif sort_by in ['name_asc', 'name']:
            student_list_qs = student_list_qs.order_by('student_name')
        elif sort_by == 'name_desc':
            student_list_qs = student_list_qs.order_by('-student_name')
        else:
            student_list_qs = student_list_qs.order_by('roll_number')

    elif active_section == 'courses':
        subject_list_qs = Subject.objects.all().select_related('staff', 'staff_batch_b').order_by('semester', 'code')
        if query:
            subject_list_qs = subject_list_qs.filter(Q(code__icontains=query) | Q(name__icontains=query))
        if sem_filter:
            try:
                subject_list_qs = subject_list_qs.filter(semester=int(sem_filter))
            except ValueError:
                pass

    elif active_section == 'timetables':
        from .models import SemesterSetting
        from .utils import auto_unpublish_expired_timetables
        auto_unpublish_expired_timetables()
        disabled_sems = SemesterSetting.get_disabled_semesters()
        for s in range(1, 9):
            is_pub = Timetable.objects.filter(semester=s, is_published=True).exists()
            entry_cnt = Timetable.objects.filter(semester=s).count()
            timetable_summary.append({
                'semester': s,
                'is_published': is_pub,
                'is_enabled': (s not in disabled_sems),
                'entry_count': entry_cnt
            })

    elif active_section == 'logs':
        try:
            from staffs.models import AuditLog
            audit_logs = AuditLog.objects.all().order_by('-timestamp')[:100]
        except Exception:
            audit_logs = []


    context = {
        'current_staff': current_staff,
        'active_section': active_section,
        'query': query,
        'sem_filter': sem_filter,
        'batch_filter': batch_filter,
        'role_filter': role_filter,
        'sort_by': sort_by,
        'total_staff': total_staff,
        'total_students': total_students,
        'total_subjects': total_subjects,
        'published_tt_count': published_tt_count,
        'pending_bonafides': pending_bonafides,
        'pending_doc_requests': pending_doc_requests,
        'pending_leaves': pending_leaves,
        'staff_list': staff_list,
        'student_list': student_list_qs[:250] if student_list_qs is not None else None,
        'subject_list': subject_list_qs,
        'timetable_summary': timetable_summary,
        'audit_logs': audit_logs,
        'all_models_by_app': all_models_by_app,
        'app_label': app_label,
        'model_name': model_name,
        'target_model_meta': target_model_meta,
        'model_fields': model_fields,
        'model_objects': model_objects_qs[:150] if model_objects_qs is not None else None,
        'formatted_objects': formatted_objects,
        'dynamic_form': dynamic_form,
        'target_pk': target_pk,
    }

    return render(request, 'staff/custom_admin_portal.html', context)


def _hex_to_rgb(hex_str, default=(90, 125, 124)):
    s = (hex_str or '').strip().lstrip('#')
    if len(s) == 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    return default


def _team_badge_style(color_hex):
    """Returns light background tint, border, and readable dark text hex colors for a team color."""
    r, g, b = _hex_to_rgb(color_hex)
    bg_r = int(r * 0.14 + 255 * 0.86)
    bg_g = int(g * 0.14 + 255 * 0.86)
    bg_b = int(b * 0.14 + 255 * 0.86)
    bd_r = int(r * 0.35 + 255 * 0.65)
    bd_g = int(g * 0.35 + 255 * 0.65)
    bd_b = int(b * 0.35 + 255 * 0.65)
    txt_r = max(0, int(r * 0.68))
    txt_g = max(0, int(g * 0.68))
    txt_b = max(0, int(b * 0.68))
    return {
        'bg_hex': f'#{bg_r:02x}{bg_g:02x}{bg_b:02x}',
        'border_hex': f'#{bd_r:02x}{bd_g:02x}{bd_b:02x}',
        'text_hex': f'#{txt_r:02x}{txt_g:02x}{txt_b:02x}',
        'excel_fill': f'{bg_r:02X}{bg_g:02X}{bg_b:02X}',
        'excel_font': f'{txt_r:02X}{txt_g:02X}{txt_b:02X}',
    }


def _validate_and_prepare_logo(uploaded_file):
    """Validates uploaded sports team logo image extension and size."""
    import os
    from django.core.exceptions import ValidationError
    from ssm.validators import validate_file_size

    ext = os.path.splitext(uploaded_file.name or '')[1].lower()
    allowed_exts = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.svg'}
    if ext not in allowed_exts:
        return "Logo must be an image file (.png, .jpg, .jpeg, .webp, .gif, or .svg)."
    try:
        validate_file_size(uploaded_file)
    except ValidationError as exc:
        return "; ".join(exc.messages)
    return None


def hod_sports_teams(request):
    """
    Extracurricular Activities - HOD Sports Team Management Console.
    Supports dynamic team names, team logos, adding/editing teams, and balanced student allocation.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    
    # Check HOD or Admin access
    if not (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD'):
        messages.error(request, "Access Denied: Sports Team Management is reserved for Head of Department / Admin.")
        return redirect('staffs:staff_dashboard')

    from students.models import Student, SportsTeam, SportsTeamAllocation
    from django.urls import reverse
    from django.db.models import Max
    import re

    SportsTeam.ensure_defaults()
    all_teams = list(SportsTeam.objects.all().order_by('display_order', 'id'))
    active_teams = [t for t in all_teams if t.is_active]
    TEAMS = [t.code for t in active_teams]
    
    selected_academic_year = request.GET.get('academic_year', '2025-2026')
    if request.method == 'POST':
        selected_academic_year = request.POST.get('academic_year', '2025-2026')

    # Base Queryset: Registered UG Current 1st to 4th Year Students Only (Sem 1 to 8), excluding PG, PhD, and unregistered students (is_password_changed=False)
    def get_ug_students():
        return Student.objects.select_related('personalinfo').filter(
            current_semester__gte=1,
            current_semester__lte=8,
            is_password_changed=True
        ).exclude(
            program_level__in=['PG', 'PHD']
        ).filter(
            scholar_profile__isnull=True
        )

    # Ensure unregistered (is_password_changed=False), PG, and PhD students have sports_team cleared
    invalid_students = Student.objects.filter(
        Q(is_password_changed=False) | Q(current_semester__gt=8) | Q(program_level__in=['PG', 'PHD']) | Q(scholar_profile__isnull=False)
    )
    SportsTeamAllocation.objects.filter(student__in=invalid_students, academic_year=selected_academic_year).delete()

    if request.method == 'POST':
        action = request.POST.get('action')
        redirect_url = f"{reverse('staffs:hod_sports_teams')}?academic_year={selected_academic_year}"

        if action == 'update_team':
            team_id = request.POST.get('team_id')
            team = get_object_or_404(SportsTeam, id=team_id)
            new_name = (request.POST.get('name') or '').strip()
            color_hex = (request.POST.get('color_hex') or '').strip()
            is_active_val = request.POST.get('is_active') in ('on', 'true', '1')
            remove_logo = request.POST.get('remove_logo') == '1'

            if not new_name:
                messages.error(request, "Team name cannot be empty.")
                return redirect(redirect_url)

            if not is_active_val and SportsTeam.objects.filter(is_active=True).exclude(id=team.id).count() == 0:
                messages.error(request, "At least one sports team must remain active.")
                return redirect(redirect_url)

            if re.match(r'^#[0-9A-Fa-f]{6}$', color_hex):
                team.color_hex = color_hex.lower()

            if remove_logo:
                if team.logo:
                    team.logo.delete(save=False)
                team.logo = None

            if 'logo' in request.FILES and request.FILES['logo']:
                logo_file = request.FILES['logo']
                logo_err = _validate_and_prepare_logo(logo_file)
                if logo_err:
                    messages.error(request, logo_err)
                    return redirect(redirect_url)
                if team.logo:
                    team.logo.delete(save=False)
                team.logo = logo_file

            team.name = new_name[:100]
            team.is_active = is_active_val
            team.save()
            messages.success(request, f"Updated sports team '{team.name}'.")
            return redirect(redirect_url)

        elif action == 'create_team':
            new_name = (request.POST.get('name') or '').strip()
            color_hex = (request.POST.get('color_hex') or '#5a7d7c').strip()
            if not new_name:
                messages.error(request, "Please enter a name for the new sports team.")
                return redirect(redirect_url)
            if not re.match(r'^#[0-9A-Fa-f]{6}$', color_hex):
                color_hex = '#5a7d7c'

            existing_codes = set(SportsTeam.objects.values_list('code', flat=True))
            code = None
            for letter in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ':
                candidate = f"Team {letter}"
                if candidate not in existing_codes:
                    code = candidate
                    break
            if not code:
                idx = SportsTeam.objects.count() + 1
                while f"Team {idx}" in existing_codes:
                    idx += 1
                code = f"Team {idx}"

            logo_file = request.FILES.get('logo')
            if logo_file:
                logo_err = _validate_and_prepare_logo(logo_file)
                if logo_err:
                    messages.error(request, logo_err)
                    return redirect(redirect_url)

            max_order = SportsTeam.objects.aggregate(Max('display_order'))['display_order__max'] or 0
            team = SportsTeam.objects.create(
                code=code,
                name=new_name[:100],
                color_hex=color_hex.lower(),
                logo=logo_file,
                display_order=max_order + 1,
                is_active=True,
            )
            messages.success(request, f"Created new sports team '{team.name}'.")
            return redirect(redirect_url)

        elif action == 'delete_team':
            team_id = request.POST.get('team_id')
            team = get_object_or_404(SportsTeam, id=team_id)
            alloc_count = SportsTeamAllocation.objects.filter(sports_team=team.code).count()
            if alloc_count > 0:
                messages.error(
                    request,
                    f"Cannot delete '{team.name}' because {alloc_count} student allocation(s) use it. Clear or reshuffle teams first."
                )
                return redirect(redirect_url)
            if SportsTeam.objects.filter(is_active=True).exclude(id=team.id).count() == 0:
                messages.error(request, "At least one active sports team must remain.")
                return redirect(redirect_url)
            t_name = team.name
            if team.logo:
                team.logo.delete(save=False)
            team.delete()
            messages.success(request, f"Deleted sports team '{t_name}'.")
            return redirect(redirect_url)

        elif action in ['assign_unassigned', 'auto_assign', 'shuffle']:
            import random

            if not TEAMS:
                messages.error(request, "No active sports teams configured. Please add or activate at least one team first.")
                return redirect(redirect_url)

            num_teams = len(TEAMS)
            allocations = SportsTeamAllocation.objects.filter(academic_year=selected_academic_year)
            assigned_student_ids = set(allocations.values_list('student_id', flat=True))
            has_assigned = bool(assigned_student_ids)

            if action == 'assign_unassigned' or (action == 'auto_assign' and has_assigned):
                unassigned_students = list(get_ug_students().exclude(roll_number__in=assigned_student_ids))
                if not unassigned_students:
                    messages.info(request, f"All eligible UG students are already assigned to sports teams for {selected_academic_year}.")
                    return redirect(redirect_url)

                male_counts = {t: allocations.filter(student__personalinfo__gender='Male', sports_team=t).count() for t in TEAMS}
                female_counts = {t: allocations.filter(student__personalinfo__gender='Female', sports_team=t).count() for t in TEAMS}
                other_counts = {t: allocations.filter(sports_team=t).exclude(student__personalinfo__gender__in=['Male', 'Female']).count() for t in TEAMS}

                male_unassigned = []
                female_unassigned = []
                other_unassigned = []

                for std in unassigned_students:
                    p_info = getattr(std, 'personalinfo', None)
                    gender = p_info.gender if (p_info and p_info.gender) else ''
                    if gender == 'Male':
                        male_unassigned.append(std)
                    elif gender == 'Female':
                        female_unassigned.append(std)
                    else:
                        other_unassigned.append(std)

                male_unassigned.sort(key=lambda s: (s.current_semester or 1, s.roll_number))
                female_unassigned.sort(key=lambda s: (s.current_semester or 1, s.roll_number))
                other_unassigned.sort(key=lambda s: (s.current_semester or 1, s.roll_number))

                total_updated = 0

                for std in male_unassigned:
                    best_team = min(TEAMS, key=lambda t: (male_counts[t], TEAMS.index(t)))
                    SportsTeamAllocation.objects.create(student=std, academic_year=selected_academic_year, sports_team=best_team)
                    male_counts[best_team] += 1
                    total_updated += 1

                for std in female_unassigned:
                    best_team = min(TEAMS, key=lambda t: (female_counts[t], TEAMS.index(t)))
                    SportsTeamAllocation.objects.create(student=std, academic_year=selected_academic_year, sports_team=best_team)
                    female_counts[best_team] += 1
                    total_updated += 1

                for std in other_unassigned:
                    best_team = min(TEAMS, key=lambda t: (other_counts[t], TEAMS.index(t)))
                    SportsTeamAllocation.objects.create(student=std, academic_year=selected_academic_year, sports_team=best_team)
                    other_counts[best_team] += 1
                    total_updated += 1

                messages.success(request, f"Successfully assigned {total_updated} unassigned student(s) across {num_teams} active team(s) for {selected_academic_year}.")
                return redirect(redirect_url)

            else:
                all_students = list(get_ug_students())

                male_by_year = {1: [], 2: [], 3: [], 4: []}
                female_by_year = {1: [], 2: [], 3: [], 4: []}
                other_by_year = {1: [], 2: [], 3: [], 4: []}

                for std in all_students:
                    sem = std.current_semester or 1
                    yr = min(4, max(1, (sem + 1) // 2))
                    p_info = getattr(std, 'personalinfo', None)
                    gender = p_info.gender if (p_info and p_info.gender) else ''

                    if gender == 'Male':
                        male_by_year[yr].append(std)
                    elif gender == 'Female':
                        female_by_year[yr].append(std)
                    else:
                        other_by_year[yr].append(std)

                total_updated = 0

                male_index = random.randint(0, num_teams - 1) if action == 'shuffle' else 0
                for yr in [1, 2, 3, 4]:
                    group = male_by_year[yr]
                    if action == 'shuffle':
                        random.shuffle(group)
                    else:
                        group.sort(key=lambda s: (s.current_semester or 1, s.roll_number))

                    for std in group:
                        SportsTeamAllocation.objects.update_or_create(student=std, academic_year=selected_academic_year, defaults={'sports_team': TEAMS[male_index % num_teams]})
                        male_index += 1
                        total_updated += 1

                female_index = random.randint(0, num_teams - 1) if action == 'shuffle' else 0
                for yr in [1, 2, 3, 4]:
                    group = female_by_year[yr]
                    if action == 'shuffle':
                        random.shuffle(group)
                    else:
                        group.sort(key=lambda s: (s.current_semester or 1, s.roll_number))

                    for std in group:
                        SportsTeamAllocation.objects.update_or_create(student=std, academic_year=selected_academic_year, defaults={'sports_team': TEAMS[female_index % num_teams]})
                        female_index += 1
                        total_updated += 1

                other_index = random.randint(0, num_teams - 1) if action == 'shuffle' else 0
                for yr in [1, 2, 3, 4]:
                    group = other_by_year[yr]
                    if action == 'shuffle':
                        random.shuffle(group)
                    else:
                        group.sort(key=lambda s: (s.current_semester or 1, s.roll_number))

                    for std in group:
                        SportsTeamAllocation.objects.update_or_create(student=std, academic_year=selected_academic_year, defaults={'sports_team': TEAMS[other_index % num_teams]})
                        other_index += 1
                        total_updated += 1

                verb = "shuffled and re-assigned" if action == 'shuffle' else "auto-assigned"
                messages.success(request, f"Successfully {verb} {total_updated} UG students across {num_teams} active sports teams with Boys & Girls gender equality for {selected_academic_year}.")
                return redirect(redirect_url)

        elif action == 'clear_teams':
            SportsTeamAllocation.objects.filter(academic_year=selected_academic_year).delete()
            messages.success(request, f"Cleared all sports team assignments for UG students for {selected_academic_year}.")
            return redirect(redirect_url)

    all_students_all = get_ug_students()
    allocations = SportsTeamAllocation.objects.filter(academic_year=selected_academic_year)
    alloc_dict = {a.student_id: a.sports_team for a in allocations}

    used_codes = set(alloc_dict.values())
    display_teams = [t for t in all_teams if t.is_active or t.code in used_codes]
    display_team_codes = {t.code for t in display_teams}

    def empty_stat(include_gender=False):
        d = {'total': 0, 'year1': 0, 'year2': 0, 'year3': 0, 'year4': 0}
        if include_gender:
            d['boys'] = 0
            d['girls'] = 0
        return d

    boys_stats = {t.code: empty_stat() for t in display_teams}
    boys_stats['Unassigned'] = empty_stat()
    girls_stats = {t.code: empty_stat() for t in display_teams}
    girls_stats['Unassigned'] = empty_stat()
    combined_stats = {t.code: empty_stat(include_gender=True) for t in display_teams}
    combined_stats['Unassigned'] = empty_stat(include_gender=True)

    total_boys_count = 0
    assigned_boys_count = 0
    total_girls_count = 0
    assigned_girls_count = 0

    for s in all_students_all:
        assigned_team = alloc_dict.get(s.pk)
        t_key = assigned_team if assigned_team in display_team_codes else 'Unassigned'
        s.sports_team = t_key if t_key != 'Unassigned' else None

        sem = s.current_semester or 1
        yr = min(4, max(1, (sem + 1) // 2))
        p_info = getattr(s, 'personalinfo', None)
        gender = p_info.gender if (p_info and p_info.gender) else ''
        yr_field = f"year{yr}"

        if gender == 'Male':
            total_boys_count += 1
            if t_key != 'Unassigned':
                assigned_boys_count += 1
            boys_stats[t_key]['total'] += 1
            boys_stats[t_key][yr_field] += 1
            combined_stats[t_key]['boys'] += 1
        elif gender == 'Female':
            total_girls_count += 1
            if t_key != 'Unassigned':
                assigned_girls_count += 1
            girls_stats[t_key]['total'] += 1
            girls_stats[t_key][yr_field] += 1
            combined_stats[t_key]['girls'] += 1

        combined_stats[t_key]['total'] += 1
        combined_stats[t_key][yr_field] += 1

    alloc_counts_by_code = {t.code: combined_stats[t.code]['total'] for t in display_teams}
    teams_for_cards = []
    for t in all_teams:
        style = _team_badge_style(t.color_hex)
        teams_for_cards.append({
            'obj': t,
            'id': t.id,
            'code': t.code,
            'name': t.name,
            'color_hex': t.color_hex,
            'logo_url': t.logo.url if t.logo else '',
            'is_active': t.is_active,
            'student_count': alloc_counts_by_code.get(t.code, 0),
            **style,
        })

    def build_matrix_rows(stats_map, unassigned_label):
        rows = []
        for t in display_teams:
            style = _team_badge_style(t.color_hex)
            rows.append({
                'name': t.name,
                'key': t.code,
                'logo_url': t.logo.url if t.logo else '',
                'color_hex': t.color_hex,
                'is_active': t.is_active,
                **style,
                **stats_map[t.code],
            })
        rows.append({
            'name': unassigned_label,
            'key': 'Unassigned',
            'logo_url': '',
            'color_hex': '#64748b',
            'bg_hex': '#f1f5f9',
            'border_hex': '#cbd5e1',
            'text_hex': '#475569',
            'is_active': True,
            **stats_map['Unassigned'],
        })
        return rows

    boys_matrix_list = build_matrix_rows(boys_stats, 'Unassigned Boys')
    girls_matrix_list = build_matrix_rows(girls_stats, 'Unassigned Girls')
    combined_matrix_list = build_matrix_rows(combined_stats, 'Unassigned Students')

    assigned_count = allocations.filter(student__in=all_students_all).values('student').distinct().count()
    unassigned_count = all_students_all.count() - assigned_count
    team_choices = [(t.code, t.name) for t in active_teams]

    return render(request, 'staff/hod_sports_teams.html', {
        'staff': staff,
        'team_choices': team_choices,
        'all_teams': teams_for_cards,
        'active_teams': active_teams,
        'active_team_names': ", ".join(t.name for t in active_teams) or "None configured",
        'boys_matrix_list': boys_matrix_list,
        'girls_matrix_list': girls_matrix_list,
        'combined_matrix_list': combined_matrix_list,
        'total_students_count': all_students_all.count(),
        'assigned_count': assigned_count,
        'unassigned_count': unassigned_count,
        'total_boys_count': total_boys_count,
        'assigned_boys_count': assigned_boys_count,
        'total_girls_count': total_girls_count,
        'assigned_girls_count': assigned_girls_count,
        'selected_academic_year': selected_academic_year,
        'available_academic_years': ['2024-2025', '2025-2026', '2026-2027'],
    })


def export_sports_teams(request):
    """
    Excel (.xlsx) Export view for Sports Team Rosters with dynamic team names & color coding.
    Filtered strictly for UG current 1st, 2nd, 3rd, and 4th year students (Sem 1-8), excluding PG & PhD.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD'):
        messages.error(request, "Access Denied: Export reserved for HOD / Admin.")
        return redirect('staffs:staff_dashboard')

    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse
    from students.models import Student, SportsTeam, SportsTeamAllocation
    
    selected_academic_year = request.GET.get('academic_year', '2025-2026')
    sel_gender = request.GET.get('gender', '')
    sel_team = request.GET.get('team', '')

    team_map = SportsTeam.get_team_map()

    students_qs = Student.objects.select_related('personalinfo').filter(
        current_semester__gte=1,
        current_semester__lte=8,
        is_password_changed=True
    ).exclude(
        program_level__in=['PG', 'PHD']
    ).filter(
        scholar_profile__isnull=True
    )

    if sel_gender:
        if sel_gender == 'Unspecified':
            students_qs = students_qs.filter(Q(personalinfo__gender__isnull=True) | Q(personalinfo__gender=''))
        else:
            students_qs = students_qs.filter(personalinfo__gender=sel_gender)
            
    allocations = SportsTeamAllocation.objects.filter(academic_year=selected_academic_year)
    assigned_student_ids = set(allocations.values_list('student_id', flat=True))

    if sel_team:
        if sel_team == 'Unassigned':
            students_qs = students_qs.exclude(roll_number__in=assigned_student_ids)
        else:
            team_student_ids = set(allocations.filter(sports_team=sel_team).values_list('student_id', flat=True))
            students_qs = students_qs.filter(roll_number__in=team_student_ids)

    alloc_dict = {a.student_id: a.sports_team for a in allocations}

    students_list = list(students_qs)
    students_list.sort(key=lambda s: (
        (team_map[alloc_dict[s.pk]].display_order if alloc_dict.get(s.pk) in team_map else 9999),
        (alloc_dict.get(s.pk) or 'ZZZZ'),
        (getattr(getattr(s, 'personalinfo', None), 'gender', '') or ''),
        (s.current_semester or 1),
        (s.roll_number or '')
    ))

    wb = openpyxl.Workbook()
    ws = wb.active
    
    sheet_title = "Sports Teams Roster"
    if sel_gender == 'Male':
        sheet_title = "Boys Sports Roster"
    elif sel_gender == 'Female':
        sheet_title = "Girls Sports Roster"
    ws.title = sheet_title

    header_font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
    header_fill = PatternFill(start_color='1E293B', end_color='1E293B', fill_type='solid')

    team_styles = {}
    for code, team_obj in team_map.items():
        st = _team_badge_style(team_obj.color_hex)
        team_styles[code] = {
            'fill': PatternFill(start_color=st['excel_fill'], end_color=st['excel_fill'], fill_type='solid'),
            'font': Font(name='Calibri', size=10, bold=True, color=st['excel_font']),
            'label': team_obj.name,
        }
    team_styles['Unassigned'] = {
        'fill': PatternFill(start_color='F1F5F9', end_color='F1F5F9', fill_type='solid'),
        'font': Font(name='Calibri', size=10, bold=False, color='64748B'),
        'label': 'Unassigned',
    }

    thin_border = Border(
        left=Side(style='thin', color='CBD5E1'),
        right=Side(style='thin', color='CBD5E1'),
        top=Side(style='thin', color='CBD5E1'),
        bottom=Side(style='thin', color='CBD5E1')
    )

    headers = ['Roll Number', 'Register Number', 'Student Name', 'Gender', 'Academic Year', 'Semester', 'Sports Team']
    ws.append(headers)

    for col_num in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_num)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal='center', vertical='center')
        cell.border = thin_border

    for row_idx, s in enumerate(students_list, start=2):
        sem = s.current_semester or 1
        yr = (sem + 1) // 2
        assigned_team = alloc_dict.get(s.pk)
        team_key = assigned_team if assigned_team in team_styles else 'Unassigned'
        style_info = team_styles[team_key]
        p_info = getattr(s, 'personalinfo', None)
        gender_val = p_info.gender if (p_info and p_info.gender) else 'Unspecified'

        ws.append([
            str(s.roll_number or ''),
            str(s.register_number or ''),
            s.student_name,
            gender_val,
            f"Year {yr}",
            f"Sem {sem}",
            style_info['label']
        ])

        for col_idx in range(1, 8):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.border = thin_border
            cell.number_format = '@'

            if col_idx in [4, 5, 6]:
                cell.alignment = Alignment(horizontal='center', vertical='center')
            else:
                cell.alignment = Alignment(horizontal='left', vertical='center')

            cell.fill = style_info['fill']
            if col_idx == 7:
                cell.font = style_info['font']

    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 14)

    filename = "sports_teams_roster"
    if sel_gender == 'Male':
        filename = "boys_sports_teams_roster"
    elif sel_gender == 'Female':
        filename = "girls_sports_teams_roster"
    filename += ".xlsx"

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    wb.save(response)
    return response


def hod_clubs_manage(request):
    """
    HOD Extracurricular Club Management Console.
    Allows HOD to view clubs, create clubs, assign 1 Staff IC and up to 2 Student Coordinators.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    is_hod_or_admin = (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD')

    from students.models import Club, Student, ClubEvent, ClubAttendance, ClubMembership

    clubs = Club.objects.all().prefetch_related('student_coordinators', 'memberships', 'events', 'timetables')
    staff_members = Staff.objects.all().order_by('name')
    all_students = Student.objects.all().order_by('roll_number')

    clubs_data = []
    for c in clubs:
        total_members = c.memberships.count()
        total_events = c.events.count()
        total_attendances = ClubAttendance.objects.filter(event__club=c).count()
        present_attendances = ClubAttendance.objects.filter(event__club=c, is_present=True).count()
        pct = round((present_attendances / total_attendances * 100), 1) if total_attendances > 0 else 0.0

        sc_list = list(c.student_coordinators.all())
        sc1_id = sc_list[0].pk if len(sc_list) > 0 else None
        sc2_id = sc_list[1].pk if len(sc_list) > 1 else None

        timetable = c.timetables.first()

        clubs_data.append({
            'timetable': timetable,
            'club': c,
            'total_members': total_members,
            'total_events': total_events,
            'attendance_pct': pct,
            'coordinators': sc_list,
            'sc1_id': sc1_id,
            'sc2_id': sc2_id,
        })

    return render(request, 'staff/hod_clubs.html', {
        'staff': staff,
        'is_hod_or_admin': is_hod_or_admin,
        'clubs_data': clubs_data,
        'staff_members': staff_members,
        'all_students': all_students,
        'category_choices': Club.CATEGORY_CHOICES,
    })


def hod_club_create(request):
    """
    HOD Action to Create a new Club with 1 Staff IC and 2 Student Coordinators.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    if not (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD'):
        messages.error(request, "Access Denied: Reserved for HOD / Admin.")
        return redirect('staffs:hod_clubs_manage')

    if request.method == 'POST':
        from students.models import Club, Student

        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        category = request.POST.get('category', 'Technical')
        staff_ic_id = request.POST.get('staff_incharge_1') or request.POST.get('staff_incharge')
        staff_ic2_id = request.POST.get('staff_incharge_2')
        sc1_id = request.POST.get('student_coordinator_1')
        sc2_id = request.POST.get('student_coordinator_2')

        if not name:
            messages.error(request, "Club name is required.")
            return redirect('staffs:hod_clubs_manage')

        if Club.objects.filter(name__iexact=name).exists():
            messages.error(request, f"A club named '{name}' already exists.")
            return redirect('staffs:hod_clubs_manage')

        staff_ic = Staff.objects.filter(pk=staff_ic_id).first() if staff_ic_id else None
        staff_ic2 = Staff.objects.filter(pk=staff_ic2_id).first() if staff_ic2_id else None
        club = Club.objects.create(
            name=name,
            description=description,
            category=category,
            staff_incharge=staff_ic,
            staff_incharge_2=staff_ic2
        )

        sc_ids = [s_id for s_id in [sc1_id, sc2_id] if s_id]
        if sc_ids:
            sc_students = Student.objects.filter(pk__in=sc_ids)
            club.student_coordinators.set(sc_students)
            
            # Ensure coordinators are also members
            from students.models import ClubMembership
            for sc_student in sc_students:
                ClubMembership.objects.get_or_create(
                    club=club,
                    student=sc_student,
                    defaults={'academic_year': '2025-2026'}
                )

        messages.success(request, f"Successfully created club '{club.name}' and assigned coordinators.")
        return redirect('staffs:hod_clubs_manage')

    return redirect('staffs:hod_clubs_manage')


def hod_club_edit(request, club_id):
    """
    HOD Action to Edit Club details, Staff ICs (2), and Student Coordinators (2).
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from students.models import Club, Student
    club = get_object_or_404(Club, id=club_id)

    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        category = request.POST.get('category', 'Technical')
        staff_ic_id = request.POST.get('staff_incharge_1') or request.POST.get('staff_incharge')
        staff_ic2_id = request.POST.get('staff_incharge_2')
        sc1_id = request.POST.get('student_coordinator_1')
        sc2_id = request.POST.get('student_coordinator_2')

        if name:
            club.name = name
        club.description = description
        club.category = category
        club.staff_incharge = Staff.objects.filter(pk=staff_ic_id).first() if staff_ic_id else None
        club.staff_incharge_2 = Staff.objects.filter(pk=staff_ic2_id).first() if staff_ic2_id else None
        club.save()

        sc_ids = [s_id for s_id in [sc1_id, sc2_id] if s_id]
        sc_students = Student.objects.filter(pk__in=sc_ids)
        club.student_coordinators.set(sc_students)

        # Ensure coordinators are also members
        from students.models import ClubMembership
        for sc_student in sc_students:
            ClubMembership.objects.get_or_create(
                club=club,
                student=sc_student,
                defaults={'academic_year': '2025-2026'}
            )

        messages.success(request, f"Updated club '{club.name}' configuration successfully.")
        return redirect('staffs:hod_clubs_manage')

    return redirect('staffs:hod_clubs_manage')


def hod_club_delete(request, club_id):
    """
    HOD Action to Delete a Club.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    from students.models import Club
    club = get_object_or_404(Club, id=club_id)

    if request.method == 'POST':
        name = club.name
        club.delete()
        messages.success(request, f"Deleted club '{name}'.")

    return redirect('staffs:hod_clubs_manage')


def staff_club_detail(request, club_id):
    """
    Detailed Club Console for Staff In-Charge and HOD.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    from students.models import Club, ClubMembership, ClubEvent, ClubAttendance, Student
    is_hod_or_admin = (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD')

    club = get_object_or_404(Club, id=club_id)

    memberships = ClubMembership.objects.filter(club=club).select_related('student').order_by('student__current_semester', 'student__roll_number')
    events = ClubEvent.objects.filter(club=club).order_by('-event_date')

    members_stats = []
    total_events_count = events.count()

    for m in memberships:
        s = m.student
        attended_count = ClubAttendance.objects.filter(event__club=club, student=s, is_present=True).count()
        pct = round((attended_count / total_events_count * 100), 1) if total_events_count > 0 else 0.0
        members_stats.append({
            'membership': m,
            'student': s,
            'attended_count': attended_count,
            'total_events_count': total_events_count,
            'pct': pct,
        })

    sc_list = list(club.student_coordinators.all())
    sc1_id = sc_list[0].pk if len(sc_list) > 0 else None
    sc2_id = sc_list[1].pk if len(sc_list) > 1 else None

    return render(request, 'staff/staff_club_detail.html', {
        'staff': staff,
        'club': club,
        'members_stats': members_stats,
        'events': events,
        'coordinators': sc_list,
        'is_hod_or_admin': is_hod_or_admin,
        'staff_members': Staff.objects.all().order_by('name'),
        'all_students': Student.objects.all().order_by('roll_number'),
        'category_choices': Club.CATEGORY_CHOICES,
        'sc1_id': sc1_id,
        'sc2_id': sc2_id,
    })


def mark_notification_read(request, notif_id):
    """Marks a single staff notification as read and redirects to its target URL."""
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    from .models import StaffNotification
    notif = get_object_or_404(StaffNotification, id=notif_id, staff=staff)
    notif.is_read = True
    notif.save()
    target_url = notif.url or '/staffs/'
    return redirect(target_url)


def mark_all_notifications_read(request):
    """Marks all pending notifications for the logged-in staff member as read."""
    if 'staff_id' not in request.session:
        from django.http import JsonResponse
        return JsonResponse({'status': 'unauthorized'}, status=401)
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    from .models import StaffNotification
    StaffNotification.objects.filter(staff=staff, is_read=False).update(is_read=True)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
        from django.http import JsonResponse
        return JsonResponse({'status': 'success'})
    referer = request.META.get('HTTP_REFERER')
    return redirect(referer or 'staffs:staff_dashboard')





def hod_club_timetable(request, club_id):
    """HOD Action to add/update Club Timetable."""
    if "staff_id" not in request.session:
        return redirect("staffs:stafflogin")
    from students.models import Club, ClubTimetable
    club = get_object_or_404(Club, id=club_id)
    if request.method == "POST":
        academic_year = request.POST.get("academic_year", "2025-2026")
        day_of_week = request.POST.get("day_of_week")
        start_time = request.POST.get("start_time")
        end_time = request.POST.get("end_time")
        venue = request.POST.get("venue", "")

        timetable, created = ClubTimetable.objects.get_or_create(
            club=club,
            academic_year=academic_year,
            defaults={
                "day_of_week": day_of_week,
                "start_time": start_time,
                "end_time": end_time,
                "venue": venue
            }
        )
        if not created:
            timetable.day_of_week = day_of_week
            timetable.start_time = start_time
            timetable.end_time = end_time
            timetable.venue = venue
            timetable.save()
            
        messages.success(request, f"Timetable updated for {club.name}.")
    return redirect("staffs:hod_club_master_schedule")


def hod_club_master_schedule(request):
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')
    staff = get_object_or_404(Staff, staff_id=request.session['staff_id'])
    is_hod_or_admin = (staff.is_hod or staff.is_staff_admin or staff.is_admin or staff.role == 'HOD' or request.session.get('active_role') == 'HOD')
    
    from students.models import Club, ClubTimetable

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_or_update':
            timetable_id = request.POST.get('timetable_id')
            club_id = request.POST.get('club_id')
            day_of_week = request.POST.get('day_of_week')
            start_time = request.POST.get('start_time')
            end_time = request.POST.get('end_time')
            venue = request.POST.get('venue', '').strip()
            academic_year = request.POST.get('academic_year', '2025-2026')

            if not club_id or not day_of_week or not start_time or not end_time:
                messages.error(request, "Please fill in all required fields (Club, Day, Start Time, End Time).")
                return redirect('staffs:hod_club_master_schedule')

            club = get_object_or_404(Club, id=club_id)

            if timetable_id:
                timetable = get_object_or_404(ClubTimetable, id=timetable_id)
                timetable.club = club
                timetable.day_of_week = day_of_week
                timetable.start_time = start_time
                timetable.end_time = end_time
                timetable.venue = venue
                timetable.academic_year = academic_year
                timetable.save()
                messages.success(request, f"Timetable schedule updated for {club.name}.")
            else:
                ClubTimetable.objects.create(
                    club=club,
                    day_of_week=day_of_week,
                    start_time=start_time,
                    end_time=end_time,
                    venue=venue,
                    academic_year=academic_year
                )
                messages.success(request, f"New club timetable scheduled for {club.name}.")
            return redirect('staffs:hod_club_master_schedule')

        elif action == 'delete':
            timetable_id = request.POST.get('timetable_id')
            timetable = get_object_or_404(ClubTimetable, id=timetable_id)
            club_name = timetable.club.name
            timetable.delete()
            messages.success(request, f"Timetable schedule for {club_name} removed successfully.")
            return redirect('staffs:hod_club_master_schedule')

    timetables = ClubTimetable.objects.select_related('club').filter(club__is_active=True)
    all_clubs = Club.objects.filter(is_active=True).order_by('name')

    day_list = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
    day_map = {d: {} for d in day_list}

    for tt in timetables:
        d = tt.day_of_week
        if d not in day_map:
            day_map[d] = {}
        slot_key = (tt.start_time, tt.end_time)
        if slot_key not in day_map[d]:
            day_map[d][slot_key] = []
        day_map[d][slot_key].append(tt)

    schedule_days = []
    for d in day_list:
        if day_map[d]:
            sorted_slots = sorted(day_map[d].items(), key=lambda item: item[0][0])
            slots_data = []
            for (st, et), tt_list in sorted_slots:
                slots_data.append({
                    'start_time': st,
                    'end_time': et,
                    'timetables': tt_list
                })
            schedule_days.append({
                'day': d,
                'slots': slots_data
            })

    return render(request, 'staff/hod_club_schedule.html', {
        'staff': staff,
        'is_hod_or_admin': is_hod_or_admin,
        'schedule_days': schedule_days,
        'all_clubs': all_clubs,
    })


def class_attendance_report(request):
    """
    Class Incharge view to inspect entire class attendance across every course,
    supporting both the active semester cohort and archived cohorts from DB.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff_id = request.session['staff_id']
    try:
        staff = Staff.objects.get(staff_id=staff_id)
    except Staff.DoesNotExist:
        return redirect('staffs:stafflogin')

    if not (staff.has_role('Class Incharge') or staff.is_staff_admin or staff.is_hod):
        messages.error(request, "Access restricted to Class Incharges.")
        return redirect('staffs:staff_dashboard')

    target_semester = staff.assigned_semester
    target_batch = staff.assigned_batch
    if (staff.is_hod or staff.is_staff_admin) and request.GET.get('semester', '').isdigit():
        target_semester = int(request.GET.get('semester'))
        target_batch = request.GET.get('batch', 'All')

    if not target_semester:
        messages.error(request, "You are not assigned to a specific semester.")
        return redirect('staffs:staff_dashboard')

    from students.models import Student, StudentAttendance, SemesterAttendanceArchive
    from .models import Subject

    archive_qs_base = SemesterAttendanceArchive.objects.filter(semester=target_semester)
    if target_batch in ['A', 'B']:
        archive_qs_base = archive_qs_base.filter(student_lab_batch=target_batch)
    available_archive_years = list(
        archive_qs_base.values_list('academic_year', flat=True).distinct().order_by('-academic_year')
    )
    selected_archive_ay = request.GET.get('archive_ay', '').strip()

    student_stats = []
    course_columns = []

    if selected_archive_ay:
        arch_rows = archive_qs_base.filter(
            academic_year=selected_archive_ay
        ).select_related('student', 'subject').order_by('student_roll_number', 'subject_code')

        # Build distinct ordered courses across the archived cohort
        seen_codes = {}
        by_student = {}
        for rec in arch_rows:
            if rec.subject_code not in seen_codes:
                seen_codes[rec.subject_code] = {
                    'code': rec.subject_code,
                    'name': rec.subject_name,
                    'subject_type': rec.subject_type,
                }
            roll = rec.student_roll_number
            if roll not in by_student:
                by_student[roll] = {
                    'student': rec.student,
                    'records': {},
                }
            by_student[roll]['records'][rec.subject_code] = rec

        course_columns = sorted(seen_codes.values(), key=lambda c: c['code'])
        for roll in sorted(by_student.keys()):
            entry = by_student[roll]
            overall_total = 0
            overall_present = 0
            course_stats = []
            for col in course_columns:
                rec = entry['records'].get(col['code'])
                if rec:
                    overall_total += rec.total_classes
                    overall_present += rec.attended_count
                    course_stats.append({
                        'subject': col,
                        'total': rec.total_classes,
                        'present': rec.attended_count,
                        'od': rec.od_count,
                        'absent': rec.absent_count,
                        'percentage': round(rec.attendance_percentage, 1),
                    })
                else:
                    course_stats.append({
                        'subject': col,
                        'total': 0,
                        'present': 0,
                        'od': 0,
                        'absent': 0,
                        'percentage': 0,
                    })
            overall_pct = round((overall_present / overall_total * 100), 1) if overall_total > 0 else 0.0
            student_stats.append({
                'student': entry['student'],
                'overall_percentage': overall_pct,
                'overall_present': overall_present,
                'overall_total': overall_total,
                'course_stats': course_stats,
                'is_low': overall_total > 0 and overall_pct < 75,
            })
        subjects = course_columns
    else:
        if target_batch and target_batch != 'All':
            students = Student.objects.filter(current_semester=target_semester, lab_batch=target_batch).order_by('roll_number')
        else:
            students = Student.objects.filter(current_semester=target_semester).order_by('roll_number')

        subjects = Subject.objects.filter(semester=target_semester).order_by('code')
        from .utils import get_calendar_holiday_dates
        cal_holiday_dates = get_calendar_holiday_dates()

        for student in students:
            overall_total = 0
            overall_present = 0
            course_stats = []
            for subject in subjects:
                attendance_entries = StudentAttendance.objects.filter(student=student, subject=subject).exclude(status='Holiday')
                if cal_holiday_dates:
                    attendance_entries = attendance_entries.exclude(date__in=cal_holiday_dates)
                total = attendance_entries.count()
                present_only = attendance_entries.filter(status='Present').count()
                od_count = attendance_entries.filter(status='OD').count()
                present = present_only + od_count
                absent_count = attendance_entries.filter(status='Absent').count()
                overall_total += total
                overall_present += present

                percentage = (present / total * 100) if total > 0 else 0
                course_stats.append({
                    'subject': subject,
                    'total': total,
                    'present': present,
                    'od': od_count,
                    'absent': absent_count,
                    'percentage': round(percentage, 1)
                })

            overall_percentage = (overall_present / overall_total * 100) if overall_total > 0 else 0
            student_stats.append({
                'student': student,
                'overall_percentage': round(overall_percentage, 1),
                'overall_present': overall_present,
                'overall_total': overall_total,
                'course_stats': course_stats,
                'is_low': overall_total > 0 and overall_percentage < 75
            })

    return render(request, 'staff/class_attendance_report.html', {
        'staff': staff,
        'students_stats': student_stats,
        'subjects': subjects,
        'semester': target_semester,
        'batch': target_batch,
        'available_archive_years': available_archive_years,
        'selected_archive_ay': selected_archive_ay,
    })


def historical_attendance(request):
    """
    Historical & Archived Attendance Console (Semester-wise & Paginated for 300+ students):
    - HOD / Admin / Attendance Incharge: browse all semesters -> student matrix / course tables / detailed logs + manual DB save.
    - Class Incharge: view archived cohorts for their assigned class (and optionally courses they taught).
    - Course Staff: view all previously taken courses' historical attendance even after students promoted.
    """
    if 'staff_id' not in request.session:
        return redirect('staffs:stafflogin')

    staff = Staff.objects.filter(staff_id=request.session['staff_id']).first()
    if not staff:
        return redirect('staffs:stafflogin')

    from django.core.paginator import Paginator
    from django.db.models import Q, Sum, Avg, Count, Max
    from students.models import SemesterAttendanceArchive
    from .utils import resolve_academic_year

    is_hod_or_admin = bool(
        staff.is_hod or staff.is_admin or staff.is_staff_admin or staff.has_role('Attendance Incharge')
    )
    is_class_ic = staff.has_role('Class Incharge') and bool(staff.assigned_semester)

    requested_scope = request.GET.get('scope', '').strip()
    if is_hod_or_admin:
        scope = requested_scope if requested_scope in ('all', 'my_courses', 'my_class') else 'all'
    elif is_class_ic:
        scope = requested_scope if requested_scope in ('my_class', 'my_courses') else 'my_class'
    else:
        scope = 'my_courses'

    base_qs = SemesterAttendanceArchive.objects.select_related(
        'student', 'subject', 'course_staff', 'primary_staff', 'archived_by'
    )

    if scope == 'my_courses':
        scoped_qs = base_qs.filter(
            Q(course_staff=staff)
            | Q(primary_staff=staff)
            | Q(subject__staff=staff)
            | Q(subject__staff_batch_b=staff)
            | Q(subject__assistant_staff=staff)
            | Q(subject__assistant_staff_batch_b=staff)
        ).distinct()
    elif scope == 'my_class' and staff.assigned_semester:
        scoped_qs = base_qs.filter(semester=staff.assigned_semester)
        if staff.assigned_batch in ('A', 'B'):
            scoped_qs = scoped_qs.filter(student_lab_batch=staff.assigned_batch)
    elif is_hod_or_admin:
        scoped_qs = base_qs
    else:
        scoped_qs = base_qs.filter(Q(course_staff=staff) | Q(primary_staff=staff))

    available_years = list(
        scoped_qs.values_list('academic_year', flat=True).distinct().order_by('-academic_year')
    )
    available_semesters = list(
        scoped_qs.values_list('semester', flat=True).distinct().order_by('semester')
    )

    selected_ay = request.GET.get('academic_year', '').strip()
    raw_sem = request.GET.get('semester', '').strip()
    selected_course = request.GET.get('subject_code', '').strip()
    selected_batch = request.GET.get('batch', '').strip()
    selected_status = request.GET.get('status', '').strip()
    search_query = request.GET.get('q', '').strip()
    export_csv = request.GET.get('export', '').strip() == 'csv'
    requested_view = request.GET.get('view', '').strip()

    try:
        per_page = int(request.GET.get('per_page', 50))
        if per_page not in (25, 50, 100):
            per_page = 50
    except (TypeError, ValueError):
        per_page = 50

    # Smart semester default: if exactly 1 semester exists and user didn't pick "all", open it directly
    if raw_sem == 'all':
        selected_sem = 'all'
        effective_sem_int = None
    elif raw_sem.isdigit() and 1 <= int(raw_sem) <= 8:
        selected_sem = raw_sem
        effective_sem_int = int(raw_sem)
    elif not raw_sem and len(available_semesters) == 1 and not selected_course and not search_query:
        effective_sem_int = available_semesters[0]
        selected_sem = str(effective_sem_int)
    else:
        selected_sem = ''
        effective_sem_int = None

    # Semester-wise summary strip (respecting Academic Year filter if chosen)
    sem_stats_base = scoped_qs.filter(academic_year=selected_ay) if selected_ay else scoped_qs
    semester_directory = list(
        sem_stats_base.values('semester', 'academic_year').annotate(
            student_count=Count('student_id', distinct=True),
            course_count=Count('subject_code', distinct=True),
            record_count=Count('id'),
            avg_pct=Avg('attendance_percentage'),
            deficit_count=Count('id', filter=Q(total_classes__gt=0, attendance_percentage__lt=75.0)),
            last_saved=Max('archived_at'),
        ).order_by('-academic_year', 'semester')
    )
    semester_tabs = list(
        sem_stats_base.values('semester').annotate(
            student_count=Count('student_id', distinct=True),
            course_count=Count('subject_code', distinct=True),
        ).order_by('semester')
    )

    # Course dropdown options scoped to AY + Semester if selected
    courses_dropdown_qs = sem_stats_base
    if effective_sem_int:
        courses_dropdown_qs = courses_dropdown_qs.filter(semester=effective_sem_int)
    available_courses = list(
        courses_dropdown_qs.values('subject_code', 'subject_name').distinct().order_by('subject_code')
    )

    filtered_qs = scoped_qs
    if selected_ay:
        filtered_qs = filtered_qs.filter(academic_year=selected_ay)
    if effective_sem_int:
        filtered_qs = filtered_qs.filter(semester=effective_sem_int)
    if selected_course:
        filtered_qs = filtered_qs.filter(subject_code=selected_course)
    if selected_batch in ('A', 'B'):
        filtered_qs = filtered_qs.filter(student_lab_batch=selected_batch)
    if search_query:
        filtered_qs = filtered_qs.filter(
            Q(student_roll_number__icontains=search_query)
            | Q(student_name__icontains=search_query)
            | Q(subject_code__icontains=search_query)
            | Q(subject_name__icontains=search_query)
            | Q(course_staff_name__icontains=search_query)
        )

    if export_csv:
        import csv
        from django.http import HttpResponse

        export_qs = filtered_qs
        if selected_status == 'deficit':
            export_qs = export_qs.filter(total_classes__gt=0, attendance_percentage__lt=75.0)
        elif selected_status == 'safe':
            export_qs = export_qs.filter(attendance_percentage__gte=75.0)
        elif selected_status == 'warning':
            export_qs = export_qs.filter(attendance_percentage__gte=60.0, attendance_percentage__lt=75.0)
        elif selected_status == 'critical':
            export_qs = export_qs.filter(total_classes__gt=0, attendance_percentage__lt=60.0)

        fname = f"historical_attendance_sem{effective_sem_int}" if effective_sem_int else "historical_attendance"
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{fname}.csv"'
        writer = csv.writer(response)
        writer.writerow([
            'Academic Year', 'Semester', 'Subject Code', 'Subject Name', 'Course Staff',
            'Roll Number', 'Student Name', 'Batch', 'Present', 'OD', 'Attended',
            'Absent', 'Conducted', 'Percentage', 'Source', 'Archived At'
        ])
        for row in export_qs.order_by('-academic_year', 'semester', 'subject_code', 'student_roll_number'):
            writer.writerow([
                row.academic_year,
                row.semester,
                row.subject_code,
                row.subject_name,
                row.course_staff_name or '-',
                f'="{row.student_roll_number}"',
                row.student_name,
                row.student_lab_batch,
                row.present_count,
                row.od_count,
                row.attended_count,
                row.absent_count,
                row.total_classes,
                f"{row.attendance_percentage}%",
                row.get_archive_source_display(),
                row.archived_at.strftime('%Y-%m-%d %H:%M') if row.archived_at else '',
            ])
        return response

    # Determine active display mode
    # directory: semester-first overview when multiple semesters exist & no specific filter chosen
    # matrix: 1 row per student with all course columns (ideal for 300+ students in a semester)
    # courses: clean course-wise summary table
    # records: paginated per-student-per-course log table
    if requested_view in ('directory', 'matrix', 'courses', 'records'):
        view_mode = requested_view
    elif selected_course:
        view_mode = 'records'
    elif effective_sem_int and scope in ('all', 'my_class'):
        view_mode = 'matrix'
    elif scope == 'my_courses':
        view_mode = 'courses'
    elif search_query:
        view_mode = 'records'
    elif len(semester_directory) > 1 and not effective_sem_int:
        view_mode = 'directory'
    else:
        view_mode = 'courses'

    # Fall back gracefully if matrix is requested without a specific semester
    if view_mode == 'matrix' and not effective_sem_int:
        view_mode = 'directory' if semester_directory else 'records'

    course_summaries = list(
        filtered_qs.values(
            'academic_year', 'semester', 'subject_code', 'subject_name', 'subject_type', 'course_staff_name'
        ).annotate(
            student_count=Count('student_id', distinct=True),
            avg_pct=Avg('attendance_percentage'),
            safe_count=Count('id', filter=Q(attendance_percentage__gte=75.0)),
            deficit_count=Count('id', filter=Q(total_classes__gt=0, attendance_percentage__lt=75.0)),
        ).order_by('-academic_year', 'semester', 'subject_code')
    )

    matrix_courses = []
    matrix_page_obj = None
    matrix_rows = []
    records_page_obj = None

    if view_mode == 'matrix' and effective_sem_int:
        matrix_courses = list(
            filtered_qs.values('subject_code', 'subject_name').distinct().order_by('subject_code')
        )
        # Group by student in SQL, then paginate distinct students cleanly (50/page for 300+ students)
        student_agg_qs = filtered_qs.values(
            'student_id', 'student_roll_number', 'student_name', 'student_lab_batch'
        ).annotate(
            sum_att=Sum('attended_count'),
            sum_tot=Sum('total_classes'),
        ).order_by('student_roll_number')

        student_list = []
        for s_row in student_agg_qs:
            att = s_row['sum_att'] or 0
            tot = s_row['sum_tot'] or 0
            ov_pct = round((att / tot) * 100, 1) if tot > 0 else 0.0
            if selected_status == 'deficit' and not (tot > 0 and ov_pct < 75.0):
                continue
            if selected_status == 'safe' and not (ov_pct >= 75.0):
                continue
            if selected_status == 'warning' and not (60.0 <= ov_pct < 75.0):
                continue
            if selected_status == 'critical' and not (tot > 0 and ov_pct < 60.0):
                continue
            s_row['overall_pct'] = ov_pct
            s_row['overall_attended'] = att
            s_row['overall_total'] = tot
            s_row['is_low'] = tot > 0 and ov_pct < 75.0
            student_list.append(s_row)

        paginator = Paginator(student_list, per_page)
        matrix_page_obj = paginator.get_page(request.GET.get('page', 1))
        page_student_ids = [item['student_id'] for item in matrix_page_obj.object_list]

        page_cells = {}
        if page_student_ids:
            for rec in filtered_qs.filter(student_id__in=page_student_ids).order_by('-archived_at'):
                cell_key = (rec.student_id, rec.subject_code)
                if cell_key not in page_cells:
                    page_cells[cell_key] = rec

        for s_row in matrix_page_obj.object_list:
            cells = []
            for mc in matrix_courses:
                rec = page_cells.get((s_row['student_id'], mc['subject_code']))
                if rec:
                    cells.append({
                        'exists': True,
                        'subject_code': mc['subject_code'],
                        'percentage': round(rec.attendance_percentage, 1),
                        'attended': rec.attended_count,
                        'total': rec.total_classes,
                        'od': rec.od_count,
                        'is_low': rec.total_classes > 0 and rec.attendance_percentage < 75.0,
                    })
                else:
                    cells.append({'exists': False, 'subject_code': mc['subject_code']})
            matrix_rows.append({
                'roll_number': s_row['student_roll_number'],
                'name': s_row['student_name'],
                'batch': s_row['student_lab_batch'],
                'overall_pct': s_row['overall_pct'],
                'overall_attended': s_row['overall_attended'],
                'overall_total': s_row['overall_total'],
                'is_low': s_row['is_low'],
                'cells': cells,
            })

    if view_mode == 'records':
        rec_qs = filtered_qs
        if selected_status == 'deficit':
            rec_qs = rec_qs.filter(total_classes__gt=0, attendance_percentage__lt=75.0)
        elif selected_status == 'safe':
            rec_qs = rec_qs.filter(attendance_percentage__gte=75.0)
        elif selected_status == 'warning':
            rec_qs = rec_qs.filter(attendance_percentage__gte=60.0, attendance_percentage__lt=75.0)
        elif selected_status == 'critical':
            rec_qs = rec_qs.filter(total_classes__gt=0, attendance_percentage__lt=60.0)

        rec_paginator = Paginator(
            rec_qs.order_by('student_roll_number', 'subject_code', '-academic_year'),
            per_page,
        )
        records_page_obj = rec_paginator.get_page(request.GET.get('page', 1))

    summary_stats = filtered_qs.aggregate(
        total_records=Count('id'),
        avg_percentage=Avg('attendance_percentage'),
        distinct_students=Count('student_id', distinct=True),
        distinct_courses=Count('subject_code', distinct=True),
        deficit_records=Count('id', filter=Q(total_classes__gt=0, attendance_percentage__lt=75.0)),
    )

    # Query string helper without 'page' or 'view' for crisp tab/pagination URLs
    qd = request.GET.copy()
    qd.pop('page', None)
    base_qs_no_page = qd.urlencode()
    qd_no_view = qd.copy()
    qd_no_view.pop('view', None)
    base_qs_no_view = qd_no_view.urlencode()

    return render(request, 'staff/historical_attendance.html', {
        'staff': staff,
        'scope': scope,
        'view_mode': view_mode,
        'is_hod_or_admin': is_hod_or_admin,
        'is_class_ic': is_class_ic,
        'semester_tabs': semester_tabs,
        'semester_directory': semester_directory,
        'course_summaries': course_summaries,
        'matrix_courses': matrix_courses,
        'matrix_rows': matrix_rows,
        'matrix_page_obj': matrix_page_obj,
        'records_page_obj': records_page_obj,
        'records': records_page_obj.object_list if records_page_obj else [],
        'summary_stats': summary_stats,
        'available_years': available_years,
        'available_semesters': available_semesters,
        'available_courses': available_courses,
        'selected_ay': selected_ay,
        'selected_sem': selected_sem,
        'effective_sem_int': effective_sem_int,
        'selected_course': selected_course,
        'selected_batch': selected_batch,
        'selected_status': selected_status,
        'search_query': search_query,
        'per_page': per_page,
        'base_qs_no_page': base_qs_no_page,
        'base_qs_no_view': base_qs_no_view,
        'default_academic_year': resolve_academic_year(),
        'semester_range': range(1, 9),
    })
