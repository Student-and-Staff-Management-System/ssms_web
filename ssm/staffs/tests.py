from django.test import TestCase
from django.core.exceptions import ValidationError
from django.urls import reverse
from staffs.models import Staff, AdminSettings, Lab, ClassMapping, Subject, PublishedTimetableVersion, Timetable

class AdminSettingsTestCase(TestCase):
    def setUp(self):
        AdminSettings.objects.all().delete()
        Staff.objects.all().delete()

    def test_singleton_admin_settings(self):
        settings1 = AdminSettings.objects.create(max_additional_admins=3)
        self.assertEqual(AdminSettings.objects.count(), 1)

        # Attempt to create another one should fail clean validation
        settings2 = AdminSettings(max_additional_admins=5)
        with self.assertRaises(ValidationError):
            settings2.clean()

    def test_staff_admin_limit(self):
        AdminSettings.objects.create(max_additional_admins=2)

        staff1 = Staff.objects.create(
            staff_id="TEST01",
            name="Admin One",
            email="admin1@example.com",
            is_admin=True,
            is_active=True
        )
        staff1.clean()

        staff2 = Staff.objects.create(
            staff_id="TEST02",
            name="Admin Two",
            email="admin2@example.com",
            is_admin=True,
            is_active=True
        )
        staff2.clean()

        staff3 = Staff(
            staff_id="TEST03",
            name="Admin Three",
            email="admin3@example.com",
            is_admin=True,
            is_active=True
        )
        with self.assertRaises(ValidationError):
            staff3.clean()

        staff3.is_admin = False
        staff3.save()
        staff3.clean()

    def test_change_limit_validation(self):
        settings = AdminSettings.objects.create(max_additional_admins=2)

        Staff.objects.create(staff_id="TEST01", name="A1", email="a1@example.com", is_admin=True)
        Staff.objects.create(staff_id="TEST02", name="A2", email="a2@example.com", is_admin=True)

        settings.max_additional_admins = 1
        with self.assertRaises(ValidationError):
            settings.clean()

        settings.max_additional_admins = 3
        settings.clean()


