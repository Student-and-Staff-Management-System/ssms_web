"""
Helper functions for generating R2 upload paths.
Organizes files into per-student and per-staff folders.
"""
import os
from datetime import datetime


# ==========================================
# STUDENT FILE UPLOAD PATHS
# ==========================================

def student_photo_path(instance, filename):
    """Upload path for student profile photos."""
    ext = filename.split('.')[-1]
    return f'students/{instance.student.roll_number}/profile_photo.{ext}'


def student_certificate_path(instance, filename, cert_type):
    """Generic path for student certificates."""
    ext = filename.split('.')[-1]
    return f'students/{instance.student.roll_number}/{cert_type}.{ext}'


def community_certificate_path(instance, filename):
    return student_certificate_path(instance, filename, 'community_certificate')


def income_certificate_path(instance, filename):
    return student_certificate_path(instance, filename, 'income_certificate')


def first_graduate_certificate_path(instance, filename):
    return student_certificate_path(instance, filename, 'first_graduate_certificate')


def aadhaar_card_path(instance, filename):
    return student_certificate_path(instance, filename, 'aadhaar_card')


def sslc_marksheet_path(instance, filename):
    return student_certificate_path(instance, filename, 'sslc_marksheet')


def hsc_marksheet_path(instance, filename):
    return student_certificate_path(instance, filename, 'hsc_marksheet')


def bank_passbook_path(instance, filename):
    return student_certificate_path(instance, filename, 'bank_passbook')


def driving_license_path(instance, filename):
    return student_certificate_path(instance, filename, 'driving_license')


def student_id_card_path(instance, filename):
    return student_certificate_path(instance, filename, 'student_id_card')


def ug_marksheet_path(instance, filename):
    return student_certificate_path(instance, filename, 'ug_marksheet')


def pg_marksheet_path(instance, filename):
    return student_certificate_path(instance, filename, 'pg_marksheet')


def tuition_fee_challan_path(instance, filename):
    return student_certificate_path(instance, filename, 'tuition_fee_challan')


def hostel_fee_challan_path(instance, filename):
    return student_certificate_path(instance, filename, 'hostel_fee_challan')


def student_leave_document_path(instance, filename):
    """Upload path for student leave documents."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d')
    leave_type = instance.leave_type.lower().replace(' ', '_')
    return f'students/{instance.student.roll_number}/leave_{leave_type}_{date_str}.{ext}'


def result_screenshot_path(instance, filename):
    """Upload path for result screenshots."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d')
    subject_code = instance.subject.code.replace(' ', '_')
    return f'students/{instance.student.roll_number}/result_{subject_code}_{date_str}.{ext}'


def student_remark_evidence_path(instance, filename):
    """Upload path for student remark evidence documents."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'students/{instance.student.roll_number}/remarks/evidence_{date_str}.{ext}'


def student_remark_apology_path(instance, filename):
    """Upload path for student apology letters."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'students/{instance.student.roll_number}/remarks/apology_{date_str}.{ext}'


def news_documents_path(instance, filename):
    """Upload path for news/announcement documents."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d')
    # Sanitize filename
    safe_filename = filename.replace(' ', '_')
    return f'news/documents/{date_str}_{safe_filename}'


# ==========================================
# STAFF FILE UPLOAD PATHS
# ==========================================

def staff_photo_path(instance, filename):
    """Upload path for staff profile photos."""
    ext = filename.split('.')[-1]
    return f'staff/{instance.staff_id}/profile_photo.{ext}'


def staff_award_document_path(instance, filename):
    """Upload path for staff award/honour documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title[:30].replace(' ', '_').lower() if instance.title else 'award'
    year = instance.year or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/award_{title_slug}_{year}.{ext}'


def staff_seminar_document_path(instance, filename):
    """Upload path for staff seminar/workshop documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title[:30].replace(' ', '_').lower() if instance.title else 'seminar'
    year = instance.year or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/seminar_{title_slug}_{year}.{ext}'


def staff_student_guided_document_path(instance, filename):
    """Upload path for staff student guidance documents."""
    ext = filename.split('.')[-1]
    name_slug = instance.student_name[:20].replace(' ', '_').lower()
    degree = instance.degree_type.lower()
    return f'staff/{instance.staff.staff_id}/student_guided_{name_slug}_{degree}.{ext}'


def staff_student_guided_thesis_path(instance, filename):
    """Upload path for manually guided student thesis."""
    ext = filename.split('.')[-1]
    name_slug = instance.student_name[:20].replace(' ', '_').lower()
    degree = instance.degree_type.lower()
    return f'staff/{instance.staff.staff_id}/student_guided_thesis_{name_slug}_{degree}.{ext}'


def staff_student_guided_papers_path(instance, filename):
    """Upload path for manually guided student papers."""
    ext = filename.split('.')[-1]
    name_slug = instance.student_name[:20].replace(' ', '_').lower()
    degree = instance.degree_type.lower()
    return f'staff/{instance.staff.staff_id}/student_guided_papers_{name_slug}_{degree}.{ext}'



def staff_leave_document_path(instance, filename):
    """Upload path for staff leave documents."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d')
    leave_type = instance.leave_type.lower().replace(' ', '_')
    return f'staff/{instance.staff.staff_id}/leave_{leave_type}_{date_str}.{ext}'

def staff_research_project_path(instance, filename):
    """Upload path for staff research project documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title[:20].replace(' ', '_').lower() if instance.title else 'project'
    return f'staff/{instance.staff.staff_id}/research_project_{title_slug}.{ext}'


def staff_conference_document_path(instance, filename):
    """Upload path for staff conference documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title_of_paper[:30].replace(' ', '_').lower() if instance.title_of_paper else 'conference'
    year = instance.year_of_publication or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/conference_{title_slug}_{year}.{ext}'


