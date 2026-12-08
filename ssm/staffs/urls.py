from django.urls import path, include
from . import views
from . import bonafide_views  # New separate module
# from students.views import prevhome  # importing student view


# Set the namespace for this app
# Set the namespace for this app
app_name = 'staffs'
# Force reload

urlpatterns = [
    # The URL will be /staff/login/
    path('login/', views.stafflogin, name='stafflogin'),
    
    # The URL will be /staff/dashboard/
    path('dashboard/', views.staff_dashboard, name='staff_dashboard'),
    path('profile/', views.staff_profile, name='staff_profile'), # User profile
    path('profile/edit/', views.staff_edit_profile, name='staff_edit_profile'),
    path('profile/portfolio/', views.staff_portfolio, name='staff_portfolio'),
    path('profile/generate-pdf/', views.generate_biodata_pdf, name='generate_biodata_pdf'),
    path('profile/portfolio/publication/add/', views.portfolio_add_publication, name='portfolio_add_publication'),
    path('profile/portfolio/publication/<int:pk>/edit/', views.portfolio_edit_publication, name='portfolio_edit_publication'),
    path('profile/portfolio/publication/<int:pk>/delete/', views.portfolio_delete_publication, name='portfolio_delete_publication'),
    path('profile/portfolio/award/add/', views.portfolio_add_award, name='portfolio_add_award'),
    path('profile/portfolio/award/<int:pk>/edit/', views.portfolio_edit_award, name='portfolio_edit_award'),
    path('profile/portfolio/award/<int:pk>/delete/', views.portfolio_delete_award, name='portfolio_delete_award'),
    path('profile/portfolio/seminar/add/', views.portfolio_add_seminar, name='portfolio_add_seminar'),
    path('profile/portfolio/seminar/<int:pk>/edit/', views.portfolio_edit_seminar, name='portfolio_edit_seminar'),
    path('profile/portfolio/seminar/<int:pk>/delete/', views.portfolio_delete_seminar, name='portfolio_delete_seminar'),
    path('profile/portfolio/student/add/', views.portfolio_add_student, name='portfolio_add_student'),
    path('profile/portfolio/student/<int:pk>/edit/', views.portfolio_edit_student, name='portfolio_edit_student'),
    path('profile/portfolio/student/add/', views.portfolio_add_student, name='portfolio_add_student'),
    path('profile/portfolio/student/<int:pk>/edit/', views.portfolio_edit_student, name='portfolio_edit_student'),
    path('profile/portfolio/student/<int:pk>/delete/', views.portfolio_delete_student, name='portfolio_delete_student'),

    # New Portfolio Sections
    path('profile/portfolio/conference/add/', views.portfolio_add_conference, name='portfolio_add_conference'),
    path('profile/portfolio/conference/<int:pk>/edit/', views.portfolio_edit_conference, name='portfolio_edit_conference'),
    path('profile/portfolio/journal/add/', views.portfolio_add_journal, name='portfolio_add_journal'),
    path('profile/portfolio/journal/<int:pk>/edit/', views.portfolio_edit_journal, name='portfolio_edit_journal'),
    path('profile/portfolio/book/add/', views.portfolio_add_book, name='portfolio_add_book'),
    path('profile/portfolio/book/<int:pk>/edit/', views.portfolio_edit_book, name='portfolio_edit_book'),
    path('profile/portfolio/patent/add/', views.portfolio_add_patent, name='portfolio_add_patent'),
    path('profile/portfolio/patent/<int:pk>/edit/', views.portfolio_edit_patent, name='portfolio_edit_patent'),
    
    path('profile/portfolio/qualification/add/', views.portfolio_add_qualification, name='portfolio_add_qualification'),
    path('profile/portfolio/qualification/<int:pk>/edit/', views.portfolio_edit_qualification, name='portfolio_edit_qualification'),
    path('profile/portfolio/designation/add/', views.portfolio_add_designation, name='portfolio_add_designation'),
    path('profile/portfolio/designation/<int:pk>/edit/', views.portfolio_edit_designation, name='portfolio_edit_designation'),
    path('profile/portfolio/membership/add/', views.portfolio_add_membership, name='portfolio_add_membership'),
    path('profile/portfolio/membership/<int:pk>/edit/', views.portfolio_edit_membership, name='portfolio_edit_membership'),
    
    path('profile/portfolio/research_project/add/', views.portfolio_add_research_project, name='portfolio_add_research_project'),
    path('profile/portfolio/research_project/<int:pk>/edit/', views.portfolio_edit_research_project, name='portfolio_edit_research_project'),
    path('profile/portfolio/nptel/add/', views.portfolio_add_nptel, name='portfolio_add_nptel'),
    path('profile/portfolio/nptel/<int:pk>/edit/', views.portfolio_edit_nptel, name='portfolio_edit_nptel'),
    
    path('profile/portfolio/delete/<str:model_name>/<int:pk>/', views.portfolio_delete_entry, name='portfolio_delete_entry'),

    # The URL will be /staff/logout/
    path('logout/', views.staff_logout, name='staff_logout'),
    path('register/', views.staff_register, name='staff_register'),
    path('students/', views.student_list, name='student_list'),
    path('students/<str:roll_number>/', views.student_detail, name='student_detail'),
    path('semesters/', views.manage_semesters, name='manage_semesters'),
    path('subjects/', views.manage_subjects, name='manage_subjects'),
    path('subjects/<int:subject_id>/marks/', views.manage_marks, name='manage_marks'),
    path('subjects/<int:subject_id>/marks/export/', views.export_marks_csv, name='export_marks_csv'),
    path('subjects/<int:subject_id>/attendance/', views.manage_attendance, name='manage_attendance'),
    path('subjects/<int:subject_id>/attendance/calendar/', views.attendance_calendar, name='attendance_calendar'),
    path('attendance/overall-calendar/', views.overall_attendance_calendar, name='overall_attendance_calendar'),
    path('subjects/<int:subject_id>/attendance/report/', views.attendance_report, name='attendance_report'),
    path('staff/list/', views.staff_list, name='staff_list'),
    path('staff/<str:staff_id>/profile/', views.view_faculty_profile, name='view_faculty_profile'),
    
    # Class Substitutions & Hour Swapping
    path('substitutions/manage/', views.manage_substitutions, name='manage_substitutions'),
    path('substitutions/incoming/', views.incoming_substitutions, name='incoming_substitutions'),
    path('substitutions/assigned/', views.assigned_substitutions, name='assigned_substitutions'),
    path('hour-swap/manage/', views.manage_hour_swaps, name='manage_hour_swaps'),
    path('hour-swap/incoming/', views.incoming_hour_swaps, name='incoming_hour_swaps'),
    # Staff Notifications Panel
    path('notifications/read/<int:notif_id>/', views.mark_notification_read, name='mark_notification_read'),
    path('notifications/read-all/', views.mark_all_notifications_read, name='mark_all_notifications_read'),
    
    # Passed Out Students
    path('assign-batches/', views.assign_lab_batches, name='assign_lab_batches'),
    path('passed-out/', views.passed_out_batches, name='passed_out_batches'),
    path('passed-out/<int:year>/', views.batch_students, name='batch_students'),
    path('exam-schedule/', views.exam_schedule, name='exam_schedule'),
    path('timetable/', views.timetable, name='timetable'),
    path('timetable/edit/<int:semester>/', views.edit_timetable, name='edit_timetable'),
    path('timetable/publish/<int:semester>/', views.toggle_publish_timetable, name='toggle_publish_timetable'),
    path('hod/published-timetables/', views.hod_published_timetables, name='hod_published_timetables'),
    path('my-timetable/', views.my_timetable, name='my_timetable'),

    # Leave Management (Student -> Staff)
    path('leave/requests/', views.view_leave_requests, name='view_leave_requests'),
    path('leave/update/<int:request_id>/', views.update_leave_status, name='update_leave_status'),

    # Staff Leave System (Staff -> HOD)
    path('my-leave/apply/', views.staff_apply_leave, name='staff_apply_leave'),
    path('my-leave/check-coverage/', views.check_leave_coverage, name='check_leave_coverage'),
    path('my-leave/history/', views.staff_leave_history, name='staff_leave_history'),
    path('hod/leave-requests/', views.hod_leave_dashboard, name='hod_leave_dashboard'),
    path('hod/leave-update/<int:request_id>/', views.hod_update_leave_status, name='hod_update_leave_status'),
    
    # Staff Portfolio Approvals (HOD)
    path('hod/portfolio-approvals/', views.hod_portfolio_approvals, name='hod_portfolio_approvals'),
    path('hod/portfolio-approvals/qualification/<int:pk>/approve/', views.approve_qualification, name='approve_qualification'),
    path('hod/portfolio-approvals/qualification/<int:pk>/reject/', views.reject_qualification, name='reject_qualification'),
    path('hod/portfolio-approvals/designation/<int:pk>/approve/', views.approve_designation, name='approve_designation'),
    path('hod/portfolio-approvals/designation/<int:pk>/reject/', views.reject_designation, name='reject_designation'),
    path('hod/assign-post/<str:staff_id>/', views.hod_assign_post, name='hod_assign_post'),
    path('staff/update-roles/<str:staff_id>/', views.update_staff_roles, name='update_staff_roles'),
    path('hod/manage-labs/', views.hod_manage_labs, name='hod_manage_labs'),
    path('hod/manage-labs/delete/<int:lab_id>/', views.hod_delete_lab, name='hod_delete_lab'),
    path('academic-calendar/', views.academic_calendar_console, name='academic_calendar_console'),
    path('hod/manage-class-mapping/delete/<int:class_id>/', views.hod_delete_class_mapping, name='hod_delete_class_mapping'),
    path('hod/live-class-visualisation/', views.hod_live_class_visualisation, name='hod_live_class_visualisation'),
    
    # NEW BONAFIDE SYSTEM (Replaces old views)
    path('hod/bonafide-fix/', bonafide_views.hod_bonafide_list, name='hod_manage_bonafide'),
    path('hod/bonafide/print/<int:request_id>/', bonafide_views.generate_bonafide_request_pdf, name='generate_bonafide_request_pdf'),
    path('office/bonafide-requests/', bonafide_views.office_bonafide_list, name='office_manage_bonafide'),
    path('office/document-requests/', views.office_manage_document_requests, name='office_manage_document_requests'),
    path('admin-portal/', views.admin_portal_dashboard, name='admin_portal_login'),
    path('admin-portal/dashboard/', views.admin_portal_dashboard, name='admin_portal_dashboard'),
    path('risk-students/', views.risk_students, name='risk_students'),
    path('risk-students/export/<int:subject_id>/', views.export_risk_list, name='export_risk_list'),
    path('generate-student/', views.generate_student, name='generate_student'),
    path('generate-staff/', views.generate_staff, name='generate_staff'),

    # Superuser & Admin Tools
    path('restricted/create-superuser/', views.create_superuser, name='create_superuser'),
    path('scholarship-manager/', views.scholarship_manager, name='scholarship_manager'),
    
    # Scholar Attendance
    path('scholar-attendance/', views.manage_scholar_attendance, name='manage_scholar_attendance'),
    path('scholar-attendance/update/<int:attendance_id>/', views.update_scholar_attendance, name='update_scholar_attendance'),

    # Scholar Leave (Guide Approval)
    path('scholar-leave/', views.manage_scholar_leave, name='manage_scholar_leave'),
    path('scholar-leave/update/<int:leave_id>/', views.update_scholar_leave_status, name='update_scholar_leave_status'),
    
    path('scholar-profile/<str:roll_number>/', views.staff_view_scholar_profile, name='staff_view_scholar_profile'),
    path('phd-completion-manager/', views.manage_phd_stages, name='manage_phd_stages'),
    path('phd-completion-manager/assign-guide/', views.assign_phd_guide, name='assign_phd_guide'),
    path('rs-directory/', views.rs_directory, name='rs_directory'),
    
    # Password Reset
    path('password-reset/', views.staff_password_reset_identify, name='password_reset_identify'),
    path('password-reset/verify/', views.staff_password_reset_verify, name='password_reset_verify'),
    path('password-reset/verify-otp/', views.staff_password_reset_otp_verify, name='password_reset_otp_verify'),
    path('password-reset/confirm/', views.staff_password_reset_confirm, name='password_reset_confirm'),
    
    # Student Remarks
    # Student Remarks
    path('remarks/', views.remark_student_list, name='remark_student_list'),
    path('remarks/<str:roll_number>/', views.remark_history, name='remark_history'),

    # Attendance Deficit & Reports
    path('attendance-deficit/', views.attendance_deficit_list, name='attendance_deficit_list'),
    path('attendance-deficit/send/', views.send_deficit_email, name='send_deficit_email'),
    path('class-attendance-report/', views.class_attendance_report, name='class_attendance_report'),
    path('historical-attendance/', views.historical_attendance, name='historical_attendance'),
    path('historical-attendance/save/', views.hod_save_attendance_records, name='hod_save_attendance_records'),
    
    # Department Tasks & Roles Management
    path('department-tasks/', views.manage_department_tasks, name='manage_department_tasks'),
    path('department-tasks/create/', views.add_department_task, name='add_department_task'),
    path('department-tasks/<int:task_id>/edit/', views.edit_department_task, name='edit_department_task'),
    path('department-tasks/<int:task_id>/delete/', views.delete_department_task, name='delete_department_task'),
    path('department-tasks/export-staff/', views.export_staff_tasks_csv, name='export_staff_tasks_csv'),
    path('department-tasks/export-matrix/', views.export_task_matrix_csv, name='export_task_matrix_csv'),

    # Extracurricular Activities - Sports Team Assignment & Clubs
    path('extracurricular/sports-teams/', views.hod_sports_teams, name='hod_sports_teams'),
    path('extracurricular/sports-teams/export/', views.export_sports_teams, name='export_sports_teams'),
    path('extracurricular/clubs/', views.hod_clubs_manage, name='hod_clubs_manage'),
    path('extracurricular/clubs/schedule/', views.hod_club_master_schedule, name='hod_club_master_schedule'),
    path('extracurricular/clubs/create/', views.hod_club_create, name='hod_club_create'),
    path('extracurricular/clubs/<int:club_id>/edit/', views.hod_club_edit, name='hod_club_edit'),
    path('extracurricular/clubs/<int:club_id>/delete/', views.hod_club_delete, name='hod_club_delete'),
    path('extracurricular/clubs/<int:club_id>/timetable/', views.hod_club_timetable, name='hod_club_timetable'),
    path('extracurricular/clubs/<int:club_id>/detail/', views.staff_club_detail, name='staff_club_detail'),

    # Web Push
    path('webpush/', include('webpush.urls')),
    path('send-notification/', views.send_custom_notification, name='send_custom_notification'),
]
