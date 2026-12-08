from django.urls import path, reverse_lazy
from django.contrib.auth import views as auth_views
from . import views, scholars_views


urlpatterns = [
    # Force reload
    path('', views.prevhome, name='homepage'),
    path('login/', views.stdlogin, name='student_login'),
    #path('stafflogin/', views.stdlogin, name='staff_login'),
    path('register/', views.stdregister, name='student_register'),
    path('api/register/', views.register_student, name='api_register_student'),
    path('success/', views.registration_success, name='registration_success'),
    path('dashboard/', views.student_dashboard, name='student_dashboard'),
    path('profile/', views.student_profile, name='student_profile'),
    path('logout/', views.student_logout, name='student_logout'),

    # 1. Request password reset
    path('password_reset/', auth_views.PasswordResetView.as_view(
        template_name='password_reset_form.html',
        email_template_name='students/password_reset_email.html',
        subject_template_name='students/password_reset_subject.txt',
        success_url=reverse_lazy('students:password_reset_done')
    ), name='password_reset'),

    # 2. Email sent page
    path('password_reset/done/', auth_views.PasswordResetDoneView.as_view(
        template_name='password_reset_done.html'
    ), name='password_reset_done'),

    # 3. Reset link in email
    path('reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
        template_name='password_reset_confirm.html',
        success_url=reverse_lazy('students:password_reset_complete')
    ), name='password_reset_confirm'),

    # 4. Reset complete
    path('reset/done/', auth_views.PasswordResetCompleteView.as_view(
        template_name='password_reset_complete.html'
    ), name='password_reset_complete'),

    # Other views
    path('support/', views.help_and_support, name='help_and_support'),
    path('exam-timetable/', views.exam_timetable, name='exam_timetable'),
    path('class-timetable/', views.class_timetable, name='class_timetable'),
    path('edit_profile/', views.student_editprofile, name='student_editprofile'),
    path('upload-fee-challan/', views.upload_fee_challan, name='upload_fee_challan'),
    #path('api/get-castes/', views.get_castes, name='get_castes'),
    path('api/get-castes/', views.get_caste_data_api, name='api_get_castes'),
   # path('reset-password-request/', views.password_reset_request, name='password_reset_request'),
    #path('reset-password/<uuid:token>/', views.password_reset_confirmm, name='password_reset_confirm'),
    #path('reset-password/', views.password_reset_security, name='password_reset_security'),
    path('password-reset/identify/', views.password_reset_identify, name='password_reset_identify'),
    path('password-reset/verify/', views.password_reset_verify, name='password_reset_verify'),
    path('password-reset/verify-otp/', views.password_reset_otp_verify, name='password_reset_otp_verify'),
    path('password-reset/confirm/', views.password_reset_confirm, name='password_reset_confirm'),
    path('service-unavailable/', views.service_unavailable, name='service_unavailable'),
    
    # Student attendance and marks
    path('attendance/', views.student_attendance, name='student_attendance'),
    path('student/marks/', views.student_marks, name='student_marks'),
    path('academic/history/', views.cgpa_history, name='cgpa_history'),
    
    # Resume Builder
    path('resume-builder/', views.resume_builder, name='resume_builder'),
    path('generate-resume-pdf/', views.generate_resume_pdf, name='generate_resume_pdf'),
    path('ai-generate/', views.ai_generate_resume, name='ai_generate_resume'),
    path('ai-clear/', views.clear_ai_resume, name='clear_ai_resume'),
    path('ai-status/', views.get_ai_resume_status, name='ai_resume_status'),

    # Leave Requests
    path('leave/apply/', views.apply_leave, name='apply_leave'),
    path('leave/history/', views.leave_history, name='leave_history'),
    path('student/export/marks/', views.export_student_marks_csv, name='export_marks_csv'),
    path('student/export/attendance/', views.export_student_attendance_csv, name='export_attendance_csv'),

    # GPA Calculator
    path('gpa/calculator/', views.gpa_calculator, name='gpa_calculator'),
    path('api/extract-grades/', views.extract_grades_api, name='extract_grades_api'),
    path('api/save-gpa/', views.save_gpa_api, name='save_gpa_api'),
    path('api/save-gpa/', views.save_gpa_api, name='save_gpa_api'),
    path('api/get-gpa-data/', views.get_gpa_data, name='get_gpa_data'),
    
    # Skills & Projects
    path('api/skill/add/', views.add_skill_api, name='add_skill_api'),
    path('api/skill/delete/', views.delete_skill_api, name='delete_skill_api'),
    path('api/project/add/', views.add_project_api, name='add_project_api'),
    path('api/project/delete/', views.delete_project_api, name='delete_project_api'),
    path('api/nptel/add/', views.add_nptel_api, name='add_nptel_api'),
    path('api/nptel/delete/', views.delete_nptel_api, name='delete_nptel_api'),
    path('api/test-notification/', views.send_test_notification, name='send_test_notification'),
    path('request/bonafide/', views.request_bonafide, name='request_bonafide'),
    path('bonafide/history/', views.bonafide_list, name='bonafide_list'),
    path('bonafide/download/<int:request_id>/', views.download_bonafide, name='download_bonafide'),
    path('document-request/apply/', views.apply_document_request, name='apply_document_request'),
    path('scholarships/apply/', views.apply_scholarship, name='apply_scholarship'),
    
    # Club Activities (Student & Coordinator)
    path('clubs/', views.student_clubs_view, name='student_clubs_view'),
    path('clubs/enroll/', views.student_club_enrollment, name='student_club_enrollment'),
    path('clubs/<int:club_id>/join-request/', views.student_request_club_join, name='student_request_club_join'),
    path('clubs/<int:club_id>/coordinator/', views.coordinator_club_console, name='coordinator_club_console'),
    path('clubs/<int:club_id>/requests/<int:request_id>/approve/', views.coordinator_approve_request, name='coordinator_approve_request'),
    path('clubs/<int:club_id>/requests/<int:request_id>/reject/', views.coordinator_reject_request, name='coordinator_reject_request'),
    path('clubs/<int:club_id>/remove-member/<str:student_id>/', views.coordinator_remove_member, name='coordinator_remove_member'),
    path('clubs/<int:club_id>/log-attendance/', views.coordinator_log_attendance, name='coordinator_log_attendance'),
    
    # Scholar URLs
    path('scholar/login/', scholars_views.scholar_login, name='scholar_login'),
    path('scholar/register/step1/', scholars_views.scholar_register_step1, name='scholar_register_step1'),
    path('scholar/register/step2/', scholars_views.scholar_register_step2, name='scholar_register_step2'),
    path('scholar/dashboard/', scholars_views.scholar_dashboard, name='scholar_dashboard'),
    path('scholar/phd-tracker/', scholars_views.scholar_phd_tracker, name='scholar_phd_tracker'),
    path('scholar/profile/', scholars_views.scholar_profile, name='scholar_profile'),
    path('scholar/profile/edit/', scholars_views.scholar_edit_profile, name='scholar_edit_profile'),
    path('scholar/rac/add/', scholars_views.scholar_add_rac, name='scholar_add_rac'),
    path('scholar/zeroth/update/', scholars_views.scholar_update_zeroth, name='scholar_update_zeroth'),
    path('scholar/rcw/add/', scholars_views.scholar_add_rcw, name='scholar_add_rcw'),
    path('scholar/phd/upload-docs/', scholars_views.scholar_upload_stage_docs, name='scholar_upload_stage_docs'),
    path('scholar/attendance/submit/', scholars_views.scholar_attendance_submit, name='scholar_attendance_submit'),
    path('scholar/leave/apply/', scholars_views.scholar_apply_leave, name='scholar_apply_leave'),
    path('scholar/leave/history/', scholars_views.scholar_leave_history, name='scholar_leave_history'),
    path('scholar/portfolio/', scholars_views.scholar_portfolio, name='scholar_portfolio'),
    path('scholar/portfolio/add/<str:form_type>/', scholars_views.scholar_portfolio_add, name='scholar_portfolio_add'),
    path('scholar/portfolio/edit/<str:form_type>/<int:pk>/', scholars_views.scholar_portfolio_edit, name='scholar_portfolio_edit'),
    path('scholar/portfolio/delete/<str:form_type>/<int:pk>/', scholars_views.scholar_portfolio_delete, name='scholar_portfolio_delete'),
]