def staff_journal_document_path(instance, filename):
    """Upload path for staff journal documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title_of_paper[:30].replace(' ', '_').lower() if instance.title_of_paper else 'journal'
    year = instance.published_year or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/journal_{title_slug}_{year}.{ext}'


def staff_book_document_path(instance, filename):
    """Upload path for staff book documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title_of_book[:30].replace(' ', '_').lower() if instance.title_of_book else 'book'
    year = instance.year_of_publication or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/book_{title_slug}_{year}.{ext}'


def staff_patent_document_path(instance, filename):
    """Upload path for staff patent certificate/documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title[:30].replace(' ', '_').lower() if instance.title else 'patent'
    year = instance.application_year or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if not staff_id:
        staff_id = 'unknown'
        
    return f'staff/{staff_id}/patent_{title_slug}_{year}.{ext}'


def staff_qualification_document_path(instance, filename):
    """Upload path for staff qualification certificates."""
    ext = filename.split('.')[-1]
    degree_slug = instance.degree[:20].replace(' ', '_').lower()
    year = instance.year_completed or 'undated'
    return f'staff/{instance.staff.staff_id}/qualification_{degree_slug}_{year}.{ext}'


def staff_designation_document_path(instance, filename):
    """Upload path for staff designation order images."""
    ext = filename.split('.')[-1]
    designation_slug = instance.designation[:30].replace(' ', '_').lower()
    return f'staff/{instance.staff.staff_id}/designation_{designation_slug}.{ext}'


# ==========================================
# SCHOLAR FILE UPLOAD PATHS
# ==========================================

def scholar_admission_doc_path(instance, filename):
    """Upload path for PhD Scholar Admission Order Document."""
    ext = filename.split('.')[-1]
    return f'students/{instance.student.roll_number}/scholar/admission_doc.{ext}'

def scholar_zeroth_review_exam1_path(instance, filename):
    """Upload path for Exam 1 Marksheet."""
    ext = filename.split('.')[-1]
    return f'students/{instance.scholar.roll_number}/scholar/zeroth_review_exam1.{ext}'

def scholar_zeroth_review_exam2_path(instance, filename):
    """Upload path for Exam 2 Marksheet."""
    ext = filename.split('.')[-1]
    return f'students/{instance.scholar.roll_number}/scholar/zeroth_review_exam2.{ext}'

def scholar_rcw_document_path(instance, filename):
    """Upload path for RCW Review Document."""
    ext = filename.split('.')[-1]
    date_str = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'students/{instance.scholar.roll_number}/scholar/rcw_review_{date_str}.{ext}'


def staff_seminar_order_path(instance, filename):
    """Upload path for staff seminar deputation order documents."""
    ext = filename.split('.')[-1]
    title_slug = instance.title[:30].replace(' ', '_').lower() if instance.title else 'seminar'
    year = instance.year or 'undated'
    
    staff_id = getattr(instance, '_temp_staff_id', None)
    if not staff_id:
        try:
            first_staff = instance.staff.first()
            if first_staff:
                staff_id = first_staff.staff_id
        except Exception:
            pass
            
    if staff_id:
        return f'staff/{staff_id}/seminar_order_{title_slug}_{year}.{ext}'
        
    if instance.student:
        return f'students/{instance.student.roll_number}/seminar_order_{title_slug}_{year}.{ext}'
        
    return f'staff/unknown/seminar_order_{title_slug}_{year}.{ext}'


def staff_document_path(instance, filename, doc_type):
    """Generic path for staff onboarding/registration documents."""
    ext = filename.split('.')[-1]
    return f'staff/{instance.staff_id}/{doc_type}.{ext}'


def staff_joining_order_path(instance, filename):
    return staff_document_path(instance, filename, 'joining_order')


def staff_appointment_order_path(instance, filename):
    return staff_document_path(instance, filename, 'appointment_order')


def staff_board_order_path(instance, filename):
    return staff_document_path(instance, filename, 'board_order')


def staff_joining_letter_path(instance, filename):
    return staff_document_path(instance, filename, 'joining_letter')


def staff_sslc_marksheet_path(instance, filename):
    return staff_document_path(instance, filename, 'sslc_marksheet')


def staff_hsc_marksheet_path(instance, filename):
    return staff_document_path(instance, filename, 'hsc_marksheet')


def sports_team_logo_path(instance, filename):
    """Upload path for dynamic sports team logos."""
    import re
    ext = os.path.splitext(filename)[1].lower() or '.png'
    slug = re.sub(r'[^a-z0-9_]+', '_', (instance.code or 'team').lower()).strip('_')
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'sports_teams/{slug}_logo_{ts}{ext}'


def staff_nptel_certificate_path(instance, filename):
    """Upload path for staff NPTEL certificates."""
    import re
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    slug = re.sub(r'[^a-z0-9_]+', '_', (instance.course_name or 'nptel').lower()).strip('_')[:30]
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'staff/{instance.staff.staff_id}/nptel_{slug}_{ts}{ext}'


def student_nptel_certificate_path(instance, filename):
    """Upload path for student NPTEL certificates."""
    import re
    ext = os.path.splitext(filename)[1].lower() or '.pdf'
    slug = re.sub(r'[^a-z0-9_]+', '_', (instance.course_name or 'nptel').lower()).strip('_')[:30]
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    return f'students/{instance.student.roll_number}/nptel_{slug}_{ts}{ext}'