class LabManagementTestCase(TestCase):
    def setUp(self):
        Lab.objects.all().delete()
        Staff.objects.all().delete()
        
        # Create HOD
        self.hod = Staff.objects.create(
            staff_id="HOD01",
            name="HOD User",
            email="hod@example.com",
            role="HOD",
            is_active=True
        )
        self.hod.set_password("password123")
        self.hod.save()

        # Create Class Incharge
        self.staff_member = Staff.objects.create(
            staff_id="STAFF01",
            name="Staff User",
            email="staff@example.com",
            role="Class Incharge",
            is_active=True
        )
        self.staff_member.set_password("password123")
        self.staff_member.save()

    def test_lab_creation_and_assignment(self):
        lab = Lab.objects.create(
            name="Web Tech Lab",
            short_name="IT-LAB-05",
            staff=self.staff_member,
            assistant_staff=self.hod
        )
        self.assertEqual(lab.name, "Web Tech Lab")
        self.assertEqual(lab.short_name, "IT-LAB-05")
        self.assertEqual(lab.staff, self.staff_member)
        self.assertEqual(lab.assistant_staff, self.hod)
        self.assertIn(lab, self.staff_member.assigned_labs.all())
        self.assertIn(lab, self.hod.assigned_assistant_labs.all())

    def test_hod_manage_labs_view_access(self):
        # Non-logged in users should redirect to login
        response = self.client.get(reverse('staffs:hod_manage_labs'))
        self.assertRedirects(response, reverse('staffs:stafflogin'))

        # Class Incharge should be blocked and redirected with error
        session = self.client.session
        session['staff_id'] = self.staff_member.staff_id
        session.save()
        
        response = self.client.get(reverse('staffs:hod_manage_labs'))
        self.assertRedirects(response, reverse('staffs:staff_dashboard'))

        # HOD should be able to access
        session['staff_id'] = self.hod.staff_id
        session.save()
        response = self.client.get(reverse('staffs:hod_manage_labs'))
        self.assertEqual(response.status_code, 200)

    def test_hod_create_edit_delete_lab(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # 1. Create Lab via POST with IC and Assistant
        post_data = {
            'action': 'create',
            'name': 'New OS Lab',
            'short_name': 'OS-LAB-10',
            'staff_id': self.hod.staff_id,
            'assistant_staff_id': self.staff_member.staff_id
        }
        response = self.client.post(reverse('staffs:hod_manage_labs'), post_data)
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        self.assertTrue(Lab.objects.filter(short_name='OS-LAB-10').exists())
        lab = Lab.objects.get(short_name='OS-LAB-10')
        self.assertEqual(lab.name, 'New OS Lab')
        self.assertEqual(lab.staff, self.hod)
        self.assertEqual(lab.assistant_staff, self.staff_member)

        # 2. Edit Lab via POST (Unassign Assistant)
        edit_data = {
            'action': 'edit',
            'lab_id': lab.id,
            'name': 'Updated OS Lab',
            'short_name': 'OS-LAB-11',
            'staff_id': self.hod.staff_id,
            'assistant_staff_id': '' # Unassign
        }
        response = self.client.post(reverse('staffs:hod_manage_labs'), edit_data)
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        lab.refresh_from_db()
        self.assertEqual(lab.name, 'Updated OS Lab')
        self.assertEqual(lab.short_name, 'OS-LAB-11')
        self.assertIsNone(lab.assistant_staff)

        # 3. Delete Lab via GET delete route
        response = self.client.get(reverse('staffs:hod_delete_lab', args=[lab.id]))
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        self.assertFalse(Lab.objects.filter(id=lab.id).exists())

    def test_lab_assistant_timetable_and_attendance_restriction(self):
        lab = Lab.objects.create(
            name="Data Science Lab",
            short_name="DS-LAB-01",
            staff=self.hod,
            assistant_staff=self.staff_member
        )
        subject = Subject.objects.create(
            name="Data Structures Lab",
            code="CS501L",
            semester=5,
            subject_type="Lab",
            staff=self.hod,
            lab=lab
        )
        Timetable.objects.create(
            academic_year="2026-2027",
            semester=5,
            day="Monday",
            period=1,
            subject=subject,
            staff=self.hod
        )

        # Log in as Assistant Staff
        session = self.client.session
        session['staff_id'] = self.staff_member.staff_id
        session.save()

        # Check My Timetable includes the lab where user is Assistant
        response = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(response.status_code, 200)
        self.assertIn("CS501L", response.content.decode())
        self.assertIn("Lab Assistant", response.content.decode())

        # Check manage_attendance access is BLOCKED for Lab Assistant
        att_response = self.client.get(reverse('staffs:manage_attendance', args=[subject.id]))
        self.assertRedirects(att_response, reverse('staffs:staff_dashboard'))

    def test_subject_level_assistant_staff_assignment(self):
        subject = Subject.objects.create(
            name="3-Hour Advanced Lab",
            code="IT505L",
            semester=5,
            subject_type="Lab",
            staff=self.hod,
            assistant_staff=self.staff_member
        )
        Timetable.objects.create(
            academic_year="2026-2027",
            semester=5,
            day="Tuesday",
            period=1,
            subject=subject,
            staff=self.hod
        )

        session = self.client.session
        session['staff_id'] = self.staff_member.staff_id
        session.save()

        # Check Assistant timetable displays subject
        response = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(response.status_code, 200)
        self.assertIn("IT505L", response.content.decode())
        self.assertIn("Lab Assistant", response.content.decode())

        # Check attendance marking blocked for Assistant staff
        att_response = self.client.get(reverse('staffs:manage_attendance', args=[subject.id]))
        self.assertRedirects(att_response, reverse('staffs:staff_dashboard'))

    def test_dual_assistant_staff_assignment(self):
        # Create a second assistant staff
        asst_b = Staff.objects.create(
            staff_id="ASST02",
            name="Assistant Two",
            email="asst2@example.com",
            role="Technical Officer",
            is_active=True
        )
        subject = Subject.objects.create(
            name="Network Security Lab",
            code="CS508L",
            semester=5,
            subject_type="Lab",
            staff=self.hod,
            staff_batch_b=self.hod,
            assistant_staff=self.staff_member,
            assistant_staff_batch_b=asst_b
        )
        self.assertEqual(subject.assistant_staff, self.staff_member)
        self.assertEqual(subject.assistant_staff_batch_b, asst_b)

        # Log in as Assistant B
        session = self.client.session
        session['staff_id'] = asst_b.staff_id
        session.save()

        # Attendance check blocked for Assistant B as well
        att_response = self.client.get(reverse('staffs:manage_attendance', args=[subject.id]))
        self.assertRedirects(att_response, reverse('staffs:staff_dashboard'))

    def test_multi_period_lab_uniform_color_slot(self):
        subject = Subject.objects.create(
            name="3-Hour Web Tech Lab",
            code="6IT10",
            semester=6,
            subject_type="Lab",
            staff=self.hod,
            assistant_staff=self.staff_member
        )
        # Create 3 period slots for this Lab on Tuesday (Periods 5, 6, 7)
        for p in [5, 6, 7]:
            Timetable.objects.create(
                academic_year="2026-2027",
                semester=6,
                day="Tuesday",
                period=p,
                subject=subject,
                staff=self.hod
            )

        session = self.client.session
        session['staff_id'] = self.staff_member.staff_id
        session.save()

        response = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        # Verify that period-slot-5 is used for all 3 lab periods and period-slot-6/7 are not assigned to table cells
        self.assertEqual(html.count("my-period period-slot-5"), 3)
        self.assertNotIn("my-period period-slot-6", html)
        self.assertNotIn("my-period period-slot-7", html)

    def test_hod_create_edit_delete_class_mapping(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # 1. Create Class Mapping via POST
        post_data = {
            'action': 'create_class',
            'class_name': 'III Year IT - Sem 5',
            'room_name': 'LH-201',
            'semester': '5'
        }
        response = self.client.post(reverse('staffs:hod_manage_labs'), post_data)
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        self.assertTrue(ClassMapping.objects.filter(room_name='LH-201').exists())
        cm = ClassMapping.objects.get(room_name='LH-201')
        self.assertEqual(cm.class_name, 'III Year IT - Sem 5')
        self.assertEqual(cm.semester, 5)

        # 2. Edit Class Mapping via POST
        edit_data = {
            'action': 'edit_class',
            'class_id': cm.id,
            'class_name': 'Updated III Year IT',
            'room_name': 'LH-202',
            'semester': '6'
        }
        response = self.client.post(reverse('staffs:hod_manage_labs'), edit_data)
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        cm.refresh_from_db()
        self.assertEqual(cm.class_name, 'Updated III Year IT')
        self.assertEqual(cm.room_name, 'LH-202')

        # 3. Delete Class Mapping via GET delete route
        response = self.client.get(reverse('staffs:hod_delete_class_mapping', args=[cm.id]))
        self.assertRedirects(response, reverse('staffs:hod_manage_labs'))
        self.assertFalse(ClassMapping.objects.filter(id=cm.id).exists())

    def test_academic_calendar_override_working_saturday(self):
        from staffs.models import AcademicCalendarOverride
        from staffs.utils import get_effective_day_order
        import datetime

        sat_date = datetime.date(2026, 9, 12)  # A Saturday
        override = AcademicCalendarOverride.objects.create(
            date=sat_date,
            day_type='WorkingDay',
            day_order='Monday',
            title='Working Saturday (Monday Order)'
        )

        day_name, is_hol, is_sat, ov = get_effective_day_order(sat_date)
        self.assertEqual(day_name, 'Monday')
        self.assertFalse(is_hol)
        self.assertTrue(is_sat)
        self.assertEqual(ov, override)

    def test_mark_as_holiday_in_attendance(self):
        from students.models import Student, StudentAttendance
        from staffs.models import Subject, Timetable
        import datetime

        student = Student.objects.create(
            roll_number="2026TEST01",
            student_name="Test Student",
            student_email="teststudent@example.com",
            current_semester=5
        )
        subject = Subject.objects.create(
            name="Cloud Computing",
            code="CS509",
            semester=5,
            subject_type="Theory",
            staff=self.hod
        )
        Timetable.objects.create(
            academic_year="2026-2027",
            semester=5,
            day="Monday",
            period=1,
            subject=subject,
            staff=self.hod
        )

        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        test_date = datetime.date(2026, 9, 7)  # Monday
        post_data = {
            'attendance_date': test_date.strftime('%Y-%m-%d'),
            'mark_as_holiday': 'true'
        }
        response = self.client.post(reverse('staffs:manage_attendance', args=[subject.id]), post_data)
        self.assertEqual(response.status_code, 302)

        att = StudentAttendance.objects.filter(student=student, subject=subject, date=test_date).first()
        self.assertIsNotNone(att)
        self.assertEqual(att.status, 'Holiday')

    def test_attendance_calculation_excludes_holidays(self):
        from students.models import Student, StudentAttendance
        from staffs.models import Subject
        import datetime

        student = Student.objects.create(
            roll_number="2026TEST02",
            student_name="Test Student Two",
            student_email="teststudent2@example.com",
            current_semester=5
        )
        subject = Subject.objects.create(
            name="Data Science",
            code="CS510",
            semester=5,
            subject_type="Theory",
            staff=self.hod
        )

        # Create 1 Present attendance record and 1 Holiday attendance record
        StudentAttendance.objects.create(
            student=student,
            subject=subject,
            date=datetime.date(2026, 9, 1),
            status='Present'
        )
        StudentAttendance.objects.create(
            student=student,
            subject=subject,
            date=datetime.date(2026, 9, 2),
            status='Holiday'
        )

        attendances = StudentAttendance.objects.filter(student=student, subject=subject)
        total_conducted = attendances.exclude(status='Holiday').count()
        presents = attendances.filter(status__in=['Present', 'OD']).count()
        percentage = round((presents / total_conducted) * 100, 2)

        self.assertEqual(total_conducted, 1)
        self.assertEqual(presents, 1)
        self.assertEqual(percentage, 100.0)

    def test_overall_attendance_calendar_grouped_periods(self):
        from students.models import Student, StudentAttendance
        from staffs.models import Subject, Timetable
        import datetime

        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        subject = Subject.objects.create(
            name="Block Subject",
            code="BS101",
            semester=1,
            subject_type="Theory",
            staff=self.hod
        )
        student = Student.objects.create(
            roll_number="2026BLOCK01",
            student_name="Block Student",
            student_email="blockstudent@example.com",
            current_semester=1
        )

        # Create timetable entries for Tuesday: Period 2, 3, 4
        Timetable.objects.create(subject=subject, day="Tuesday", period=2, semester=1)
        Timetable.objects.create(subject=subject, day="Tuesday", period=3, semester=1)
        Timetable.objects.create(subject=subject, day="Tuesday", period=4, semester=1)

        test_date = datetime.date(2026, 9, 1)  # A Tuesday in Sept 2026
        # Simulate marking block attendance starting at 09:30 ending at 12:40
        StudentAttendance.objects.create(
            student=student,
            subject=subject,
            date=test_date,
            time=datetime.time(9, 30),
            end_time=datetime.time(12, 40),
            status='Present'
        )

        response = self.client.get(reverse('staffs:overall_attendance_calendar') + f"?date={test_date.strftime('%Y-%m-%d')}&subject_id={subject.id}")
        self.assertEqual(response.status_code, 200)

        calendar_rows = response.context['calendar_rows']
        # Find test_date in calendar_rows
        found_day = None
        for week in calendar_rows:
            for day in week:
                if day['date'] == test_date:
                    found_day = day
                    break

        self.assertIsNotNone(found_day)
        self.assertEqual(len(found_day['classes']), 1)
        self.assertEqual(found_day['classes'][0]['period_display'], 'P2–P4')
        self.assertEqual(found_day['classes'][0]['status_class'], 'marked')

    def test_subject_location_assignment_and_live_visualisation(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # 1. Create Subject with location_name via POST
        post_data = {
            'action': 'add_subject',
            'code': 'CS301',
            'name': 'Operating Systems',
            'semester': '5',
            'type': 'Theory',
            'location_name': 'LH-201'
        }
        response = self.client.post(reverse('staffs:manage_subjects'), post_data)
        self.assertRedirects(response, reverse('staffs:manage_subjects'))
        self.assertTrue(Subject.objects.filter(code='CS301').exists())
        subject = Subject.objects.get(code='CS301')
        self.assertEqual(subject.location_name, 'LH-201')
        self.assertEqual(subject.get_location_display(), 'LH-201')

        # 2. Test Live Class Visualisation View Access for HOD
        response = self.client.get(reverse('staffs:hod_live_class_visualisation'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('room_cards', response.context)

    def test_3hr_lab_merging_and_propagation(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # Create a Lab subject
        lab_subj = Subject.objects.create(
            code='CS302L',
            name='OS Laboratory',
            semester=5,
            subject_type='Lab',
            staff=self.hod
        )

        # Submit POST with Lab subject selected ONLY in Period 1
        post_data = {
            'academic_year': '2026-2027',
            'current_batch': 'All',
            'subject_Monday_1': str(lab_subj.id),
        }
        response = self.client.post(reverse('staffs:edit_timetable', args=[5]), post_data)
        self.assertRedirects(response, '/staffs/hod/published-timetables/?semester=5&academic_year=2026-2027&tab=edit')

        # Verify backend auto-propagated the 3-hour lab across Period 1, 2, and 3
        from staffs.models import Timetable
        p1_entry = Timetable.objects.filter(semester=5, day='Monday', period=1).first()
        p2_entry = Timetable.objects.filter(semester=5, day='Monday', period=2).first()
        p3_entry = Timetable.objects.filter(semester=5, day='Monday', period=3).first()

        self.assertIsNotNone(p1_entry)
        self.assertIsNotNone(p2_entry)
        self.assertIsNotNone(p3_entry)
        self.assertEqual(p1_entry.subject, lab_subj)
        self.assertEqual(p2_entry.subject, lab_subj)
        self.assertEqual(p3_entry.subject, lab_subj)

    def test_published_timetable_versioning_and_effect_dates(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # 1. Create a Timetable entry
        subj = Subject.objects.create(code='CS601', name='Algorithms', semester=6, subject_type='Theory')
        Timetable.objects.create(
            academic_year='2026-2027',
            semester=6,
            day='Monday',
            period=1,
            batch='All',
            subject=subj,
            staff=self.staff_member,
            is_published=True
        )

        # 2. Save Effect Dates via POST to hod_published_timetables
        post_data = {
            'action': 'set_effect_dates',
            'from_date': '2026-08-01',
            'to_date': '2026-12-31'
        }
        url = reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=6'
        response = self.client.post(url, post_data)
        self.assertRedirects(response, url + '&tab=master')

        # Verify PublishedTimetableVersion created
        self.assertTrue(PublishedTimetableVersion.objects.filter(semester=6, academic_year='2026-2027').exists())
        ver = PublishedTimetableVersion.objects.get(semester=6, academic_year='2026-2027')
        self.assertEqual(str(ver.from_date), '2026-08-01')
        self.assertEqual(str(ver.to_date), '2026-12-31')
        self.assertTrue(ver.is_active)

        # 3. GET request: verify context contains previous_timetable_versions
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn('previous_timetable_versions', response.context)
        self.assertEqual(len(response.context['previous_timetable_versions']), 1)


    def test_dashboard_context_reflection(self):
        # Assign a lab to staff
        Lab.objects.create(name="Networks Lab", short_name="NW-LAB", staff=self.staff_member)

        # Log in as Class Incharge and hit dashboard
        session = self.client.session
        session['staff_id'] = self.staff_member.staff_id
        session.save()

        response = self.client.get(reverse('staffs:staff_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('assigned_labs', response.context)
        self.assertEqual(response.context['assigned_labs'].count(), 1)
        self.assertEqual(response.context['assigned_labs'].first().short_name, "NW-LAB")


class BatchAndRepresentativeTestCase(TestCase):
    def setUp(self):
        from students.models import Student
        from staffs.models import Staff, Subject, Timetable
        Student.objects.all().delete()
        Staff.objects.all().delete()
        Subject.objects.all().delete()
        Timetable.objects.all().delete()

        # Create HOD
        self.hod = Staff.objects.create(
            staff_id="HOD01",
            name="HOD User",
            email="hod@example.com",
            role="HOD",
            is_active=True
        )
        self.hod.set_password("password123")
        self.hod.save()

        # Create Students in Semester 5
        self.student1 = Student.objects.create(
            roll_number="STUD01",
            student_name="Student One",
            student_email="stud1@example.com",
            current_semester=5,
            is_profile_complete=True
        )
        self.student2 = Student.objects.create(
            roll_number="STUD02",
            student_name="Student Two",
            student_email="stud2@example.com",
            current_semester=5,
            is_profile_complete=True
        )
        self.student3 = Student.objects.create(
            roll_number="STUD03",
            student_name="Student Three",
            student_email="stud3@example.com",
            current_semester=5,
            is_profile_complete=True
        )
        self.phd_student = Student.objects.create(
            roll_number="PHDSTUD01",
            student_name="PhD Student",
            student_email="phd@example.com",
            current_semester=5,
            program_level="PHD",
            is_profile_complete=True
        )

        # Create Subject for Semester 5
        self.subject = Subject.objects.create(
            code="CS8501",
            name="Theory of Computation",
            semester=5,
            credits=4,
            subject_type="Theory",
            staff=self.hod
        )

    def test_assign_batches_and_representatives(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # Test GET request context list segregation
        get_response = self.client.get(reverse('staffs:assign_lab_batches') + '?semester=5')
        self.assertIn('batch_a_students', get_response.context)
        self.assertIn('batch_b_students', get_response.context)
        self.assertIn('unassigned_students', get_response.context)
        self.assertNotIn(self.phd_student, get_response.context['batch_a_students'])
        self.assertNotIn(self.phd_student, get_response.context['batch_b_students'])
        self.assertNotIn(self.phd_student, get_response.context['unassigned_students'])
        self.assertNotIn(self.phd_student, get_response.context['students'])

        # 1. Assign to Batch A & B, make stud1 and stud2 reps
        post_data = {
            'semester': '5',
            f'batch_{self.student1.roll_number}': 'A',
            f'rep_{self.student1.roll_number}': 'true',
            f'batch_{self.student2.roll_number}': 'A',
            f'rep_{self.student2.roll_number}': 'true',
            f'batch_{self.student3.roll_number}': 'B',
        }
        response = self.client.post(reverse('staffs:assign_lab_batches'), post_data)
        self.assertRedirects(response, '/staffs/assign-batches/?semester=5')

        self.student1.refresh_from_db()
        self.student2.refresh_from_db()
        self.student3.refresh_from_db()

        self.assertEqual(self.student1.lab_batch, 'A')
        self.assertTrue(self.student1.is_class_representative)
        self.assertEqual(self.student2.lab_batch, 'A')
        self.assertTrue(self.student2.is_class_representative)
        self.assertEqual(self.student3.lab_batch, 'B')
        self.assertFalse(self.student3.is_class_representative)

    def test_assign_representatives_validation_over_limit(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # Try to assign 3 reps to Batch A
        post_data = {
            'semester': '5',
            f'batch_{self.student1.roll_number}': 'A',
            f'rep_{self.student1.roll_number}': 'true',
            f'batch_{self.student2.roll_number}': 'A',
            f'rep_{self.student2.roll_number}': 'true',
            f'batch_{self.student3.roll_number}': 'A',
            f'rep_{self.student3.roll_number}': 'true',
        }
        response = self.client.post(reverse('staffs:assign_lab_batches'), post_data)
        self.assertRedirects(response, '/staffs/assign-batches/?semester=5')
        
        # Verify changes were NOT applied
        self.student1.refresh_from_db()
        self.assertFalse(self.student1.is_class_representative)

    def test_assign_representatives_validation_no_batch(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # Try to make student a representative without a batch
        post_data = {
            'semester': '5',
            f'batch_{self.student1.roll_number}': '',
            f'rep_{self.student1.roll_number}': 'true',
        }
        response = self.client.post(reverse('staffs:assign_lab_batches'), post_data)
        self.assertRedirects(response, '/staffs/assign-batches/?semester=5')
        
        self.student1.refresh_from_db()
        self.assertFalse(self.student1.is_class_representative)

    def test_timetable_batch_filtering_and_saving(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # 1. Edit Timetable in Combined Mode
        post_data = {
            'current_batch': 'All',
            f'subject_Monday_1': str(self.subject.id),
        }
        response = self.client.post(reverse('staffs:edit_timetable', args=[5]), post_data)
        self.assertRedirects(response, '/staffs/hod/published-timetables/?semester=5&academic_year=2026-2027&tab=edit')

        from staffs.models import Timetable
        self.assertTrue(Timetable.objects.filter(semester=5, day='Monday', period=1, batch='All').exists())

        # 2. Edit Timetable in Batch A mode to override Monday Period 1
        # Create a new subject for the override
        from staffs.models import Subject
        override_subject = Subject.objects.create(
            code="CS8502",
            name="Microprocessors",
            semester=5,
            credits=3,
            subject_type="Theory",
            staff=self.hod
        )
        post_override = {
            'current_batch': 'A',
            f'subject_Monday_1': str(override_subject.id),
        }
        response = self.client.post(reverse('staffs:edit_timetable', args=[5]), post_override)
        self.assertRedirects(response, '/staffs/hod/published-timetables/?semester=5&academic_year=2026-2027&tab=edit')

        # 'All' entry should be split/deleted, Batch A should have CS8502, Batch B should have original CS8501
        self.assertFalse(Timetable.objects.filter(semester=5, day='Monday', period=1, batch='All').exists())
        self.assertTrue(Timetable.objects.filter(semester=5, day='Monday', period=1, batch='A', subject=override_subject).exists())
        self.assertTrue(Timetable.objects.filter(semester=5, day='Monday', period=1, batch='B', subject=self.subject).exists())

    def test_lab_session_batch_specific_assignment(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        from staffs.models import Subject, Timetable
        lab_subj = Subject.objects.create(
            code="CS8511",
            name="Data Structures Lab",
            semester=5,
            credits=2,
            subject_type="Lab",
            staff=self.hod
        )

        # 1. Assign Lab in Batch A mode
        post_batch_a = {
            'current_batch': 'A',
            'subject_Tuesday_1': 'LAB_SESSION',
            'lab_a_Tuesday_1': str(lab_subj.id),
        }
        resp = self.client.post(reverse('staffs:edit_timetable', args=[5]), post_batch_a)
        self.assertEqual(resp.status_code, 302)

        # Verify Batch A entry was created with lab_subj
        tt_a = Timetable.objects.filter(semester=5, day='Tuesday', period=1, batch='A').first()
        self.assertIsNotNone(tt_a)
        self.assertEqual(tt_a.subject, lab_subj)

        # 2. Verify GET response for Batch A view mode renders only Batch A box
        resp_a = self.client.get(reverse('staffs:hod_published_timetables') + '?semester=5&batch=A&tab=edit')
        self.assertEqual(resp_a.status_code, 200)
        self.assertContains(resp_a, 'batch_a_box_Tuesday_1')
        self.assertNotContains(resp_a, 'batch_b_box_Tuesday_1')

    def test_history_version_snapshot_rendering(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        from staffs.models import Subject, Timetable, PublishedTimetableVersion
        lab_a = Subject.objects.create(
            code="CS8511", name="DS Lab", semester=5, credits=2, subject_type="Lab", staff=self.hod
        )
        lab_b = Subject.objects.create(
            code="CS8512", name="DBMS Lab", semester=5, credits=2, subject_type="Lab", staff=self.hod
        )

        Timetable.objects.create(semester=5, academic_year='2026-2027', day='Monday', period=1, batch='A', subject=lab_a, staff=self.hod)
        Timetable.objects.create(semester=5, academic_year='2026-2027', day='Monday', period=1, batch='B', subject=lab_b, staff=self.hod)

        # Create Version Snapshot
        post_snap = {'action': 'create_version_snapshot', 'version_label': 'v1.0 Test'}
        resp = self.client.post(reverse('staffs:hod_published_timetables') + '?semester=5&academic_year=2026-2027&tab=history', post_snap)
        self.assertEqual(resp.status_code, 302)

        # GET history tab and check subject codes CS8511 and CS8512 rendered
        resp_hist = self.client.get(reverse('staffs:hod_published_timetables') + '?semester=5&academic_year=2026-2027&tab=history')
        self.assertEqual(resp_hist.status_code, 200)
        self.assertContains(resp_hist, 'CS8511')
        self.assertContains(resp_hist, 'CS8512')


class AdditionalRolesTestCase(TestCase):
    def setUp(self):
        from django.contrib.auth.hashers import make_password
        self.staff = Staff.objects.create(
            staff_id="STAFF_TEST_ROLE",
            name="Test Role Faculty",
            email="testrole@example.com",
            password=make_password("password123"),
            role="Course Incharge",
            is_profile_complete=True
        )
        self.hod = Staff.objects.create(
            staff_id="HOD_TEST_ROLE",
            name="HOD Role Faculty",
            email="hodrole@example.com",
            password=make_password("password123"),
            role="HOD",
            is_profile_complete=True
        )

    def test_timetable_incharge_role_access(self):
        # By default, a Course Incharge gets redirect on edit_timetable
        self.client.login(username=self.staff.staff_id, password="password123")
        session = self.client.session
        session['staff_id'] = self.staff.staff_id
        session.save()

        response = self.client.get(reverse('staffs:edit_timetable', args=[5]))
        self.assertRedirects(response, '/staffs/timetable/')

        response = self.client.get(reverse('staffs:assign_lab_batches') + '?semester=5')
        self.assertRedirects(response, '/staffs/dashboard/')

        # Elevate to timetable incharge
        self.staff.is_timetable_incharge = True
        self.staff.save()

        response = self.client.get(reverse('staffs:edit_timetable', args=[5]))
        self.assertEqual(response.status_code, 200)

        response = self.client.get(reverse('staffs:assign_lab_batches') + '?semester=5')
        self.assertEqual(response.status_code, 200)

    def test_scholarship_officer_role_access(self):
        # By default, Course Incharge gets redirect on scholarship_manager
        self.client.login(username=self.staff.staff_id, password="password123")
        session = self.client.session
        session['staff_id'] = self.staff.staff_id
        session.save()

        response = self.client.get(reverse('staffs:scholarship_manager'))
        self.assertRedirects(response, '/staffs/dashboard/')

        # Elevate to scholarship officer
        self.staff.is_scholarship_officer = True
        self.staff.save()

        response = self.client.get(reverse('staffs:scholarship_manager'))
        self.assertEqual(response.status_code, 200)

    def test_timetable_incharge_and_scholarship_officer_limits(self):
        # Create a second timetable incharge and a second scholarship officer (fine, count=2)
        staff2 = Staff.objects.create(
            staff_id="STAFF2",
            name="Staff Two",
            email="staff2@example.com",
            is_timetable_incharge=True,
            is_scholarship_officer=True,
            is_profile_complete=True
        )

        # Update self.staff to be timetable incharge and scholarship officer as well (fine, count=2)
        self.staff.is_timetable_incharge = True
        self.staff.is_scholarship_officer = True
        self.staff.save()

        # Attempt to create a third timetable incharge should fail validation
        staff3 = Staff(
            staff_id="STAFF3",
            name="Staff Three",
            email="staff3@example.com",
            is_timetable_incharge=True,
            is_profile_complete=True
        )
        with self.assertRaises(ValidationError):
            staff3.clean()

        # Attempt to create a third scholarship officer should fail validation
        staff4 = Staff(
            staff_id="STAFF4",
            name="Staff Four",
            email="staff4@example.com",
            is_scholarship_officer=True,
            is_profile_complete=True
        )
        with self.assertRaises(ValidationError):
            staff4.clean()


class StaffPortfolioTestCase(TestCase):
    def setUp(self):
        from django.contrib.auth.hashers import make_password
        self.staff = Staff.objects.create(
            staff_id="PORTFOLIO_STAFF",
            name="Portfolio Faculty",
            email="portfaculty@example.com",
            password=make_password("password123"),
            role="Course Incharge",
            is_profile_complete=True
        )

    def test_portfolio_add_award(self):
        from staffs.models import StaffAwardHonour
        
        self.client.login(username=self.staff.staff_id, password="password123")
        session = self.client.session
        session['staff_id'] = self.staff.staff_id
        session.save()

        # Send POST request to add an award
        response = self.client.post(reverse('staffs:portfolio_add_award'), {
            'title': 'Best Teacher Award',
            'awarded_by': 'University',
            'description': 'Awarded for excellence in teaching.',
            'year': '2026',
            'category': 'Award',
        })
        
        # Verify redirect to staff_portfolio
        self.assertRedirects(response, reverse('staffs:staff_portfolio'))
        
        # Verify award was created and associated with staff
        awards = StaffAwardHonour.objects.filter(title='Best Teacher Award')
        self.assertEqual(awards.count(), 1)
        award = awards.first()
        self.assertIn(self.staff, award.staff.all())


class DepartmentTaskTestCase(TestCase):
    def setUp(self):
        from django.contrib.auth.hashers import make_password
        from staffs.models import DepartmentTask
        self.hod = Staff.objects.create(
            staff_id="HOD_TASK_TEST",
            name="HOD Task Admin",
            email="hodtaskadmin@example.com",
            password=make_password("password123"),
            role="HOD",
            is_profile_complete=True
        )
        self.faculty1 = Staff.objects.create(
            staff_id="FACULTY1_TASK",
            name="Faculty Member One",
            email="fac1task@example.com",
            password=make_password("password123"),
            role="Course Incharge",
            is_profile_complete=True
        )
        self.faculty2 = Staff.objects.create(
            staff_id="FACULTY2_TASK",
            name="Faculty Member Two",
            email="fac2task@example.com",
            password=make_password("password123"),
            role="Course Incharge",
            is_profile_complete=True
        )
        DepartmentTask.seed_default_tasks()

    def test_seed_tasks_count(self):
        from staffs.models import DepartmentTask
        self.assertEqual(DepartmentTask.objects.count(), 58)

    def test_manage_department_tasks_get_and_post(self):
        from staffs.models import DepartmentTask
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # GET request
        response = self.client.get(reverse('staffs:manage_department_tasks'))
        self.assertEqual(response.status_code, 200)

        # Assign Task 1 (Department Administration) to both faculty members via checkboxes
        task1 = DepartmentTask.objects.get(task_number=1)
        post_data = {
            f'task_{task1.id}': [self.faculty1.staff_id, self.faculty2.staff_id]
        }
        post_response = self.client.post(reverse('staffs:manage_department_tasks'), post_data)
        self.assertRedirects(post_response, reverse('staffs:manage_department_tasks'))

        # Verify task 1 is assigned to both faculty members
        task1.refresh_from_db()
        self.assertEqual(task1.assigned_staff.count(), 2)
        self.assertIn(self.faculty1, task1.assigned_staff.all())
        self.assertIn(self.faculty2, task1.assigned_staff.all())

    def test_export_staff_tasks_csv(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        response = self.client.get(reverse('staffs:export_staff_tasks_csv'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')

    def test_export_task_matrix_csv(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()
        response = self.client.get(reverse('staffs:export_task_matrix_csv'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/csv; charset=utf-8')

    def test_add_department_task_dynamically(self):
        from staffs.models import DepartmentTask
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        # Test standard POST
        post_data = {
            'name': 'NAAC Criterion 2 Incharge',
            'category': 'Accreditation & Quality',
            'assigned_staff': [self.faculty1.staff_id]
        }
        response = self.client.post(reverse('staffs:add_department_task'), post_data)
        self.assertRedirects(response, reverse('staffs:manage_department_tasks'))

        new_task = DepartmentTask.objects.filter(name='NAAC Criterion 2 Incharge').first()
        self.assertIsNotNone(new_task)
        self.assertEqual(new_task.category, 'Accreditation & Quality')
        self.assertEqual(new_task.assigned_staff.count(), 1)
        self.assertIn(self.faculty1, new_task.assigned_staff.all())

        # Test AJAX POST
        ajax_data = {
            'name': 'NBA Committee Lead',
            'category': 'Accreditation & Quality',
            'assigned_staff': [self.faculty2.staff_id]
        }
        ajax_resp = self.client.post(
            reverse('staffs:add_department_task'),
            ajax_data,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(ajax_resp.status_code, 200)
        json_data = ajax_resp.json()
        self.assertTrue(json_data['success'])
        self.assertEqual(json_data['task']['name'], 'NBA Committee Lead')

    def test_edit_department_task_dynamically(self):
        from staffs.models import DepartmentTask
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        task1 = DepartmentTask.objects.get(task_number=1)
        edit_data = {
            'name': 'Updated Department Administration Role',
            'category': 'Executive Governance',
            'task_number': '1'
        }
        resp = self.client.post(
            reverse('staffs:edit_department_task', args=[task1.id]),
            edit_data,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        task1.refresh_from_db()
        self.assertEqual(task1.name, 'Updated Department Administration Role')
        self.assertEqual(task1.category, 'Executive Governance')

    def test_delete_department_task_dynamically(self):
        from staffs.models import DepartmentTask
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        task_to_del = DepartmentTask.objects.create(name='Temp Task To Remove', category='Temp')
        task_id = task_to_del.id

        resp = self.client.post(
            reverse('staffs:delete_department_task', args=[task_id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        self.assertFalse(DepartmentTask.objects.filter(id=task_id).exists())

    def test_manage_department_tasks_ajax_save(self):
        from staffs.models import DepartmentTask
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

        task1 = DepartmentTask.objects.get(task_number=1)
        post_data = {
            f'task_{task1.id}': [self.faculty1.staff_id]
        }
        resp = self.client.post(
            reverse('staffs:manage_department_tasks'),
            post_data,
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['success'])
        task1.refresh_from_db()
        self.assertIn(self.faculty1, task1.assigned_staff.all())


    def test_technical_officer_role_dashboard_and_live_visualisation(self):
        to_staff = Staff.objects.create(
            staff_id="TECH001",
            name="Tech Officer",
            email="tech001@example.com",
            role="Technical Officer",
            is_profile_complete=True
        )
        session = self.client.session
        session['staff_id'] = to_staff.staff_id
        session.save()

        # Test Dashboard render using staffdash_technical.html
        response = self.client.get(reverse('staffs:staff_dashboard'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'staff/staffdash_technical.html')

        # Test Access to Live Class Visualisation for Technical Officer
        vis_response = self.client.get(reverse('staffs:hod_live_class_visualisation'))
        self.assertEqual(vis_response.status_code, 200)

    def test_document_request_borrow_and_return_workflow(self):
        from students.models import DocumentRequest, Student
        
        # 1. Create Student & Office Staff
        student = Student.objects.create(
            roll_number="DOCSTUD01",
            student_name="Document Student",
            student_email="docstud@example.com",
            current_semester=4
        )
        office_staff = Staff.objects.create(
            staff_id="OFFICE01",
            name="Office Staff Member",
            email="office@example.com",
            role="Office Staff",
            is_profile_complete=True
        )

        # 2. Student applies for 10th Marksheet request
        session = self.client.session
        session['student_id'] = student.pk
        session['student_roll_number'] = student.roll_number
        session.save()

        apply_resp = self.client.post(reverse('apply_document_request'), {
            'document_type': '10th Marksheet',
            'reason': 'Required for Passport application',
            'expected_return_date': '2026-09-01'
        })
        self.assertEqual(apply_resp.status_code, 302)

        # Verify DocumentRequest created with status='Pending'
        doc_req = DocumentRequest.objects.get(student=student, document_type='10th Marksheet')
        self.assertEqual(doc_req.status, 'Pending')
        self.assertEqual(doc_req.reason, 'Required for Passport application')

        # 3. Office Staff views and marks as Ready for Collection
        session['staff_id'] = office_staff.staff_id
        session.save()

        ready_resp = self.client.post(reverse('staffs:office_manage_document_requests'), {
            'action': 'ready',
            'request_id': doc_req.id,
            'office_remarks': 'Document ready at counter 2'
        })
        self.assertEqual(ready_resp.status_code, 302)
        doc_req.refresh_from_db()
        self.assertEqual(doc_req.status, 'Ready for Collection')
        self.assertIsNotNone(doc_req.ready_at)

        # 4. Office Staff marks as Collected (Handed over to student)
        collected_resp = self.client.post(reverse('staffs:office_manage_document_requests'), {
            'action': 'collected',
            'request_id': doc_req.id
        })
        self.assertEqual(collected_resp.status_code, 302)
        doc_req.refresh_from_db()
        self.assertEqual(doc_req.status, 'Collected (Not Returned)')
        self.assertIsNotNone(doc_req.collected_at)

        # 5. Student returns physical document to office -> Office marks as Returned
        returned_resp = self.client.post(reverse('staffs:office_manage_document_requests'), {
            'action': 'returned',
            'request_id': doc_req.id
        })
        self.assertEqual(returned_resp.status_code, 302)
        doc_req.refresh_from_db()
        self.assertEqual(doc_req.status, 'Returned')
        self.assertIsNotNone(doc_req.returned_at)

    def test_scholarship_application_and_multi_filter_workflow(self):
        from students.models import ScholarshipApplication, Student, PersonalInfo, ScholarshipInfo
        
        # 1. Create Student & Scholarship Officer
        student = Student.objects.create(
            roll_number="SCHSTUD01",
            student_name="Scholarship Student",
            student_email="schstud@example.com",
            program_level="UG",
            current_semester=3
        )
        PersonalInfo.objects.create(
            student=student,
            community="BC",
            gender="Female",
            is_hosteler=True
        )
        officer = Staff.objects.create(
            staff_id="SCHOFF01",
            name="Scholarship Officer",
            email="schoff@example.com",
            role="Scholarship Officer",
            is_profile_complete=True
        )

        # 2. Student applies for BC/MBC Scholarship
        session = self.client.session
        session['student_pk'] = student.pk
        session['student_roll_number'] = student.roll_number
        session.save()

        apply_resp = self.client.post(reverse('apply_scholarship'), {
            'scholarship_type': 'BCMBC',
            'application_no': 'BC20269988',
            'annual_income': '180000',
            'income_certificate_no': 'INC-2026-99',
            'bank_account_no': '1234567890',
            'bank_ifsc': 'SBIN0001234'
        })
        self.assertEqual(apply_resp.status_code, 302)

        # Verify application created
        app = ScholarshipApplication.objects.get(student=student, scholarship_type='BCMBC')
        self.assertEqual(app.status, 'Pending Office Verification')
        self.assertEqual(app.annual_income, 180000)

        # 3. Test duplicate active application prevention
        dup_resp = self.client.post(reverse('apply_scholarship'), {
            'scholarship_type': 'BCMBC',
            'application_no': 'BC20269988'
        })
        self.assertEqual(dup_resp.status_code, 302)
        self.assertEqual(ScholarshipApplication.objects.filter(student=student, scholarship_type='BCMBC').count(), 1)

        # 4. Scholarship Officer uses multi-combination filter
        session['staff_id'] = officer.staff_id
        session.save()

        filter_url = reverse('staffs:scholarship_manager') + '?scholarship_types=BCMBC&community=BC&status=Pending+Office+Verification&max_income=250000'
        filter_resp = self.client.get(filter_url)
        self.assertEqual(filter_resp.status_code, 200)
        self.assertIn(app, filter_resp.context['applications'])

        # 5. Scholarship Officer approves application
        approve_resp = self.client.post(reverse('staffs:scholarship_manager'), {
            'action': 'approve',
            'app_id': app.id,
            'office_remarks': 'Verified against income certificate'
        })
        self.assertEqual(approve_resp.status_code, 302)

        app.refresh_from_db()
        self.assertEqual(app.status, 'Verified & Recommended')
        self.assertIsNotNone(app.verified_at)
        # Verify sync to ScholarshipInfo model
        sch_info = ScholarshipInfo.objects.get(student=student)
        self.assertTrue(sch_info.sch_bcmbc)

class ClassInchargeBatchTestCase(TestCase):
    def setUp(self):
        Staff.objects.all().delete()

    def test_whole_semester_class_incharge(self):
        ci = Staff.objects.create(
            staff_id="CI01",
            name="Whole Sem Incharge",
            email="ci01@example.com",
            role="Class Incharge",
            assigned_semester=3,
            assigned_batch="All"
        )
        ci.clean()
        self.assertEqual(ci.assigned_class_display, "Sem 3")

    def test_batch_a_and_b_separate_incharges(self):
        ci_a = Staff.objects.create(
            staff_id="CI_A",
            name="Batch A Incharge",
            email="cia@example.com",
            role="Class Incharge",
            assigned_semester=4,
            assigned_batch="A"
        )
        ci_a.clean()
        self.assertEqual(ci_a.assigned_class_display, "Sem 4 (Batch A)")

        ci_b = Staff.objects.create(
            staff_id="CI_B",
            name="Batch B Incharge",
            email="cib@example.com",
            role="Class Incharge",
            assigned_semester=4,
            assigned_batch="B"
        )
        ci_b.clean()
        self.assertEqual(ci_b.assigned_class_display, "Sem 4 (Batch B)")

    def test_batch_conflict_validation(self):
        Staff.objects.create(
            staff_id="CI_A",
            name="Batch A Incharge",
            email="cia@example.com",
            role="Class Incharge",
            assigned_semester=5,
            assigned_batch="A"
        )

        # Attempting to assign another Class Incharge to Batch A for Sem 5 should fail
        ci_a2 = Staff(
            staff_id="CI_A2",
            name="Another Batch A",
            email="cia2@example.com",
            role="Class Incharge",
            assigned_semester=5,
            assigned_batch="A"
        )
        with self.assertRaises(ValidationError):
            ci_a2.clean()

        # Attempting to assign Whole Sem when Batch A exists should fail
        ci_all = Staff(
            staff_id="CI_ALL",
            name="Whole Sem Incharge",
            email="ciall@example.com",
            role="Class Incharge",
            assigned_semester=5,
            assigned_batch="All"
        )
        with self.assertRaises(ValidationError):
            ci_all.clean()


class ScholarshipDistributionDashboardTestCase(TestCase):
    def setUp(self):
        Staff.objects.all().delete()
        from students.models import Student, ScholarshipInfo, ScholarshipApplication
        Student.objects.all().delete()

        import datetime
        from staffs.models import StaffQualification
        self.officer = Staff.objects.create(
            staff_id="SCHOFFTEST",
            name="Test Scholarship Officer",
            email="schofficer@test.edu",
            mobile_number="9876543210",
            date_of_birth=datetime.date(1985, 1, 1),
            date_of_joining=datetime.date(2015, 1, 1),
            address="Campus Quarters",
            salutation="Dr.",
            role="Scholarship Officer",
            is_profile_complete=True
        )
        StaffQualification.objects.create(
            staff=self.officer,
            degree="Ph.D.",
            university="University"
        )

        # Student 1: Checked First Graduate and BC/MBC in registration
        self.stud1 = Student.objects.create(
            roll_number="STUDREG01",
            student_name="Student Reg 1",
            student_email="stud1@test.edu",
            program_level="UG",
            current_semester=1
        )
        ScholarshipInfo.objects.create(
            student=self.stud1,
            is_first_graduate=True,
            sch_bcmbc=True
        )

        # Student 2: Checked Tamizh Puthalvan in registration
        self.stud2 = Student.objects.create(
            roll_number="STUDREG02",
            student_name="Student Reg 2",
            student_email="stud2@test.edu",
            program_level="UG",
            current_semester=2
        )
        ScholarshipInfo.objects.create(
            student=self.stud2,
            sch_tamizh=True
        )

        # Student 1 applied for First Graduate on portal
        self.app_fg = ScholarshipApplication.objects.create(
            student=self.stud1,
            scholarship_type='FG',
            application_no='APP-FG-001',
            status='Pending Office Verification'
        )

        # Student 2 applied for Post-Matric on portal (was NOT checked in registration)
        self.app_pm = ScholarshipApplication.objects.create(
            student=self.stud2,
            scholarship_type='POSTMATRIC',
            application_no='APP-PM-002',
            status='Pending Office Verification'
        )

    def test_scholarship_application_reg_property(self):
        # app_fg: student1 checked FG in reg -> True
        self.assertTrue(self.app_fg.is_checked_in_registration)
        # app_pm: student2 did not check POSTMATRIC in reg -> False
        self.assertFalse(self.app_pm.is_checked_in_registration)

    def test_scholarship_distribution_dashboard_counts(self):
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        response = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer')
        self.assertEqual(response.status_code, 200)

        # Check applied counts in context
        sch_scheme_counts = response.context['sch_scheme_counts']
        self.assertEqual(sch_scheme_counts['FG'], 1)
        self.assertEqual(sch_scheme_counts['POSTMATRIC'], 1)
        self.assertEqual(sch_scheme_counts['BCMBC'], 0)
        self.assertEqual(sch_scheme_counts['TAMIZH'], 0)

        # Check checked during reg counts in context
        sch_reg_counts = response.context['sch_reg_counts']
        self.assertEqual(sch_reg_counts['FG'], 1)
        self.assertEqual(sch_reg_counts['BCMBC'], 1)
        self.assertEqual(sch_reg_counts['TAMIZH'], 1)
        self.assertEqual(sch_reg_counts['POSTMATRIC'], 0)

        # Check not applied counts in context
        sch_not_applied_counts = response.context['sch_not_applied_counts']
        self.assertEqual(sch_not_applied_counts['FG'], 0)
        self.assertEqual(sch_not_applied_counts['BCMBC'], 1)
        self.assertEqual(sch_not_applied_counts['TAMIZH'], 1)
        self.assertEqual(sch_not_applied_counts['POSTMATRIC'], 0)

        # Check template rendering has Applied, In Reg, and Not Applied mentions
        content = response.content.decode('utf-8')
        self.assertIn("Scholarship Scheme Distribution", content)
        self.assertIn("Applied:</strong> Portal Applications", content)
        self.assertIn("In Reg:</strong> Checked During Reg", content)
        self.assertIn("Not Applied:</strong> Checked in Reg, Awaiting Application", content)
        self.assertIn("Not Applied", content)
        self.assertIn("Checked in Reg", content)
        self.assertIn("Portal Application", content)

    def test_scholarship_csv_export_excel_formatting(self):
        # Configure large numeric roll number and bank account number (which Excel would otherwise turn into scientific notation 2.34E+09 / 4.32E+12)
        from students.models import Student, ScholarshipApplication
        stud_excel = Student.objects.create(
            roll_number="2341101001",
            student_name="Sachin A",
            student_email="sachin.excel@test.edu",
            program_level="UG",
            current_semester=6
        )
        ScholarshipApplication.objects.create(
            student=stud_excel,
            scholarship_type='FG',
            application_no='20240987654',
            annual_income=120000,
            bank_account_no='4321098765432',
            bank_ifsc='ICIC0001234',
            status='Pending Office Verification'
        )

        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        response = self.client.get(reverse('staffs:scholarship_manager') + '?export=csv')
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        self.assertIn('attachment; filename="scholarship_applications_audit.csv"', response['Content-Disposition'])

        import csv, io
        reader = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
        header = reader[0]
        self.assertEqual(header[0], 'Roll Number')
        self.assertEqual(header[6], 'Academic Year')
        self.assertEqual(header[10], 'Bank Account')
        # Ensure roll number and bank account are wrapped in f'="<val>"' so Excel does not convert to scientific notation
        self.assertEqual(reader[1][0], '="2341101001"')
        self.assertEqual(reader[1][6], '2026-2027')
        self.assertEqual(reader[1][10], '="4321098765432"')
        self.assertEqual(reader[1][11], 'ICIC0001234')

    def test_scholarship_pdf_export_full(self):
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        response = self.client.get(reverse('staffs:scholarship_manager') + '?export=pdf')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('attachment; filename="scholarship_applications_audit.pdf"', response['Content-Disposition'])
        self.assertTrue(response.content.startswith(b'%PDF-'))

    def test_scholarship_batch_export_pdf_selected(self):
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # Submit batch export for selected application checkbox
        response = self.client.post(
            reverse('staffs:scholarship_manager'),
            {'action': 'export_pdf', 'app_ids': [self.app_fg.id]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('selected_scholarships_audit.pdf', response['Content-Disposition'])
        self.assertTrue(response.content.startswith(b'%PDF-'))

    def test_scholarship_batch_export_csv_selected(self):
        from students.models import Student, ScholarshipApplication
        stud_batch = Student.objects.create(
            roll_number="2341101099",
            student_name="Batch Student",
            student_email="batch.stud@test.edu",
            program_level="UG",
            current_semester=6
        )
        app_batch = ScholarshipApplication.objects.create(
            student=stud_batch,
            scholarship_type='FG',
            academic_year='2027-2028',
            bank_account_no='4321098765432',
            status='Pending Office Verification'
        )

        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        response = self.client.post(
            reverse('staffs:scholarship_manager'),
            {'action': 'export_csv', 'app_ids': [app_batch.id]}
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response['Content-Type'])
        self.assertIn('selected_scholarships_audit.csv', response['Content-Disposition'])

        import csv, io
        reader = list(csv.reader(io.StringIO(response.content.decode('utf-8-sig'))))
        self.assertEqual(reader[1][0], '="2341101099"')
        self.assertEqual(reader[1][6], '2027-2028')
        self.assertEqual(reader[1][10], '="4321098765432"')

    def test_scholarship_academic_year_filtering_and_application_reset(self):
        """Test academic year scoping, application reset for new year, and officer dashboard filter."""
        from students.models import ScholarshipApplication

        # Create 2026-2027 application
        app_26 = ScholarshipApplication.objects.create(
            student=self.stud1,
            scholarship_type='POSTMATRIC',
            academic_year='2026-2027',
            status='Verified & Recommended'
        )
        # Create 2027-2028 application for same student and same scheme (allowed because academic year changed)
        app_27 = ScholarshipApplication.objects.create(
            student=self.stud1,
            scholarship_type='POSTMATRIC',
            academic_year='2027-2028',
            status='Pending Office Verification'
        )

        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # 1. Scholarship Manager filter by 2026-2027
        resp_26 = self.client.get(reverse('staffs:scholarship_manager') + '?academic_year=2026-2027')
        self.assertEqual(resp_26.status_code, 200)
        apps_26 = list(resp_26.context['applications'])
        self.assertIn(app_26, apps_26)
        self.assertNotIn(app_27, apps_26)

        # 2. Scholarship Manager filter by 2027-2028
        resp_27 = self.client.get(reverse('staffs:scholarship_manager') + '?academic_year=2027-2028')
        self.assertEqual(resp_27.status_code, 200)
        apps_27 = list(resp_27.context['applications'])
        self.assertIn(app_27, apps_27)
        self.assertNotIn(app_26, apps_27)

        # 3. Staff Dashboard filter by 2027-2028
        dash_resp = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&academic_year=2027-2028')
        self.assertEqual(dash_resp.status_code, 200)
        recent_sch = list(dash_resp.context['recent_sch_apps'])
        self.assertIn(app_27, recent_sch)
        self.assertNotIn(app_26, recent_sch)
        self.assertEqual(dash_resp.context['selected_academic_year'], '2027-2028')

    def test_roster_tag_display_and_filtering(self):
        """Tests that the student roster displays students with Applied and In Reg tags and respects tag filters."""
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # 1. Base dashboard without filters - all schemes
        resp = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer')
        self.assertEqual(resp.status_code, 200)
        roster = list(resp.context['recent_sch_apps'])
        
        # In setUp:
        # stud1 applied for FG and checked FG in reg -> BOTH tags
        # stud1 checked BCMBC in reg (no application) -> In Reg tag
        # stud2 applied for POSTMATRIC (not in reg) -> Applied tag
        # stud2 checked TAMIZH in reg (no application) -> In Reg tag
        self.assertEqual(resp.context['roster_total_count'], 4)
        self.assertEqual(resp.context['roster_applied_count'], 2)
        self.assertEqual(resp.context['roster_in_reg_count'], 3)
        self.assertEqual(resp.context['roster_both_count'], 1)
        self.assertEqual(resp.context['roster_in_reg_only_count'], 2)

        content = resp.content.decode('utf-8')
        self.assertIn("Tag Filter:", content)
        self.assertIn("Applied (2)", content)
        self.assertIn("In Reg (3)", content)
        self.assertIn("Both Applied & Reg (1)", content)

        # 2. Filter by scholarship_type=BCMBC (in setUp, BCMBC has 0 applied and 1 in reg)
        resp_bcmbc = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&scholarship_type=BCMBC')
        self.assertEqual(resp_bcmbc.status_code, 200)
        roster_bcmbc = list(resp_bcmbc.context['recent_sch_apps'])
        self.assertEqual(len(roster_bcmbc), 1)
        item_bcmbc = roster_bcmbc[0]
        self.assertEqual(item_bcmbc.student.roll_number, self.stud1.roll_number)
        self.assertEqual(item_bcmbc.scholarship_type, 'BCMBC')
        self.assertFalse(item_bcmbc.is_applied)
        self.assertTrue(item_bcmbc.is_in_reg)

        # 3. Filter by source_tag=applied (only portal applications: FG and POSTMATRIC)
        resp_applied = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&source_tag=applied')
        self.assertEqual(resp_applied.status_code, 200)
        roster_applied = list(resp_applied.context['recent_sch_apps'])
        self.assertEqual(len(roster_applied), 2)
        applied_types = {x.scholarship_type for x in roster_applied}
        self.assertEqual(applied_types, {'FG', 'POSTMATRIC'})

        # 4. Filter by source_tag=in_reg (all students who checked during registration)
        resp_in_reg = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&source_tag=in_reg')
        self.assertEqual(resp_in_reg.status_code, 200)
        roster_in_reg = list(resp_in_reg.context['recent_sch_apps'])
        # 2 unique students (stud1 with multiple in-reg schemes grouped in 1 record, stud2 with 1 scheme)
        self.assertEqual(len(roster_in_reg), 2)
        self.assertEqual(sum(x.scholarship_count for x in roster_in_reg), 3)

        # 5. Filter by source_tag=both (both applied and checked during registration: FG for stud1)
        resp_both = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&source_tag=both')
        self.assertEqual(resp_both.status_code, 200)
        roster_both = list(resp_both.context['recent_sch_apps'])
        self.assertEqual(len(roster_both), 1)
        self.assertEqual(roster_both[0].student.roll_number, self.stud1.roll_number)
        self.assertEqual(roster_both[0].scholarship_type, 'FG')
        self.assertTrue(roster_both[0].is_applied)
        self.assertTrue(roster_both[0].is_in_reg)

        # 6. Filter by source_tag=in_reg_only (checked in reg but no application yet)
        resp_reg_only = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&source_tag=in_reg_only')
        self.assertEqual(resp_reg_only.status_code, 200)
        roster_reg_only = list(resp_reg_only.context['recent_sch_apps'])
        self.assertEqual(len(roster_reg_only), 2)
        reg_only_types = {x.scholarship_type for x in roster_reg_only}
        self.assertEqual(reg_only_types, {'BCMBC', 'TAMIZH'})

        # 7. Filter by source_tag=not_applied (alias for in_reg_only)
        resp_not_app = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&source_tag=not_applied')
        self.assertEqual(resp_not_app.status_code, 200)
        roster_not_app = list(resp_not_app.context['recent_sch_apps'])
        self.assertEqual(len(roster_not_app), 2)
        self.assertEqual({x.scholarship_type for x in roster_not_app}, {'BCMBC', 'TAMIZH'})

    def test_roster_csv_export(self):
        """Tests that the Scholarship Officer can export the roster with tags to CSV."""
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        resp = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&export=csv')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('text/csv', resp['Content-Type'])
        self.assertIn('attachment; filename="scholarship_roster_all_all.csv"', resp['Content-Disposition'])

        import csv, io
        reader = list(csv.reader(io.StringIO(resp.content.decode('utf-8-sig'))))
        header = reader[0]
        self.assertEqual(header[0], 'Roll Number')
        self.assertEqual(header[1], 'Student Name')
        self.assertEqual(header[6], 'Scholarship Scheme')
        self.assertEqual(header[7], 'Tags')
        # Check that rows have tag strings like 'Applied & In Reg', 'In Reg', 'Applied'
        tags_col = [row[7] for row in reader[1:]]
        self.assertIn('Applied & In Reg', tags_col)
        self.assertIn('In Reg', tags_col)
        self.assertIn('Applied', tags_col)

    def test_potential_eligible_desk_population(self):
        """Tests that potential eligible desk mode populates registered candidates even without income threshold."""
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # 1. Access potential eligible desk without income threshold
        resp = self.client.get(reverse('staffs:scholarship_manager') + '?mode=potential_eligible')
        self.assertEqual(resp.status_code, 200)
        students = list(resp.context['students'])
        self.assertEqual(len(students), 2)
        roll_nos = {s.roll_number for s in students}
        self.assertEqual(roll_nos, {self.stud1.roll_number, self.stud2.roll_number})

        # 2. Filter by scheme=sch_bcmbc
        resp_bcmbc = self.client.get(reverse('staffs:scholarship_manager') + '?mode=potential_eligible&scheme=sch_bcmbc')
        self.assertEqual(resp_bcmbc.status_code, 200)
        students_bcmbc = list(resp_bcmbc.context['students'])
        self.assertEqual(len(students_bcmbc), 1)
        self.assertEqual(students_bcmbc[0].roll_number, self.stud1.roll_number)

        # 3. Filter by search q
        resp_q = self.client.get(reverse('staffs:scholarship_manager') + f'?mode=potential_eligible&q={self.stud2.roll_number}')
        self.assertEqual(resp_q.status_code, 200)
        students_q = list(resp_q.context['students'])
        self.assertEqual(len(students_q), 1)
        self.assertEqual(students_q[0].roll_number, self.stud2.roll_number)

    def test_multiple_scholarships_grouped_in_single_record(self):
        """Tests that a student with multiple scholarships (applied/in-reg) appears as one record with all scholarships listed down."""
        from students.models import Student, PersonalInfo, ScholarshipInfo, ScholarshipApplication
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # Create student with 3 scholarships in registration like in screenshot
        stud_multi = Student.objects.create(
            roll_number="2338010002",
            student_name="AARTHI S",
            current_semester=7,
            program_level="UG"
        )
        PersonalInfo.objects.create(
            student=stud_multi,
            community="BC",
            gender="Female"
        )
        ScholarshipInfo.objects.create(
            student=stud_multi,
            sch_bcmbc=True,
            is_first_graduate=True,
            sch_pudhumai=True
        )

        resp = self.client.get(reverse('staffs:staff_dashboard') + '?active_role=Scholarship+Officer&q=2338010002')
        self.assertEqual(resp.status_code, 200)
        roster = list(resp.context['recent_sch_apps'])

        # Exactly 1 student record
        self.assertEqual(len(roster), 1)
        record = roster[0]
        self.assertEqual(record.student.roll_number, "2338010002")
        self.assertEqual(record.student.student_name, "AARTHI S")

        # All 3 scholarships listed in that record
        self.assertEqual(record.scholarship_count, 3)
        scheme_types = {s.scholarship_type for s in record.scholarships}
        self.assertEqual(scheme_types, {'BCMBC', 'FG', 'PUDHUMAI'})

        content = resp.content.decode('utf-8')
        # Student roll appears in table
        self.assertIn("2338010002", content)
        self.assertIn("AARTHI S", content)
        # All 3 scholarship scheme names appear
        self.assertIn("BC / MBC Welfare Scholarship", content)
        self.assertIn("First Graduate Scholarship", content)
        self.assertIn("Pudhumai Penn Scheme (Higher Ed for Girls)", content)

    def test_pagination_preserves_filter_parameters(self):
        """Tests that moving to the next page preserves applied filters and does not reset them."""
        from students.models import Student, ScholarshipInfo
        session = self.client.session
        session['staff_id'] = self.officer.staff_id
        session.save()

        # Create 35 distinct students with semester 7 and BCMBC to exceed 30 per page
        for i in range(35):
            st = Student.objects.create(
                roll_number=f"23380199{i:02d}",
                student_name=f"Paginate Stud {i}",
                current_semester=7,
                program_level="UG"
            )
            ScholarshipInfo.objects.create(
                student=st,
                sch_bcmbc=True
            )

        filter_url = (
            reverse('staffs:staff_dashboard') +
            '?active_role=Scholarship+Officer&scholarship_type=BCMBC&semester=7&source_tag=in_reg&academic_year=2026-2027'
        )
        resp_p1 = self.client.get(filter_url)
        self.assertEqual(resp_p1.status_code, 200)
        page1_obj = resp_p1.context['recent_sch_apps']
        self.assertTrue(page1_obj.has_next())

        # Check that Next page link contains page=2 and all filter query parameters
        content = resp_p1.content.decode('utf-8')
        self.assertIn("page=2", content)
        self.assertIn("scholarship_type=BCMBC", content)
        self.assertIn("semester=7", content)
        self.assertIn("source_tag=in_reg", content)
        self.assertIn("academic_year=2026-2027", content)

        # Move to page 2 with preserved query params
        next_page_url = filter_url + '&page=2'
        resp_p2 = self.client.get(next_page_url)
        self.assertEqual(resp_p2.status_code, 200)
        self.assertEqual(resp_p2.context['recent_sch_apps'].number, 2)
        # Filters are still retained
        self.assertEqual(resp_p2.context['req_sch_type'], 'BCMBC')
        self.assertEqual(resp_p2.context['req_sch_sem'], '7')
        self.assertEqual(resp_p2.context['req_sch_tag'], 'in_reg')
        self.assertEqual(resp_p2.context['selected_academic_year'], '2026-2027')


class PermanentHourSwapTestCase(TestCase):
    def setUp(self):
        from staffs.models import StaffHourSwapRequest, StaffNotification, AuditLog
        from students.models import Student
        StaffHourSwapRequest.objects.all().delete()
        StaffNotification.objects.all().delete()
        AuditLog.objects.all().delete()
        Timetable.objects.all().delete()
        PublishedTimetableVersion.objects.all().delete()
        Subject.objects.all().delete()
        Staff.objects.all().delete()
        Student.objects.all().delete()

        self.staff1 = Staff.objects.create(
            staff_id="STAFF_P1",
            name="Staff One",
            email="staff1@example.com",
            role="Course Incharge",
            is_active=True
        )
        self.staff2 = Staff.objects.create(
            staff_id="STAFF_P2",
            name="Staff Two",
            email="staff2@example.com",
            role="Course Incharge",
            is_active=True
        )
        self.tt_incharge = Staff.objects.create(
            staff_id="TT_IC1",
            name="Timetable Incharge",
            email="ttic@example.com",
            role="Course Incharge",
            is_timetable_incharge=True,
            is_active=True
        )
        self.student = Student.objects.create(
            roll_number="2338010099",
            student_name="Test Student Sem6",
            current_semester=6,
            program_level="UG"
        )

        self.sub1 = Subject.objects.create(
            name="Cloud Computing",
            code="22IT601",
            semester=6,
            subject_type="Theory",
            staff=self.staff1
        )
        self.sub2 = Subject.objects.create(
            name="Compiler Design",
            code="22IT602",
            semester=6,
            subject_type="Theory",
            staff=self.staff2
        )
        self.sub_sem4 = Subject.objects.create(
            name="Operating Systems",
            code="22IT401",
            semester=4,
            subject_type="Theory",
            staff=self.staff2
        )

        self.ver = PublishedTimetableVersion.objects.create(
            academic_year="2026-2027",
            semester=6,
            version_name="v1.0",
            is_active=True
        )

        # Staff 1 has Mon P1 for 6th sem; Staff 2 has Tue P3 for 6th sem
        self.tt_mon_p1 = Timetable.objects.create(
            academic_year="2026-2027",
            semester=6,
            day="Monday",
            period=1,
            batch="All",
            subject=self.sub1,
            staff=self.staff1,
            version=self.ver,
            is_published=True
        )
        self.tt_tue_p3 = Timetable.objects.create(
            academic_year="2026-2027",
            semester=6,
            day="Tuesday",
            period=3,
            batch="All",
            subject=self.sub2,
            staff=self.staff2,
            version=self.ver,
            is_published=True
        )
        self.tt_sem4 = Timetable.objects.create(
            academic_year="2026-2027",
            semester=4,
            day="Wednesday",
            period=2,
            batch="All",
            subject=self.sub_sem4,
            staff=self.staff2,
            is_published=True
        )

    def _login_staff(self, staff_obj):
        session = self.client.session
        session['staff_id'] = staff_obj.staff_id
        session.save()

    def test_permanent_swap_full_flow_updates_all_timetables_and_notifies_tt_incharge(self):
        from staffs.models import StaffHourSwapRequest, StaffNotification, AuditLog

        # 1. Staff 1 proposes permanent swap: Mon P1 (Sub1) <-> Staff 2's Tue P3 (Sub2)
        self._login_staff(self.staff1)
        resp = self.client.post(reverse('staffs:manage_hour_swaps'), {
            'action': 'request_permanent_swap',
            'requester_timetable_id': self.tt_mon_p1.id,
            'target_staff_id': self.staff2.staff_id,
            'target_timetable_id': self.tt_tue_p3.id,
            'reason': 'Long travel on Monday mornings',
        })
        self.assertEqual(resp.status_code, 302)

        swap_req = StaffHourSwapRequest.objects.get(swap_type='permanent', requester=self.staff1)
        self.assertEqual(swap_req.status, 'Pending')
        self.assertEqual(swap_req.requester_day, 'Monday')
        self.assertEqual(swap_req.requester_period, 1)
        self.assertEqual(swap_req.target_day, 'Tuesday')
        self.assertEqual(swap_req.target_period, 3)
        self.assertEqual(swap_req.semester, 6)

        # Staff 2 received notification for incoming request
        self.assertTrue(
            StaffNotification.objects.filter(
                staff=self.staff2,
                notification_type='permanent_swap'
            ).exists()
        )

        # 2. Staff 2 accepts permanent swap
        self._login_staff(self.staff2)
        incoming_resp = self.client.get(reverse('staffs:incoming_hour_swaps'))
        self.assertEqual(incoming_resp.status_code, 200)
        self.assertIn("Permanent Timetable Swap", incoming_resp.content.decode())

        accept_resp = self.client.post(reverse('staffs:incoming_hour_swaps'), {
            'action': 'accept',
            'swap_id': swap_req.id,
        })
        self.assertRedirects(accept_resp, reverse('staffs:incoming_hour_swaps'))

        swap_req.refresh_from_db()
        self.assertEqual(swap_req.status, 'Approved')

        # 3. Verify Timetable rows are permanently swapped:
        # Mon P1 now belongs to Staff 2 (Sub2); Tue P3 now belongs to Staff 1 (Sub1)
        self.tt_mon_p1.refresh_from_db()
        self.tt_tue_p3.refresh_from_db()
        self.assertEqual(self.tt_mon_p1.staff, self.staff2)
        self.assertEqual(self.tt_mon_p1.subject, self.sub2)
        self.assertEqual(self.tt_tue_p3.staff, self.staff1)
        self.assertEqual(self.tt_tue_p3.subject, self.sub1)

        # 4. Verify new PublishedTimetableVersion snapshot archived
        active_ver = PublishedTimetableVersion.objects.filter(semester=6, is_active=True).first()
        self.assertIsNotNone(active_ver)
        self.assertIn("Permanent Swap", active_ver.version_name)
        self.assertIn("22IT602", active_ver.timetable_data_json)

        # 5. Verify Staff 1 & Staff 2 My Timetable reflects swapped days/periods
        self._login_staff(self.staff1)
        my_tt_1 = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(my_tt_1.status_code, 200)
        rows_1 = dict(my_tt_1.context['timetable_rows'])
        self.assertIsNone(rows_1['Monday'][0])
        self.assertIsNotNone(rows_1['Tuesday'][2])
        self.assertEqual(rows_1['Tuesday'][2].subject.code, '22IT601')

        self._login_staff(self.staff2)
        my_tt_2 = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(my_tt_2.status_code, 200)
        rows_2 = dict(my_tt_2.context['timetable_rows'])
        self.assertIsNone(rows_2['Tuesday'][2])
        self.assertIsNotNone(rows_2['Monday'][0])
        self.assertEqual(rows_2['Monday'][0].subject.code, '22IT602')

        # 6. Verify Master Timetable & Student Class Timetable reflect swapped slots
        master_resp = self.client.get(reverse('staffs:timetable') + '?semester=6&academic_year=2026-2027')
        self.assertEqual(master_resp.status_code, 200)
        master_rows = dict(master_resp.context['timetable_rows'])
        self.assertEqual(master_rows['Monday'][0].subject.code, '22IT602')
        self.assertEqual(master_rows['Monday'][0].staff, self.staff2)
        self.assertEqual(master_rows['Tuesday'][2].subject.code, '22IT601')
        self.assertEqual(master_rows['Tuesday'][2].staff, self.staff1)

        std_session = self.client.session
        std_session['student_roll_number'] = self.student.roll_number
        std_session.save()
        std_tt = self.client.get(reverse('class_timetable'))
        self.assertEqual(std_tt.status_code, 200)
        std_html = std_tt.content.decode()
        self.assertIn('22IT602', std_html)
        self.assertIn('Staff Two', std_html)

        # 7. Verify notifications sent to BOTH requester and Timetable Incharge + AuditLog created
        self.assertTrue(
            StaffNotification.objects.filter(
                staff=self.staff1,
                notification_type='permanent_swap',
                title__icontains='Accepted'
            ).exists()
        )
        tt_notif = StaffNotification.objects.filter(
            staff=self.tt_incharge,
            notification_type='permanent_swap'
        ).first()
        self.assertIsNotNone(tt_notif)
        self.assertIn('Sem 6', tt_notif.title)
        self.assertIn('/staffs/hod/published-timetables/', tt_notif.url)
        self.assertTrue(AuditLog.objects.filter(action='PERMANENT_HOUR_SWAP').exists())

    def test_permanent_swap_rejects_different_semester_and_clashes(self):
        from staffs.models import StaffHourSwapRequest

        self._login_staff(self.staff1)

        # Different semester (Sem 6 vs Sem 4) should be rejected
        self.client.post(reverse('staffs:manage_hour_swaps'), {
            'action': 'request_permanent_swap',
            'requester_timetable_id': self.tt_mon_p1.id,
            'target_staff_id': self.staff2.staff_id,
            'target_timetable_id': self.tt_sem4.id,
        })
        self.assertEqual(StaffHourSwapRequest.objects.filter(swap_type='permanent').count(), 0)

        # Add a Sem 4 class for Staff 1 on Tuesday P3 -> clash when trying to swap Mon P1 with Staff 2's Tue P3
        sub_conflict = Subject.objects.create(
            name="Algorithms",
            code="22IT402",
            semester=4,
            subject_type="Theory",
            staff=self.staff1
        )
        Timetable.objects.create(
            academic_year="2026-2027",
            semester=4,
            day="Tuesday",
            period=3,
            batch="All",
            subject=sub_conflict,
            staff=self.staff1,
        )
        self.client.post(reverse('staffs:manage_hour_swaps'), {
            'action': 'request_permanent_swap',
            'requester_timetable_id': self.tt_mon_p1.id,
            'target_staff_id': self.staff2.staff_id,
            'target_timetable_id': self.tt_tue_p3.id,
        })
        self.assertEqual(StaffHourSwapRequest.objects.filter(swap_type='permanent').count(), 0)

    def test_permanent_swap_reject_keeps_timetable_unchanged(self):
        from staffs.models import StaffHourSwapRequest, StaffNotification

        self._login_staff(self.staff1)
        self.client.post(reverse('staffs:manage_hour_swaps'), {
            'action': 'request_permanent_swap',
            'requester_timetable_id': self.tt_mon_p1.id,
            'target_staff_id': self.staff2.staff_id,
            'target_timetable_id': self.tt_tue_p3.id,
        })
        swap_req = StaffHourSwapRequest.objects.get(swap_type='permanent')

        self._login_staff(self.staff2)
        self.client.post(reverse('staffs:incoming_hour_swaps'), {
            'action': 'reject',
            'swap_id': swap_req.id,
            'rejection_reason': 'Cannot attend Monday first hour',
        })

        swap_req.refresh_from_db()
        self.assertEqual(swap_req.status, 'Rejected')
        self.tt_mon_p1.refresh_from_db()
        self.tt_tue_p3.refresh_from_db()
        self.assertEqual(self.tt_mon_p1.staff, self.staff1)
        self.assertEqual(self.tt_tue_p3.staff, self.staff2)
        self.assertFalse(
            StaffNotification.objects.filter(staff=self.tt_incharge, notification_type='permanent_swap').exists()
        )


class DynamicSportsTeamTestCase(TestCase):
    def setUp(self):
        from students.models import Student, PersonalInfo, SportsTeam, SportsTeamAllocation
        SportsTeamAllocation.objects.all().delete()
        SportsTeam.objects.all().delete()
        PersonalInfo.objects.all().delete()
        Student.objects.all().delete()
        Staff.objects.all().delete()

        self.hod = Staff.objects.create(
            staff_id="HOD_SP1",
            name="HOD Sports",
            email="hod_sports@example.com",
            role="HOD",
            is_active=True
        )
        self.staff_member = Staff.objects.create(
            staff_id="STF_SP1",
            name="Faculty Sports",
            email="stf_sports@example.com",
            role="Course Incharge",
            is_active=True
        )

        # Create 5 eligible UG students
        self.students = []
        for i in range(1, 6):
            st = Student.objects.create(
                roll_number=f"233801500{i}",
                student_name=f"UG Player {i}",
                current_semester=4,
                program_level="UG",
                is_password_changed=True,
                is_profile_complete=True,
            )
            PersonalInfo.objects.create(
                student=st,
                gender="Male" if i % 2 == 1 else "Female"
            )
            self.students.append(st)

    def _login_hod(self):
        session = self.client.session
        session['staff_id'] = self.hod.staff_id
        session.save()

    @staticmethod
    def _make_png_bytes():
        from io import BytesIO
        from PIL import Image
        buf = BytesIO()
        img = Image.new('RGBA', (32, 32), (220, 38, 38, 255))
        img.save(buf, format='PNG')
        return buf.getvalue()

    def test_hod_rename_team_upload_logo_and_reflects_everywhere(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from students.models import SportsTeam, SportsTeamAllocation
        import openpyxl
        from io import BytesIO

        self._login_hod()

        # 1. GET initializes the 4 default teams
        resp = self.client.get(reverse('staffs:hod_sports_teams') + '?academic_year=2025-2026')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(SportsTeam.objects.count(), 4)

        team_a = SportsTeam.objects.get(code='Team A')
        logo_file = SimpleUploadedFile('hawks_logo.png', self._make_png_bytes(), content_type='image/png')

        # 2. Rename Team A and upload logo
        upd_resp = self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'update_team',
            'academic_year': '2025-2026',
            'team_id': team_a.id,
            'name': 'Crimson Hawks',
            'color_hex': '#b91c1c',
            'is_active': 'on',
            'logo': logo_file,
        })
        self.assertEqual(upd_resp.status_code, 302)

        team_a.refresh_from_db()
        self.assertEqual(team_a.name, 'Crimson Hawks')
        self.assertEqual(team_a.color_hex, '#b91c1c')
        self.assertTrue(bool(team_a.logo))

        # 3. Assign student 0 to Team A
        SportsTeamAllocation.objects.create(
            student=self.students[0],
            academic_year='2025-2026',
            sports_team='Team A'
        )

        # 4. Verify HOD console shows new name & logo
        hod_page = self.client.get(reverse('staffs:hod_sports_teams') + '?academic_year=2025-2026')
        self.assertContains(hod_page, 'Crimson Hawks')
        self.assertContains(hod_page, team_a.logo.url)

        # 5. Verify Excel export uses renamed team name
        exp_resp = self.client.get(reverse('staffs:export_sports_teams') + '?academic_year=2025-2026&team=Team%20A')
        self.assertEqual(exp_resp.status_code, 200)
        wb = openpyxl.load_workbook(BytesIO(exp_resp.content))
        ws = wb.active
        team_values = [ws.cell(row=r, column=7).value for r in range(2, ws.max_row + 1)]
        self.assertEqual(team_values, ['Crimson Hawks'])

        # 6. Verify Staff Student Detail page reflects name & logo
        detail_resp = self.client.get(reverse('staffs:student_detail', args=[self.students[0].roll_number]))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, 'Crimson Hawks')
        self.assertContains(detail_resp, team_a.logo.url)

        # 7. Verify Student Dashboard & Profile reflect name & logo
        std_session = self.client.session
        std_session['student_roll_number'] = self.students[0].roll_number
        std_session.save()

        dash_resp = self.client.get(reverse('student_dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertContains(dash_resp, 'Crimson Hawks')
        self.assertContains(dash_resp, team_a.logo.url)

        prof_resp = self.client.get(reverse('student_profile'))
        self.assertEqual(prof_resp.status_code, 200)
        self.assertContains(prof_resp, 'Crimson Hawks')
        self.assertContains(prof_resp, team_a.logo.url)

    def test_hod_add_and_delete_dynamic_team_and_auto_assign(self):
        from students.models import SportsTeam, SportsTeamAllocation

        self._login_hod()
        SportsTeam.ensure_defaults()

        # 1. Create a 5th team
        self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'create_team',
            'academic_year': '2025-2026',
            'name': 'Phoenix Warriors',
            'color_hex': '#7c3aed',
        })
        self.assertEqual(SportsTeam.objects.count(), 5)
        team_e = SportsTeam.objects.get(name='Phoenix Warriors')
        self.assertEqual(team_e.code, 'Team E')

        # 2. Auto-assign distributes across all 5 active teams
        self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'auto_assign',
            'academic_year': '2025-2026',
        })
        self.assertEqual(SportsTeamAllocation.objects.filter(academic_year='2025-2026').count(), 5)

        # 3. Attempting to delete an allocated team is blocked
        self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'delete_team',
            'academic_year': '2025-2026',
            'team_id': team_e.id,
        })
        if SportsTeamAllocation.objects.filter(sports_team=team_e.code).exists():
            self.assertTrue(SportsTeam.objects.filter(id=team_e.id).exists())

        # 4. Clear teams and delete Team E succeeds
        self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'clear_teams',
            'academic_year': '2025-2026',
        })
        self.client.post(reverse('staffs:hod_sports_teams'), {
            'action': 'delete_team',
            'academic_year': '2025-2026',
            'team_id': team_e.id,
        })
        self.assertFalse(SportsTeam.objects.filter(id=team_e.id).exists())


class StaffLeaveHourSwapAdvisoryTestCase(TestCase):
    def setUp(self):
        import datetime
        from staffs.models import StaffHourSwapRequest, StaffLeaveRequest, StaffNotification
        StaffHourSwapRequest.objects.all().delete()
        StaffLeaveRequest.objects.all().delete()
        StaffNotification.objects.all().delete()
        Timetable.objects.all().delete()
        Subject.objects.all().delete()
        Staff.objects.all().delete()

        self.hod = Staff.objects.create(
            staff_id="HOD_LV1",
            name="HOD Leave",
            email="hod_lv@example.com",
            role="HOD",
            is_active=True
        )
        self.staff1 = Staff.objects.create(
            staff_id="STF_LV1",
            name="Faculty One",
            email="stf_lv1@example.com",
            role="Course Incharge",
            is_active=True
        )
        self.staff2 = Staff.objects.create(
            staff_id="STF_LV2",
            name="Faculty Two",
            email="stf_lv2@example.com",
            role="Course Incharge",
            is_active=True
        )

        self.sub1 = Subject.objects.create(
            name="Distributed Systems",
            code="22IT603",
            semester=6,
            subject_type="Theory",
            staff=self.staff1
        )
        self.sub2 = Subject.objects.create(
            name="Machine Learning",
            code="22IT604",
            semester=6,
            subject_type="Theory",
            staff=self.staff2
        )

        # Pick next Monday from today
        today = datetime.date.today()
        days_ahead = (0 - today.weekday()) % 7
        if days_ahead == 0:
            days_ahead = 7
        self.next_monday = today + datetime.timedelta(days=days_ahead)

        Timetable.objects.create(
            academic_year="2026-2027",
            semester=6,
            day="Monday",
            period=1,
            batch="All",
            subject=self.sub1,
            staff=self.staff1,
            is_published=True
        )
        Timetable.objects.create(
            academic_year="2026-2027",
            semester=6,
            day="Tuesday",
            period=2,
            batch="All",
            subject=self.sub2,
            staff=self.staff2,
            is_published=True
        )

    def _login(self, staff_obj):
        session = self.client.session
        session['staff_id'] = staff_obj.staff_id
        session.save()

    def test_leave_coverage_endpoint_and_non_mandatory_submission(self):
        from staffs.models import StaffHourSwapRequest, StaffLeaveRequest, StaffNotification

        self._login(self.staff1)
        mon_str = self.next_monday.strftime('%Y-%m-%d')

        # 1. Before swap: coverage endpoint reports 1 uncovered class
        cov_resp = self.client.get(reverse('staffs:check_leave_coverage') + f'?start_date={mon_str}&end_date={mon_str}')
        self.assertEqual(cov_resp.status_code, 200)
        cov_data = cov_resp.json()
        self.assertEqual(cov_data['total_classes'], 1)
        self.assertEqual(cov_data['uncovered_count'], 1)
        self.assertEqual(cov_data['slots'][0]['status'], 'uncovered')
        self.assertEqual(cov_data['first_uncovered_date'], mon_str)

        # 2. Submitting leave WITHOUT swap still succeeds (not mandatory)
        leave_resp = self.client.post(reverse('staffs:staff_apply_leave'), {
            'leave_type': 'CL',
            'start_date': mon_str,
            'end_date': mon_str,
            'reason': 'Personal work',
        })
        self.assertRedirects(leave_resp, reverse('staffs:staff_leave_history'))
        self.assertEqual(StaffLeaveRequest.objects.filter(staff=self.staff1).count(), 1)

        # HOD notified with uncovered reminder & sees it on HOD leave dashboard
        hod_notif = StaffNotification.objects.filter(staff=self.hod, notification_type='leave').first()
        self.assertIsNotNone(hod_notif)
        self.assertIn('no HR swap yet', hod_notif.message)

        self._login(self.hod)
        hod_dash = self.client.get(reverse('staffs:hod_leave_dashboard'))
        self.assertEqual(hod_dash.status_code, 200)
        self.assertContains(hod_dash, '1 of 1 class(es) have no HR swap yet')

        # 3. Once staff arranges an HR swap, live coverage updates for both staff and HOD
        StaffHourSwapRequest.objects.create(
            swap_type='temporary',
            requester=self.staff1,
            target_staff=self.staff2,
            requester_date=self.next_monday,
            requester_day='Monday',
            requester_period=1,
            requester_subject=self.sub1,
            target_date=self.next_monday + __import__('datetime').timedelta(days=1),
            target_day='Tuesday',
            target_period=2,
            target_subject=self.sub2,
            status='Approved'
        )

        self._login(self.staff1)
        cov_after = self.client.get(reverse('staffs:check_leave_coverage') + f'?start_date={mon_str}&end_date={mon_str}').json()
        self.assertEqual(cov_after['uncovered_count'], 0)
        self.assertEqual(cov_after['covered_count'], 1)
        self.assertEqual(cov_after['slots'][0]['status'], 'swap_approved')

        self._login(self.hod)
        hod_dash_after = self.client.get(reverse('staffs:hod_leave_dashboard'))
        self.assertContains(hod_dash_after, 'All 1 class(es) covered')


class NPTELCertificateTestCase(TestCase):
    def setUp(self):
        import tempfile
        from django.test import override_settings
        from staffs.models import StaffNPTELCertificate
        from students.models import Student, StudentNPTELCertificate

        self._temp_media = tempfile.TemporaryDirectory()
        self._media_override = override_settings(MEDIA_ROOT=self._temp_media.name)
        self._media_override.enable()

        StaffNPTELCertificate.objects.all().delete()
        StudentNPTELCertificate.objects.all().delete()
        Student.objects.all().delete()
        Staff.objects.all().delete()

        self.staff = Staff.objects.create(
            staff_id="STF_NPT1",
            name="NPTEL Faculty",
            email="stf_nptel@example.com",
            role="Course Incharge",
            is_active=True
        )
        self.student = Student.objects.create(
            roll_number="2026NPT01",
            student_name="NPTEL Student",
            student_email="stud_nptel@example.com",
            current_semester=6,
            is_profile_complete=True
        )
        self.pdf_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF"

    def tearDown(self):
        self._media_override.disable()
        self._temp_media.cleanup()

    def _login_staff(self):
        session = self.client.session
        session['staff_id'] = self.staff.staff_id
        session['staff_name'] = self.staff.name
        session['staff_role'] = self.staff.role
        session.save()

    def _login_student(self):
        session = self.client.session
        session['student_roll_number'] = self.student.roll_number
        session['student_name'] = self.student.student_name
        session.save()

    def test_staff_nptel_add_edit_view_delete(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from staffs.models import StaffNPTELCertificate

        self._login_staff()

        # Invalid mark > 100 rejected
        bad_file = SimpleUploadedFile("bad.pdf", self.pdf_bytes, content_type="application/pdf")
        bad_resp = self.client.post(reverse('staffs:portfolio_add_nptel'), {
            'course_name': 'Cloud Computing',
            'mark': '120',
            'certificate_file': bad_file,
        })
        self.assertEqual(bad_resp.status_code, 200)
        self.assertEqual(StaffNPTELCertificate.objects.count(), 0)

        # Invalid extension rejected
        bad_ext = SimpleUploadedFile("virus.exe", b"MZ", content_type="application/octet-stream")
        ext_resp = self.client.post(reverse('staffs:portfolio_add_nptel'), {
            'course_name': 'Cloud Computing',
            'mark': '88',
            'certificate_file': bad_ext,
        })
        self.assertEqual(ext_resp.status_code, 200)
        self.assertEqual(StaffNPTELCertificate.objects.count(), 0)

        # Valid certificate creation
        good_file = SimpleUploadedFile("cloud_cert.pdf", self.pdf_bytes, content_type="application/pdf")
        add_resp = self.client.post(reverse('staffs:portfolio_add_nptel'), {
            'course_name': 'Cloud Computing',
            'mark': '88.50',
            'certificate_file': good_file,
        })
        self.assertRedirects(add_resp, reverse('staffs:staff_portfolio'))
        cert = StaffNPTELCertificate.objects.get(staff=self.staff)
        self.assertEqual(cert.course_name, 'Cloud Computing')
        self.assertEqual(str(cert.mark), '88.50')

        # Edit name & mark without re-uploading file
        edit_resp = self.client.post(reverse('staffs:portfolio_edit_nptel', kwargs={'pk': cert.pk}), {
            'course_name': 'Cloud Computing Elite',
            'mark': '91.00',
        })
        self.assertRedirects(edit_resp, reverse('staffs:staff_portfolio'))
        cert.refresh_from_db()
        self.assertEqual(cert.course_name, 'Cloud Computing Elite')
        self.assertEqual(str(cert.mark), '91.00')
        self.assertTrue(bool(cert.certificate_file))

        # Visible in staff portfolio & staff profile
        portfolio_resp = self.client.get(reverse('staffs:staff_portfolio'))
        self.assertEqual(portfolio_resp.status_code, 200)
        self.assertContains(portfolio_resp, 'Cloud Computing Elite')
        self.assertContains(portfolio_resp, '91.00%')

        profile_resp = self.client.get(reverse('staffs:staff_profile'))
        self.assertEqual(profile_resp.status_code, 200)
        self.assertContains(profile_resp, 'Cloud Computing Elite')

        # Delete entry
        del_resp = self.client.get(reverse('staffs:portfolio_delete_entry', kwargs={'model_name': 'nptel', 'pk': cert.pk}))
        self.assertRedirects(del_resp, reverse('staffs:staff_portfolio'))
        self.assertEqual(StaffNPTELCertificate.objects.count(), 0)

    def test_student_nptel_add_view_delete(self):
        import json
        from django.core.files.uploadedfile import SimpleUploadedFile
        from students.models import StudentNPTELCertificate

        self._login_student()

        # Invalid mark > 100
        res_bad_mark = self.client.post(reverse('add_nptel_api'), {
            'course_name': 'Programming in Java',
            'mark': '105',
            'certificate_file': SimpleUploadedFile("java.pdf", self.pdf_bytes, content_type="application/pdf"),
        })
        self.assertEqual(res_bad_mark.status_code, 400)
        self.assertFalse(res_bad_mark.json()['success'])

        # Missing file
        res_no_file = self.client.post(reverse('add_nptel_api'), {
            'course_name': 'Programming in Java',
            'mark': '82.5',
        })
        self.assertEqual(res_no_file.status_code, 400)
        self.assertFalse(res_no_file.json()['success'])

        # Valid upload
        res_ok = self.client.post(reverse('add_nptel_api'), {
            'course_name': 'Programming in Java',
            'mark': '82.50',
            'certificate_file': SimpleUploadedFile("java.pdf", self.pdf_bytes, content_type="application/pdf"),
        })
        self.assertEqual(res_ok.status_code, 200)
        payload = res_ok.json()
        self.assertTrue(payload['success'])
        self.assertEqual(payload['course_name'], 'Programming in Java')
        self.assertEqual(payload['mark'], '82.50')

        cert = StudentNPTELCertificate.objects.get(student=self.student)
        self.assertEqual(cert.course_name, 'Programming in Java')

        # Visible in studedit, stddash, and student_profile
        edit_page = self.client.get(reverse('student_editprofile'))
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, 'Programming in Java')

        dash_page = self.client.get(reverse('student_dashboard'))
        self.assertEqual(dash_page.status_code, 200)
        self.assertContains(dash_page, 'Programming in Java')

        prof_page = self.client.get(reverse('student_profile'))
        self.assertEqual(prof_page.status_code, 200)
        self.assertContains(prof_page, 'Programming in Java')

        # Visible to staff on student detail page
        self._login_staff()
        stud_detail_page = self.client.get(reverse('staffs:student_detail', kwargs={'roll_number': self.student.roll_number}))
        self.assertEqual(stud_detail_page.status_code, 200)
        self.assertContains(stud_detail_page, 'Programming in Java')
        self.assertContains(stud_detail_page, '82.50%')

        # Student deletes certificate
        self._login_student()
        del_res = self.client.post(
            reverse('delete_nptel_api'),
            data=json.dumps({'nptel_id': cert.id}),
            content_type='application/json',
        )
        self.assertEqual(del_res.status_code, 200)
        self.assertTrue(del_res.json()['success'])
        self.assertEqual(StudentNPTELCertificate.objects.count(), 0)


class TimetableDatesAndDisableSemesterTestCase(TestCase):
    def setUp(self):
        import datetime
        from django.contrib.auth.hashers import make_password
        from students.models import Student
        from staffs.models import Staff, Subject, Timetable, PublishedTimetableVersion, SemesterSetting

        Timetable.objects.all().delete()
        PublishedTimetableVersion.objects.all().delete()
        SemesterSetting.objects.all().delete()
        Subject.objects.all().delete()
        Student.objects.all().delete()
        Staff.objects.all().delete()

        self.hod = Staff.objects.create(
            staff_id="TT_HOD_01",
            name="HOD Admin",
            email="tt_hod@example.com",
            password=make_password("pass123"),
            role="HOD",
            is_active=True,
            is_profile_complete=True,
        )
        self.staff1 = Staff.objects.create(
            staff_id="TT_STAFF_01",
            name="Faculty Alpha",
            email="tt_s1@example.com",
            password=make_password("pass123"),
            role="Course Incharge",
            is_active=True,
            is_profile_complete=True,
        )
        self.staff2 = Staff.objects.create(
            staff_id="TT_STAFF_02",
            name="Faculty Beta",
            email="tt_s2@example.com",
            password=make_password("pass123"),
            role="Course Incharge",
            is_active=True,
            is_profile_complete=True,
        )
        self.student_sem5 = Student.objects.create(
            roll_number="23TT501",
            student_name="Sem Five Student",
            student_email="sem5@example.com",
            program_level="UG",
            current_semester=5,
            lab_batch="A",
            is_profile_complete=True,
        )
        self.student_sem3 = Student.objects.create(
            roll_number="24TT301",
            student_name="Sem Three Student",
            student_email="sem3@example.com",
            program_level="UG",
            current_semester=3,
            lab_batch="A",
            is_profile_complete=True,
        )
        self.subj_sem5 = Subject.objects.create(
            code="CS501",
            name="Compiler Design",
            semester=5,
            subject_type="Theory",
            credits=4,
            staff=self.staff1,
        )
        self.subj_sem5_b = Subject.objects.create(
            code="CS502",
            name="Computer Networks",
            semester=5,
            subject_type="Theory",
            credits=4,
            staff=self.staff2,
        )
        self.lab_a = Subject.objects.create(
            code="CS511",
            name="Compiler Lab",
            semester=5,
            subject_type="Lab",
            credits=2,
            staff=self.staff1,
        )
        self.lab_b = Subject.objects.create(
            code="CS512",
            name="Networks Lab",
            semester=5,
            subject_type="Lab",
            credits=2,
            staff=self.staff2,
        )
        self.subj_sem3 = Subject.objects.create(
            code="CS301",
            name="Data Structures",
            semester=3,
            subject_type="Theory",
            credits=4,
            staff=self.staff1,
        )
        self.today = datetime.date.today()

    def _login_staff(self, staff_obj):
        self.client.logout()
        session = self.client.session
        session['staff_id'] = staff_obj.staff_id
        session.save()

    def _login_student(self, student_obj):
        self.client.logout()
        session = self.client.session
        session['student_roll_number'] = student_obj.roll_number
        session.save()

    def test_effect_dates_validation_and_persistence_across_edits(self):
        import datetime
        from staffs.models import Timetable, PublishedTimetableVersion, SemesterSetting

        self._login_staff(self.hod)
        base_url = reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=5'

        # 1. Invalid date range (from_date > to_date) must be rejected
        bad_resp = self.client.post(base_url, {
            'action': 'set_effect_dates',
            'from_date': '2026-12-31',
            'to_date': '2026-08-01',
        })
        self.assertEqual(bad_resp.status_code, 302)
        self.assertFalse(SemesterSetting.objects.filter(semester=5, from_date=datetime.date(2026, 12, 31)).exists())

        # 2. Valid dates saved BEFORE any Timetable slots exist must persist in SemesterSetting
        from_d = (self.today - datetime.timedelta(days=10)).strftime('%Y-%m-%d')
        to_d = (self.today + datetime.timedelta(days=60)).strftime('%Y-%m-%d')
        ok_resp = self.client.post(base_url, {
            'action': 'set_effect_dates',
            'from_date': from_d,
            'to_date': to_d,
        })
        self.assertEqual(ok_resp.status_code, 302)
        setting = SemesterSetting.objects.get(semester=5)
        self.assertEqual(setting.from_date.strftime('%Y-%m-%d'), from_d)
        self.assertEqual(setting.to_date.strftime('%Y-%m-%d'), to_d)

        # 3. Create slots via edit_timetable (including split-batch lab + snapshot) -> inherits dates!
        edit_resp = self.client.post(reverse('staffs:edit_timetable', args=[5]), {
            'academic_year': '2026-2027',
            'current_batch': 'All',
            'subject_Monday_1': str(self.subj_sem5.id),
            'subject_Tuesday_1': 'LAB_SESSION',
            'lab_a_Tuesday_1': str(self.lab_a.id),
            'lab_b_Tuesday_1': str(self.lab_b.id),
            'create_snapshot': 'true',
            'version_label': 'v1-Initial',
        })
        self.assertEqual(edit_resp.status_code, 302)

        mon_slot = Timetable.objects.get(academic_year='2026-2027', semester=5, day='Monday', period=1)
        self.assertEqual(mon_slot.from_date.strftime('%Y-%m-%d'), from_d)
        self.assertEqual(mon_slot.to_date.strftime('%Y-%m-%d'), to_d)

        ver = PublishedTimetableVersion.objects.filter(academic_year='2026-2027', semester=5, is_active=True).first()
        self.assertIsNotNone(ver)
        self.assertEqual(ver.version_name, 'v1-Initial')
        self.assertEqual(ver.from_date.strftime('%Y-%m-%d'), from_d)
        self.assertEqual(ver.to_date.strftime('%Y-%m-%d'), to_d)

        # 4. Opening Tab 2 Editor must select LAB_SESSION (not 'BATCHED'/vacant) for split-batch lab
        tab2_resp = self.client.get(base_url + '&tab=edit')
        self.assertEqual(tab2_resp.status_code, 200)
        edit_rows = dict(tab2_resp.context['edit_timetable_rows'])
        tue_p1 = edit_rows['Tuesday'][0]
        self.assertTrue(getattr(tue_p1, 'is_batch', False))
        self.assertEqual(tue_p1.subject.id, 'LAB_SESSION')

        # 5. Unpublishing and re-editing must keep new slots unpublished (is_published=False)
        self.client.get(reverse('staffs:toggle_publish_timetable', args=[5]) + '?academic_year=2026-2027')
        self.assertFalse(Timetable.objects.filter(semester=5, is_published=True).exists())

        self.client.post(reverse('staffs:edit_timetable', args=[5]), {
            'academic_year': '2026-2027',
            'current_batch': 'All',
            'subject_Monday_1': str(self.subj_sem5.id),
            'subject_Wednesday_2': str(self.subj_sem5_b.id),
        })
        wed_slot = Timetable.objects.get(academic_year='2026-2027', semester=5, day='Wednesday', period=2)
        self.assertFalse(wed_slot.is_published)
        self.assertEqual(wed_slot.from_date.strftime('%Y-%m-%d'), from_d)

    def test_from_to_dates_enforcement_staff_and_student(self):
        import datetime
        from staffs.models import Timetable

        # Expired timetable (ended 5 days ago) in Sem 5; Active timetable in Sem 3
        Timetable.objects.create(
            academic_year='2026-2027',
            semester=5,
            day='Monday',
            period=1,
            batch='All',
            subject=self.subj_sem5,
            staff=self.staff1,
            is_published=True,
            from_date=self.today - datetime.timedelta(days=40),
            to_date=self.today - datetime.timedelta(days=5),
        )
        Timetable.objects.create(
            academic_year='2026-2027',
            semester=3,
            day='Tuesday',
            period=2,
            batch='All',
            subject=self.subj_sem3,
            staff=self.staff1,
            is_published=True,
            from_date=self.today - datetime.timedelta(days=5),
            to_date=self.today + datetime.timedelta(days=30),
        )

        # Student in Sem 5 should NOT see expired timetable
        self._login_student(self.student_sem5)
        s5_resp = self.client.get(reverse('class_timetable'))
        self.assertEqual(s5_resp.status_code, 200)
        self.assertNotContains(s5_resp, 'CS501')

        # Student in Sem 3 SHOULD see active timetable
        self._login_student(self.student_sem3)
        s3_resp = self.client.get(reverse('class_timetable'))
        self.assertEqual(s3_resp.status_code, 200)
        self.assertContains(s3_resp, 'CS301')

        # Staff My Timetable should only show active Sem 3, not expired Sem 5
        self._login_staff(self.staff1)
        my_resp = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(my_resp.status_code, 200)
        self.assertNotContains(my_resp, 'CS501')
        self.assertContains(my_resp, 'CS301')

        # Regular Staff Master Timetable view should not show expired Sem 5
        tt_resp = self.client.get(reverse('staffs:timetable') + '?semester=5&academic_year=2026-2027')
        self.assertEqual(tt_resp.status_code, 200)
        self.assertNotContains(tt_resp, 'CS501')

        # Expired Sem 5 timetable must have been auto-unpublished in DB
        self.assertFalse(Timetable.objects.filter(semester=5, is_published=True).exists())

        # HOD view shows Expired/Draft status and blocks re-publish until To Date is updated
        self._login_staff(self.hod)
        hod_exp_resp = self.client.get(reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=5')
        self.assertEqual(hod_exp_resp.status_code, 200)
        self.assertTrue(hod_exp_resp.context['semester_is_expired'])
        self.assertFalse(hod_exp_resp.context['semester_is_published'])

        repub_resp = self.client.get(reverse('staffs:toggle_publish_timetable', args=[5]) + '?academic_year=2026-2027', follow=True)
        self.assertContains(repub_resp, 'already passed')
        self.assertFalse(Timetable.objects.filter(semester=5, is_published=True).exists())

    def test_disable_semester_hides_timetable_everywhere(self):
        import datetime
        from staffs.models import Timetable, SemesterSetting

        # Create active published timetables for Sem 5 and Sem 3 across all weekdays
        for day_name in ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']:
            Timetable.objects.create(
                academic_year='2026-2027',
                semester=5,
                day=day_name,
                period=1,
                batch='All',
                subject=self.subj_sem5,
                staff=self.staff1,
                is_published=True,
                from_date=self.today - datetime.timedelta(days=5),
                to_date=self.today + datetime.timedelta(days=30),
            )
            Timetable.objects.create(
                academic_year='2026-2027',
                semester=5,
                day=day_name,
                period=2,
                batch='All',
                subject=self.subj_sem5_b,
                staff=self.staff2,
                is_published=True,
                from_date=self.today - datetime.timedelta(days=5),
                to_date=self.today + datetime.timedelta(days=30),
            )
            Timetable.objects.create(
                academic_year='2026-2027',
                semester=3,
                day=day_name,
                period=3,
                batch='All',
                subject=self.subj_sem3,
                staff=self.staff1,
                is_published=True,
                from_date=self.today - datetime.timedelta(days=5),
                to_date=self.today + datetime.timedelta(days=30),
            )

        # Disable Semester 5 via HOD Timetable Manager
        self._login_staff(self.hod)
        toggle_resp = self.client.post(
            reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=5',
            {'action': 'toggle_semester_status'}
        )
        self.assertEqual(toggle_resp.status_code, 302)
        self.assertFalse(SemesterSetting.is_semester_enabled(5))
        self.assertTrue(SemesterSetting.is_semester_enabled(3))

        # 1. Student Class Timetable (Sem 5) must NOT show CS501 and must show disabled banner
        self._login_student(self.student_sem5)
        stud5_resp = self.client.get(reverse('class_timetable'))
        self.assertEqual(stud5_resp.status_code, 200)
        self.assertTrue(stud5_resp.context['semester_disabled'])
        self.assertNotContains(stud5_resp, 'CS501')

        # Student in Sem 3 still sees CS301
        self._login_student(self.student_sem3)
        stud3_resp = self.client.get(reverse('class_timetable'))
        self.assertEqual(stud3_resp.status_code, 200)
        self.assertFalse(stud3_resp.context['semester_disabled'])
        self.assertContains(stud3_resp, 'CS301')

        # 2. Staff My Timetable & Staff Dashboard must NOT show CS501 (Sem 5), only CS301 (Sem 3)
        self._login_staff(self.staff1)
        my_tt_resp = self.client.get(reverse('staffs:my_timetable'))
        self.assertEqual(my_tt_resp.status_code, 200)
        self.assertNotContains(my_tt_resp, 'CS501')
        self.assertContains(my_tt_resp, 'CS301')

        dash_resp = self.client.get(reverse('staffs:staff_dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertNotContains(dash_resp, 'CS501')

        # 3. Regular Staff Master Timetable view must hide Sem 5
        tt_resp = self.client.get(reverse('staffs:timetable') + '?semester=5&academic_year=2026-2027')
        self.assertEqual(tt_resp.status_code, 200)
        self.assertTrue(tt_resp.context['semester_disabled'])
        self.assertNotIn(5, list(tt_resp.context['semesters']))
        self.assertNotContains(tt_resp, 'CS501')

        # 4. Substitutions & Hour Swaps must NOT expose Sem 5 classes
        # Pick a weekday (Monday)
        days_ahead = (0 - self.today.weekday()) % 7
        mon_date = (self.today + datetime.timedelta(days=days_ahead)).strftime('%Y-%m-%d')
        sub_resp = self.client.get(reverse('staffs:manage_substitutions') + f'?date={mon_date}')
        self.assertEqual(sub_resp.status_code, 200)
        sub_codes = [c['subject'].code for c in sub_resp.context['classes_data']]
        self.assertNotIn('CS501', sub_codes)
        self.assertIn('CS301', sub_codes)

        swap_resp = self.client.get(reverse('staffs:manage_hour_swaps') + f'?date={mon_date}')
        self.assertEqual(swap_resp.status_code, 200)
        self.assertNotContains(swap_resp, 'CS501')
        self.assertNotContains(swap_resp, 'CS502')

        # Permanent swap validation must reject disabled semester
        tt5_a = Timetable.objects.filter(semester=5, day='Monday', period=1).first()
        tt5_b = Timetable.objects.filter(semester=5, day='Monday', period=2).first()
        perm_resp = self.client.post(reverse('staffs:manage_hour_swaps'), {
            'action': 'request_permanent_swap',
            'requester_timetable_id': tt5_a.id,
            'target_staff_id': self.staff2.staff_id,
            'target_timetable_id': tt5_b.id,
        }, follow=True)
        self.assertContains(perm_resp, 'disabled')

        # 5. Live Class Visualisation & Attendance Calendar must exclude disabled Sem 5
        self._login_staff(self.hod)
        live_resp = self.client.get(reverse('staffs:hod_live_class_visualisation') + '?period=1')
        self.assertEqual(live_resp.status_code, 200)
        self.assertNotContains(live_resp, 'CS501')

        cal_resp = self.client.get(reverse('staffs:attendance_calendar', args=[self.subj_sem5.id]) + f'?date={mon_date}')
        self.assertEqual(cal_resp.status_code, 200)
        all_cal_classes = [c for week in cal_resp.context['calendar_rows'] for d in week for c in d['classes']]
        self.assertEqual(len(all_cal_classes), 0)

        # 6. Leave coverage check must ignore disabled Sem 5
        cov_resp = self.client.get(reverse('staffs:check_leave_coverage') + f'?start_date={mon_date}&end_date={mon_date}')
        self.assertEqual(cov_resp.status_code, 200)
        cov_data = cov_resp.json()
        self.assertTrue(all(s['semester'] != 5 for s in cov_data.get('slots', [])))

        # 7. HOD can still see Sem 5 in hod_published_timetables & re-enable it
        hod_resp = self.client.get(reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=5')
        self.assertEqual(hod_resp.status_code, 200)
        self.assertFalse(hod_resp.context['semester_is_enabled'])
        self.assertContains(hod_resp, 'CS501')

        self.client.post(
            reverse('staffs:hod_published_timetables') + '?academic_year=2026-2027&semester=5',
            {'action': 'toggle_semester_status'}
        )
        self.assertTrue(SemesterSetting.is_semester_enabled(5))

        # After re-enabling, student sees CS501 again!
        self._login_student(self.student_sem5)
        stud5_re = self.client.get(reverse('class_timetable'))
        self.assertContains(stud5_re, 'CS501')


class AttendanceArchiveAndHistoricalViewsTest(TestCase):
    def setUp(self):
        from students.models import Student, StudentAttendance
        from staffs.models import Staff, Subject

        self.hod = Staff.objects.create(
            staff_id='HODARCH01',
            name='Dr. Archive HOD',
            email='hod_arch@test.com',
            role='HOD',
            is_profile_complete=True,
        )
        self.hod.set_password('pass123')
        self.hod.save()

        self.class_ic = Staff.objects.create(
            staff_id='CIARCH01',
            name='Prof. Class IC',
            email='ci_arch@test.com',
            role='Class Incharge',
            assigned_semester=5,
            assigned_batch='All',
            is_profile_complete=True,
        )
        self.class_ic.set_password('pass123')
        self.class_ic.save()

        self.course_staff = Staff.objects.create(
            staff_id='CSARCH01',
            name='Prof. Course Teacher',
            email='cs_arch@test.com',
            role='Course Incharge',
            is_profile_complete=True,
        )
        self.course_staff.set_password('pass123')
        self.course_staff.save()

        self.other_staff = Staff.objects.create(
            staff_id='CSARCH02',
            name='Prof. Other Teacher',
            email='other_arch@test.com',
            role='Course Incharge',
            is_profile_complete=True,
        )
        self.other_staff.set_password('pass123')
        self.other_staff.save()

        self.subj1 = Subject.objects.create(
            code='CS5101',
            name='Operating Systems',
            semester=5,
            credits=4,
            subject_type='Theory',
            staff=self.course_staff,
        )
        self.subj2 = Subject.objects.create(
            code='CS5102',
            name='Computer Networks',
            semester=5,
            credits=3,
            subject_type='Theory',
            staff=self.other_staff,
        )
        self.subj_sem6 = Subject.objects.create(
            code='CS6101',
            name='Compiler Design',
            semester=6,
            credits=4,
            subject_type='Theory',
            staff=self.other_staff,
        )

        self.student1 = Student.objects.create(
            roll_number='21CS101',
            student_name='Arun Kumar',
            student_email='arun101@test.com',
            current_semester=5,
            lab_batch='A',
            is_profile_complete=True,
            is_password_changed=True,
        )
        self.student1.set_password('studpass')
        self.student1.save()

        self.student2 = Student.objects.create(
            roll_number='21CS102',
            student_name='Divya S',
            student_email='divya102@test.com',
            current_semester=5,
            lab_batch='B',
            is_profile_complete=True,
            is_password_changed=True,
        )
        self.student2.set_password('studpass')
        self.student2.save()

        # CS5101: 2 Present + 1 OD + 1 Absent + 1 Holiday => 3/4 = 75.0%
        StudentAttendance.objects.create(student=self.student1, subject=self.subj1, date='2026-08-01', status='Present')
        StudentAttendance.objects.create(student=self.student1, subject=self.subj1, date='2026-08-02', status='Present')
        StudentAttendance.objects.create(student=self.student1, subject=self.subj1, date='2026-08-03', status='OD')
        StudentAttendance.objects.create(student=self.student1, subject=self.subj1, date='2026-08-04', status='Absent')
        StudentAttendance.objects.create(student=self.student1, subject=self.subj1, date='2026-08-05', status='Holiday')

        # CS5102: 1 Present + 1 Absent => 1/2 = 50.0%
        StudentAttendance.objects.create(student=self.student1, subject=self.subj2, date='2026-08-01', status='Present')
        StudentAttendance.objects.create(student=self.student1, subject=self.subj2, date='2026-08-02', status='Absent')

        # Student2 CS5101: 4 Present => 100.0%
        StudentAttendance.objects.create(student=self.student2, subject=self.subj1, date='2026-08-01', status='Present')
        StudentAttendance.objects.create(student=self.student2, subject=self.subj1, date='2026-08-02', status='Present')

    def _login_staff(self, staff):
        s = self.client.session
        s.clear()
        s['staff_id'] = staff.staff_id
        s.save()

    def _login_student(self, student):
        s = self.client.session
        s.clear()
        s['student_roll_number'] = student.roll_number
        s.save()

    def test_manual_hod_save_and_historical_views(self):
        from students.models import SemesterAttendanceArchive
        from staffs.models import AuditLog

        # Non-HOD cannot invoke manual save
        self._login_staff(self.course_staff)
        denied = self.client.post(reverse('staffs:hod_save_attendance_records'), {'semester': '5'})
        self.assertRedirects(denied, reverse('staffs:staff_dashboard'))
        self.assertEqual(SemesterAttendanceArchive.objects.count(), 0)

        # HOD manual save stores snapshots cleanly in DB
        self._login_staff(self.hod)
        resp = self.client.post(reverse('staffs:hod_save_attendance_records'), {
            'semester': '5',
            'academic_year': '2026-2027',
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Saved 4 attendance record(s)')
        self.assertTrue(AuditLog.objects.filter(object_type='SemesterAttendanceArchive', actor_id=self.hod.staff_id).exists())

        rec = SemesterAttendanceArchive.objects.get(
            student=self.student1, subject_code='CS5101', semester=5, academic_year='2026-2027'
        )
        self.assertEqual(rec.present_count, 2)
        self.assertEqual(rec.od_count, 1)
        self.assertEqual(rec.attended_count, 3)
        self.assertEqual(rec.absent_count, 1)
        self.assertEqual(rec.holiday_count, 1)
        self.assertEqual(rec.total_classes, 4)
        self.assertEqual(rec.attendance_percentage, 75.0)
        self.assertEqual(rec.archive_source, 'MANUAL_HOD')
        self.assertEqual(len(rec.session_logs), 5)

        # HOD sees all records in historical_attendance
        hod_hist = self.client.get(reverse('staffs:historical_attendance') + '?scope=all')
        self.assertEqual(hod_hist.status_code, 200)
        self.assertContains(hod_hist, 'CS5101')
        self.assertContains(hod_hist, 'CS5102')
        self.assertContains(hod_hist, '21CS101')

        # CSV export works
        csv_resp = self.client.get(reverse('staffs:historical_attendance') + '?scope=all&export=csv')
        self.assertEqual(csv_resp.status_code, 200)
        self.assertEqual(csv_resp['Content-Type'], 'text/csv')
        self.assertIn('CS5101', csv_resp.content.decode())

    def test_promotion_archives_attendance_and_preserves_access_for_all_roles(self):
        from students.models import SemesterAttendanceArchive, StudentGPA

        # Promote student1 & student2 from Sem 5 -> Sem 6
        self._login_staff(self.hod)
        promote_resp = self.client.post(reverse('staffs:manage_semesters') + '?semester=5', {
            'action': 'promote',
            'student_ids': [self.student1.roll_number, self.student2.roll_number],
            'academic_year': '2026-2027',
        })
        self.assertEqual(promote_resp.status_code, 302)

        self.student1.refresh_from_db()
        self.assertEqual(self.student1.current_semester, 6)

        # Verify archive & StudentGPA accuracy (Present+OD, Holiday excluded)
        arch = SemesterAttendanceArchive.objects.get(
            student=self.student1, subject_code='CS5101', semester=5, academic_year='2026-2027'
        )
        self.assertEqual(arch.attendance_percentage, 75.0)
        self.assertEqual(arch.archive_source, 'PROMOTION')

        gpa = StudentGPA.objects.get(student=self.student1, semester=5)
        cs5101_json = next(x for x in gpa.subject_data if x['code'] == 'CS5101')
        self.assertEqual(cs5101_json['attendance_percentage'], 75.0)
        self.assertEqual(cs5101_json['total_classes'], 4)
        self.assertEqual(cs5101_json['attended_classes'], 3)

        # Even if subject is reassigned to someone else later, original course_staff keeps historical access
        self.subj1.staff = self.other_staff
        self.subj1.save()

        # 1. Student sees previous Sem 5 stats even though now in Sem 6
        self._login_student(self.student1)
        stud_resp = self.client.get(reverse('student_attendance'))
        self.assertEqual(stud_resp.status_code, 200)
        self.assertContains(stud_resp, 'Previous &amp; Archived Semester Attendance')
        self.assertContains(stud_resp, 'CS5101')
        self.assertContains(stud_resp, '75.0%')
        self.assertEqual(len(stud_resp.context['previous_semesters_attendance']), 1)

        # 2. Course staff sees previously taken course (CS5101) in Course Summary & drills into students
        self._login_staff(self.course_staff)
        cs_hist = self.client.get(reverse('staffs:historical_attendance') + '?scope=my_courses')
        self.assertEqual(cs_hist.status_code, 200)
        self.assertEqual(cs_hist.context['view_mode'], 'courses')
        self.assertContains(cs_hist, 'CS5101')
        self.assertNotContains(cs_hist, 'CS5102')

        cs_students = self.client.get(reverse('staffs:historical_attendance') + '?scope=my_courses&subject_code=CS5101&view=records')
        self.assertEqual(cs_students.status_code, 200)
        self.assertContains(cs_students, '21CS101')
        self.assertContains(cs_students, '75.0%')

        # Course staff can also view archived cohort inside attendance_report
        cs_rep = self.client.get(reverse('staffs:attendance_report', args=[self.subj1.id]) + '?archive_ay=2026-2027')
        self.assertEqual(cs_rep.status_code, 200)
        self.assertContains(cs_rep, '21CS101')
        self.assertContains(cs_rep, '75.0%')

        # 3. Class Incharge sees their entire class attendance for every course (archived cohort 2026-2027)
        self._login_staff(self.class_ic)
        ci_report = self.client.get(reverse('staffs:class_attendance_report') + '?archive_ay=2026-2027')
        self.assertEqual(ci_report.status_code, 200)
        self.assertContains(ci_report, 'CS5101')
        self.assertContains(ci_report, 'CS5102')
        self.assertContains(ci_report, '21CS101')
        self.assertContains(ci_report, '66.7%')  # 4/6 across CS5101(3/4) + CS5102(1/2)

        ci_hist = self.client.get(reverse('staffs:historical_attendance') + '?scope=my_class')
        self.assertEqual(ci_hist.status_code, 200)
        self.assertContains(ci_hist, 'CS5101')
        self.assertContains(ci_hist, 'CS5102')

    def test_semester_wise_directory_and_pagination_for_large_cohort(self):
        from students.models import Student, SemesterAttendanceArchive

        # Seed 35 archived students in Sem 5 plus 1 in Sem 6 so multi-semester directory triggers cleanly
        bulk_records = []
        for idx in range(1, 36):
            st = Student.objects.create(
                roll_number=f'22CS{idx:03d}',
                student_name=f'Student {idx:03d}',
                student_email=f'st{idx}@test.com',
                current_semester=6,
                lab_batch='A' if idx <= 20 else 'B',
                is_profile_complete=True,
                is_password_changed=True,
            )
            pct = 60.0 if idx <= 10 else 88.0
            bulk_records.append(SemesterAttendanceArchive(
                student=st,
                student_roll_number=st.roll_number,
                student_name=st.student_name,
                student_lab_batch=st.lab_batch,
                subject=self.subj1,
                subject_code=self.subj1.code,
                subject_name=self.subj1.name,
                subject_type='Theory',
                semester=5,
                academic_year='2026-2027',
                course_staff=self.course_staff,
                course_staff_name=self.course_staff.name,
                primary_staff=self.course_staff,
                total_classes=10,
                present_count=6 if idx <= 10 else 9,
                od_count=0,
                attended_count=6 if idx <= 10 else 9,
                absent_count=4 if idx <= 10 else 1,
                holiday_count=0,
                attendance_percentage=pct,
                archive_source='MANUAL_HOD',
            ))
        SemesterAttendanceArchive.objects.bulk_create(bulk_records)
        SemesterAttendanceArchive.objects.create(
            student=self.student1,
            student_roll_number=self.student1.roll_number,
            student_name=self.student1.student_name,
            student_lab_batch='A',
            subject=self.subj_sem6,
            subject_code=self.subj_sem6.code,
            subject_name=self.subj_sem6.name,
            subject_type='Theory',
            semester=6,
            academic_year='2026-2027',
            course_staff=self.other_staff,
            course_staff_name=self.other_staff.name,
            primary_staff=self.other_staff,
            total_classes=8,
            present_count=7,
            od_count=0,
            attended_count=7,
            absent_count=1,
            holiday_count=0,
            attendance_percentage=87.5,
            archive_source='MANUAL_HOD',
        )

        self._login_staff(self.hod)

        # 1. With both Sem 5 and Sem 6 present & no ?semester=, default opens neat Semester Directory
        dir_resp = self.client.get(reverse('staffs:historical_attendance') + '?scope=all')
        self.assertEqual(dir_resp.status_code, 200)
        self.assertEqual(dir_resp.context['view_mode'], 'directory')
        self.assertContains(dir_resp, 'Semester 5')
        self.assertContains(dir_resp, 'Semester 6')

        # 2. Opening Semester 5 defaults to paginated Students Matrix (per_page=25 -> Page 1 has 25, Page 2 has 10)
        p1_resp = self.client.get(reverse('staffs:historical_attendance') + '?scope=all&semester=5&per_page=25&page=1')
        self.assertEqual(p1_resp.status_code, 200)
        self.assertEqual(p1_resp.context['view_mode'], 'matrix')
        self.assertEqual(len(p1_resp.context['matrix_rows']), 25)
        self.assertEqual(p1_resp.context['matrix_page_obj'].paginator.count, 35)

        p2_resp = self.client.get(reverse('staffs:historical_attendance') + '?scope=all&semester=5&per_page=25&page=2')
        self.assertEqual(p2_resp.status_code, 200)
        self.assertEqual(len(p2_resp.context['matrix_rows']), 10)

        # 3. Deficit filter (<75%) & Batch A filter narrow down cleanly
        def_resp = self.client.get(reverse('staffs:historical_attendance') + '?scope=all&semester=5&status=deficit&batch=A')
        self.assertEqual(def_resp.status_code, 200)
        self.assertEqual(def_resp.context['matrix_page_obj'].paginator.count, 10)


class AcademicCalendarEnforcementTests(TestCase):
    def setUp(self):
        import datetime
        from django.utils import timezone
        from students.models import Student, StudentAttendance
        from staffs.models import Staff, Subject, Timetable

        self.today = timezone.localtime(timezone.now()).date()
        self.hod = Staff.objects.create(
            staff_id='HODCAL01',
            name='Dr. Cal HOD',
            email='hod_cal@test.com',
            role='HOD',
            is_profile_complete=True,
        )
        self.hod.set_password('pass123')
        self.hod.save()

        self.staff = Staff.objects.create(
            staff_id='STAFFCAL01',
            name='Prof. Cal Teacher',
            email='staff_cal@test.com',
            role='Course Incharge',
            is_profile_complete=True,
        )
        self.staff.set_password('pass123')
        self.staff.save()

        self.subject = Subject.objects.create(
            code='CS5201',
            name='Artificial Intelligence',
            semester=5,
            credits=3,
            subject_type='Theory',
            staff=self.staff,
        )
        for day_name in ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday']:
            Timetable.objects.create(
                academic_year='2026-2027',
                semester=5,
                day=day_name,
                period=1,
                batch='All',
                subject=self.subject,
                staff=self.staff,
                is_published=True,
            )

        self.student = Student.objects.create(
            roll_number='21CS501',
            student_name='Kavya R',
            student_email='kavya501@test.com',
            current_semester=5,
            lab_batch='A',
            is_profile_complete=True,
            is_password_changed=True,
        )
        self.student.set_password('studpass')
        self.student.save()

    def _login_staff(self, staff):
        s = self.client.session
        s.clear()
        s['staff_id'] = staff.staff_id
        s.save()

    def _login_student(self, student):
        s = self.client.session
        s.clear()
        s['student_roll_number'] = student.roll_number
        s.save()

    def test_generate_semester_calendar_working_day_numbering_and_csv(self):
        import datetime
        from staffs.models import AcademicCalendarOverride
        from staffs.utils import compute_academic_calendar_rows

        self._login_staff(self.hod)
        # Generate Dec 8 (Tue) to Dec 20 (Sun) 2026 matching uploaded sample
        gen_resp = self.client.post(reverse('staffs:academic_calendar_console'), {
            'action': 'generate_semester',
            'gen_start_date': '2026-12-08',
            'gen_end_date': '2026-12-20',
            'gen_academic_year': '2026-2027',
            'gen_semester_type': 'Even',
            'commencement_title': 'Commencement of Even Semester',
            'auto_sunday': 'true',
            'auto_saturday': 'true',
        }, follow=True)
        self.assertEqual(gen_resp.status_code, 200)
        self.assertEqual(AcademicCalendarOverride.objects.count(), 13)

        # Override Dec 19 Saturday -> WorkingDay Monday Order (Working Day 10) & Dec 20 -> Short Vacation
        sat_19 = AcademicCalendarOverride.objects.get(date=datetime.date(2026, 12, 19))
        self.client.post(reverse('staffs:academic_calendar_console'), {
            'action': 'quick_edit',
            'override_id': sat_19.id,
            'day_type': 'WorkingDay',
            'day_order': 'Monday',
            'title': 'First Class Committee Meeting',
        })
        sun_20 = AcademicCalendarOverride.objects.get(date=datetime.date(2026, 12, 20))
        self.client.post(reverse('staffs:academic_calendar_console'), {
            'action': 'quick_edit',
            'override_id': sun_20.id,
            'day_type': 'Holiday',
            'title': 'Short Vacation Commences - Holiday',
        })

        rows = compute_academic_calendar_rows(AcademicCalendarOverride.objects.all())
        by_date = {r['date']: r for r in rows}
        self.assertEqual(by_date[datetime.date(2026, 12, 8)]['working_day_number'], 1)
        self.assertEqual(by_date[datetime.date(2026, 12, 11)]['working_day_number'], 4)
        self.assertIsNone(by_date[datetime.date(2026, 12, 12)]['working_day_number'])
        self.assertIsNone(by_date[datetime.date(2026, 12, 13)]['working_day_number'])
        self.assertEqual(by_date[datetime.date(2026, 12, 14)]['working_day_number'], 5)
        self.assertEqual(by_date[datetime.date(2026, 12, 19)]['working_day_number'], 10)
        self.assertIn('Monday Order', by_date[datetime.date(2026, 12, 19)]['particulars'])
        self.assertIsNone(by_date[datetime.date(2026, 12, 20)]['working_day_number'])

        # CSV export matches Date,Day,Particulars,Working Day format
        csv_resp = self.client.get(reverse('staffs:academic_calendar_console') + '?export=csv')
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.content.decode()
        self.assertIn('08-12-2026,Tuesday,Commencement of Even Semester,1', csv_text)
        self.assertIn('19-12-2026,Saturday,First Class Committee Meeting - Monday Order,10', csv_text)

    def test_declared_holiday_hides_attendance_marks_holiday_and_excludes_from_calc(self):
        import datetime
        from students.models import StudentAttendance
        from staffs.models import AcademicCalendarOverride
        from staffs.utils import get_risk_metrics, archive_student_semester_attendance

        # Pick a past Monday for non-holiday working day (Present) and another date for Calendar Holiday
        working_day = self.today - datetime.timedelta(days=7)
        while working_day.weekday() != 0:
            working_day -= datetime.timedelta(days=1)

        holiday_day = self.today - datetime.timedelta(days=1)
        if holiday_day == working_day:
            holiday_day -= datetime.timedelta(days=1)

        # Record 1 Present on working_day, and 1 Absent on holiday_day BEFORE holiday was declared
        StudentAttendance.objects.create(student=self.student, subject=self.subject, date=working_day, status='Present')
        StudentAttendance.objects.create(student=self.student, subject=self.subject, date=holiday_day, status='Absent')

        # Now declare `self.today` and `holiday_day` as Academic Calendar Holidays
        self._login_staff(self.hod)
        self.client.post(reverse('staffs:academic_calendar_console'), {
            'action': 'add_override',
            'override_date': holiday_day.strftime('%Y-%m-%d'),
            'day_type': 'Holiday',
            'title': 'State Holiday',
            'sync_attendance': 'true',
        })
        self.client.post(reverse('staffs:academic_calendar_console'), {
            'action': 'add_override',
            'override_date': self.today.strftime('%Y-%m-%d'),
            'day_type': 'Holiday',
            'title': 'Founder Day Holiday',
            'sync_attendance': 'true',
        })

        # 1. Previously marked Absent on holiday_day MUST now be marked Holiday in DB
        hol_rec = StudentAttendance.objects.get(student=self.student, subject=self.subject, date=holiday_day)
        self.assertEqual(hol_rec.status, 'Holiday')

        # 2. On staff dashboard & manage_attendance for a declared holiday, Attendance options must NOT be shown
        self._login_staff(self.staff)
        dash_resp = self.client.get(reverse('staffs:staff_dashboard'))
        self.assertEqual(dash_resp.status_code, 200)
        self.assertTrue(dash_resp.context['is_today_holiday'])
        self.assertNotContains(dash_resp, f'/staffs/subjects/{self.subject.id}/attendance/')

        att_page = self.client.get(reverse('staffs:manage_attendance', args=[self.subject.id]) + f'?date={self.today.strftime("%Y-%m-%d")}')
        self.assertEqual(att_page.status_code, 200)
        self.assertTrue(att_page.context['is_calendar_holiday'])
        self.assertNotContains(att_page, 'id="attendanceForm"')
        self.assertNotContains(att_page, 'Save Attendance')

        # Attempting POST to mark attendance on Calendar Holiday must be rejected
        post_block = self.client.post(reverse('staffs:manage_attendance', args=[self.subject.id]), {
            'attendance_date': self.today.strftime('%Y-%m-%d'),
            f'status_{self.student.roll_number}': 'Absent',
        }, follow=True)
        self.assertContains(post_block, 'Declared as Holiday in Academic Calendar')

        # 3. Calendar view does not expose clickable attendance URL on holiday cell
        cal_page = self.client.get(reverse('staffs:attendance_calendar', args=[self.subject.id]) + f'?date={self.today.strftime("%Y-%m-%d")}')
        self.assertEqual(cal_page.status_code, 200)
        today_cells = [d for w in cal_page.context['calendar_rows'] for d in w if d['date'] == self.today]
        self.assertEqual(len(today_cells), 1)
        self.assertTrue(today_cells[0]['is_holiday'])
        self.assertEqual(today_cells[0]['url'], '')
        self.assertEqual(today_cells[0]['classes'], [])

        # 4. Attendance calculations across staff reports, risk metrics, archive & student portal EXCLUDE holidays -> 100% (1/1)
        rep = self.client.get(reverse('staffs:attendance_report', args=[self.subject.id]))
        self.assertEqual(rep.status_code, 200)
        self.assertEqual(rep.context['summary_data'][0]['percentage'], 100.0)
        self.assertEqual(rep.context['summary_data'][0]['absent'], 0)

        self.assertEqual(get_risk_metrics(self.subject), [])
        _, arch_metrics = archive_student_semester_attendance(self.student, semester=5, academic_year='2026-2027')
        self.assertEqual(arch_metrics[self.subject.id]['attendance_percentage'], 100.0)
        self.assertEqual(arch_metrics[self.subject.id]['total_classes'], 1)
        self.assertGreaterEqual(arch_metrics[self.subject.id]['holiday_count'], 1)

        self._login_student(self.student)
        stu_att = self.client.get(reverse('student_attendance'))
        self.assertEqual(stu_att.status_code, 200)
        self.assertEqual(stu_att.context['overall_stats']['overall_percentage'], 100.0)
        self.assertEqual(stu_att.context['overall_stats']['total_classes'], 1)
        cal_json = stu_att.context['calendar_data']
        self.assertEqual(cal_json[holiday_day.strftime('%Y-%m-%d')]['color'], 'holiday')
        self.assertEqual(cal_json[self.today.strftime('%Y-%m-%d')]['color'], 'holiday')










