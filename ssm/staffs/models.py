from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib.auth.hashers import make_password, check_password
from ssm.validators import validate_file_size
from ssm.upload_paths import (
    staff_photo_path, staff_award_document_path, staff_seminar_document_path,
    staff_student_guided_document_path, staff_leave_document_path,
    staff_conference_document_path, staff_journal_document_path,
    staff_book_document_path, staff_patent_document_path, news_documents_path,
    staff_qualification_document_path, staff_designation_document_path,
    staff_seminar_order_path, staff_joining_order_path, 
    staff_appointment_order_path, staff_board_order_path, 
    staff_joining_letter_path, staff_sslc_marksheet_path, staff_hsc_marksheet_path, staff_student_guided_thesis_path,
    staff_student_guided_papers_path, staff_research_project_path, staff_nptel_certificate_path
)


class Staff(models.Model):
    # Basic Info
    staff_id = models.CharField(max_length=50, primary_key=True)
    name = models.CharField(max_length=255)
    initial = models.CharField(max_length=50, blank=True)
    email = models.EmailField(unique=True, blank=True, null=True)
    password = models.CharField(max_length=128) # Stores the hashed password
    photo = models.ImageField(
        upload_to=staff_photo_path,
        blank=True,
        null=True,
        validators=[validate_file_size]
    )

    # Professional Details
    salutation = models.CharField(max_length=10, choices=[('Dr.', 'Dr.'), ('Prof.', 'Prof.'), ('Mr.', 'Mr.'), ('Ms.', 'Ms.')], blank=True, default='')
    designation = models.CharField(max_length=100, blank=True, default='')
    additional_designation = models.CharField(max_length=100, blank=True, null=True, default='')
    department = models.CharField(max_length=100, default="Information Technology")
    qualification = models.CharField(max_length=255, blank=True, default='')
    specialization = models.CharField(max_length=255, blank=True, default='', null=True, help_text="Specialization area e.g. Computer Science")
    mobile_number = models.CharField(max_length=20, blank=True, null=True, default='')
    date_of_birth = models.DateField(blank=True, null=True)
    date_of_joining = models.DateField(blank=True, null=True)
    experience = models.CharField(max_length=100, blank=True, null=True, default='')
    address = models.TextField(blank=True, null=True, default='')
    academic_details = models.TextField(blank=True, null=True, default='')
    publications = models.TextField(blank=True, null=True, default='')
    awards_and_memberships = models.TextField(blank=True, null=True, default='')
    blood_group = models.CharField(max_length=10, blank=True, null=True, default='')
    gender = models.CharField(max_length=20, blank=True, null=True, default='')
    google_scholar_link = models.URLField(blank=True, null=True, default='')
    linkedin_link = models.URLField(blank=True, null=True, default='')
    orcid_link = models.URLField(blank=True, null=True, default='')
    research_gate_link = models.URLField(blank=True, null=True, default='')
    pg_students_guided = models.PositiveIntegerField(blank=True, default=0, null=True)
    phd_students_guided = models.PositiveIntegerField(blank=True, default=0, null=True)
    seminars = models.TextField(blank=True, null=True, default='')
    research_interests = models.TextField(blank=True, null=True, default='')
    is_active = models.BooleanField(default=True)
    
    ROLE_CHOICES = [
        ('Teaching Staff', (
            ('HOD', 'HOD'),
            ('Class Incharge', 'Class Incharge'),
            ('Course Incharge', 'Course Incharge'),
        )),
        ('Non-Teaching Staff', (
            ('Office Staff', 'Office Staff'),
            ('Technical Officer', 'Technical Officer'),
        )),
        ('Other Dept Staff', (
            ('Other Dept Staff', 'Other Dept Staff'),
        )),
    ]
    
    ADDITIONAL_ROLE_CHOICES = [
        ('Scholarship Officer', 'Scholarship Officer'),
        ('Timetable Incharge', 'Timetable Incharge'),
        ('Placement Officer', 'Placement Officer'),
        ('Student Coordinator', 'Student Coordinator'),
        ('Attendance Incharge', 'Attendance Incharge'),
        ('Bonafide Issuing', 'Bonafide Issuing'),
        ('Marksheet Requests', 'Marksheet Requests'),
        ('Scholarship Management', 'Scholarship Management'),
    ]

    role = models.CharField(max_length=50, choices=ROLE_CHOICES, default='Course Incharge')
    secondary_roles = models.CharField(max_length=255, blank=True, null=True, help_text="Comma-separated additional roles")
    is_admin = models.BooleanField(default=False)
    is_timetable_incharge = models.BooleanField(default=False)
    is_scholarship_officer = models.BooleanField(default=False)
    assigned_semester = models.IntegerField(blank=True, null=True)
    assigned_batch = models.CharField(max_length=10, blank=True, null=True, default='All')
    is_profile_complete = models.BooleanField(default=True)

    @property
    def is_non_teaching_staff(self):
        return self.role in ['Office Staff', 'Technical Officer']

    @property
    def is_teaching_staff(self):
        return not self.is_non_teaching_staff

    def get_roles_list(self):
        roles = []
        if self.role:
            roles.append(self.role)

        TEACHING_ROLES = {
            'HOD', 'Class Incharge', 'Course Incharge',
            'Scholarship Officer', 'Timetable Incharge',
            'Placement Officer', 'Student Coordinator', 'Attendance Incharge'
        }
        NON_TEACHING_ROLES = {
            'Office Staff', 'Technical Officer',
            'Bonafide Issuing', 'Marksheet Requests',
            'Marksheet & Document Requests', 'Scholarship Management'
        }

        allowed_set = NON_TEACHING_ROLES if self.is_non_teaching_staff else TEACHING_ROLES

        if self.secondary_roles:
            sec_roles = [r.strip() for r in self.secondary_roles.split(',') if r.strip()]
            for r in sec_roles:
                if r in allowed_set and r not in roles:
                    roles.append(r)

        if self.is_timetable_incharge and 'Timetable Incharge' in allowed_set and 'Timetable Incharge' not in roles:
            roles.append('Timetable Incharge')
        if self.is_scholarship_officer:
            target_sch_role = 'Scholarship Management' if self.is_non_teaching_staff else 'Scholarship Officer'
            if target_sch_role in allowed_set and target_sch_role not in roles:
                roles.append(target_sch_role)

        return [r for r in roles if r in allowed_set]

    def get_assigned_consoles(self):
        roles = self.get_roles_list()
        consoles = []
        
        # Primary Desk (Core)
        core_role_key = self.role or 'Course Incharge'
        if core_role_key == 'HOD':
            core_label = "HOD Console"
            core_icon = "ri-vip-crown-line"
        elif core_role_key == 'Class Incharge':
            sem_info = f" (Sem {self.assigned_semester})" if self.assigned_semester else ""
            core_label = f"Class Incharge{sem_info}"
            core_icon = "ri-group-line"
        elif core_role_key == 'Office Staff':
            core_label = "Office Staff Desk"
            core_icon = "ri-building-line"
        elif core_role_key == 'Technical Officer':
            core_label = "Technical Desk"
            core_icon = "ri-computer-line"
        elif core_role_key == 'Other Dept Staff':
            core_label = "External Staff Desk"
            core_icon = "ri-user-shared-line"
        else:
            core_label = "Course Incharge Desk"
            core_icon = "ri-dashboard-3-line"

        consoles.append({
            'role_key': core_role_key,
            'label': core_label,
            'icon': core_icon,
            'badge': 'Core',
            'url': f"?active_role={core_role_key}"
        })

        # Additional Consoles (Teaching & Non-Teaching)
        if 'Class Incharge' in roles and self.role != 'Class Incharge':
            sem_info = f" (Sem {self.assigned_semester})" if self.assigned_semester else ""
            consoles.append({
                'role_key': 'Class Incharge',
                'label': f"Class Incharge{sem_info}",
                'icon': 'ri-group-line',
                'badge': 'Class',
                'url': "?active_role=Class+Incharge"
            })
        if 'Timetable Incharge' in roles and self.role != 'Timetable Incharge':
            consoles.append({
                'role_key': 'Timetable Incharge',
                'label': "Timetable Console",
                'icon': 'ri-calendar-event-line',
                'badge': 'Schedule',
                'url': "?active_role=Timetable+Incharge"
            })
        if ('Scholarship Officer' in roles or 'Scholarship Management' in roles) and self.role not in ['Scholarship Officer', 'Scholarship Management']:
            consoles.append({
                'role_key': 'Scholarship Officer',
                'label': "Scholarship Console",
                'icon': 'ri-award-line',
                'badge': 'Welfare',
                'url': "?active_role=Scholarship+Officer"
            })
        if ('Student Coordinator' in roles or 'Student Affairs' in roles) and self.role != 'Student Coordinator':
            consoles.append({
                'role_key': 'Student Coordinator',
                'label': "Student Affairs",
                'icon': 'ri-user-heart-line',
                'badge': 'Affairs',
                'url': "?active_role=Student+Coordinator"
            })
        if 'Placement Officer' in roles and self.role != 'Placement Officer':
            consoles.append({
                'role_key': 'Placement Officer',
                'label': "Placement Console",
                'icon': 'ri-briefcase-line',
                'badge': 'Careers',
                'url': "?active_role=Placement+Officer"
            })
        if 'Attendance Incharge' in roles and self.role != 'Attendance Incharge':
            consoles.append({
                'role_key': 'Attendance Incharge',
                'label': "Attendance Console",
                'icon': 'ri-file-chart-line',
                'badge': 'Attendance',
                'url': "?active_role=Attendance+Incharge"
            })
        if 'Bonafide Issuing' in roles and self.role != 'Bonafide Issuing':
            consoles.append({
                'role_key': 'Bonafide Issuing',
                'label': "Bonafide Desk",
                'icon': 'ri-shield-star-line',
                'badge': 'Certificates',
                'url': "?active_role=Bonafide+Issuing"
            })
        if ('Marksheet Requests' in roles or 'Marksheet & Document Requests' in roles) and self.role != 'Marksheet Requests':
            consoles.append({
                'role_key': 'Marksheet Requests',
                'label': "Marksheet Desk",
                'icon': 'ri-file-text-line',
                'badge': 'Documents',
                'url': "?active_role=Marksheet+Requests"
            })
        if 'HOD' in roles and self.role != 'HOD':
            consoles.append({
                'role_key': 'HOD',
                'label': "HOD Console",
                'icon': 'ri-vip-crown-line',
                'badge': 'Admin',
                'url': "?active_role=HOD"
            })
        return consoles

    def has_role(self, role_name):
        return role_name in self.get_roles_list()

    @property
    def is_hod(self):
        return self.has_role('HOD') or self.role == 'HOD'

    @property
    def is_class_incharge(self):
        return self.has_role('Class Incharge')

    @property
    def is_course_incharge(self):
        return self.has_role('Course Incharge')

    @property
    def is_office_staff(self):
        return self.has_role('Office Staff')

    @property
    def is_technical_officer(self):
        return self.has_role('Technical Officer')

    @property
    def is_other_dept_staff(self):
        return self.has_role('Other Dept Staff')

    @property
    def is_placement_officer(self):
        return self.has_role('Placement Officer')

    @property
    def phone(self):
        return self.mobile_number

    @property
    def can_manage_bonafide(self):
        return self.is_hod or self.is_admin or self.is_office_staff or self.has_role('Bonafide Issuing')

    @property
    def can_manage_documents(self):
        return self.is_hod or self.is_admin or self.is_office_staff or self.has_role('Marksheet & Document Requests')

    @property
    def can_manage_scholarships(self):
        return self.is_hod or self.is_admin or self.is_scholarship_officer or self.is_office_staff or self.has_role('Scholarship Management')

    @property
    def office_sub_tasks(self):
        tasks = []
        if self.has_role('Bonafide Issuing'):
            tasks.append('Bonafide Issuing')
        if self.has_role('Marksheet & Document Requests'):
            tasks.append('Marksheet Requests')
        if self.has_role('Scholarship Management'):
            tasks.append('Scholarship Management')
        return tasks

    @property
    def is_staff_admin(self):
        return self.is_hod or self.is_admin

    def get_teaching_subjects(self):
        from .models import Subject
        from django.db.models import Q
        return Subject.objects.filter(
            Q(staff=self) | Q(staff_batch_b=self)
        ).distinct().order_by('semester', 'code')

    @property
    def assigned_class_display(self):
        if self.assigned_semester:
            if self.assigned_batch and self.assigned_batch != 'All':
                return f"Sem {self.assigned_semester} (Batch {self.assigned_batch})"
            return f"Sem {self.assigned_semester}"
        return ""

    def clean(self):
        """Validate staff role assignments."""
        from django.core.exceptions import ValidationError
        
        # Validate only one HOD
        if self.role == 'HOD':
            existing_hod = Staff.objects.filter(role='HOD').exclude(staff_id=self.staff_id)
            if existing_hod.exists():
                raise ValidationError({
                    'role': f'Only one HOD is allowed. Current HOD: {existing_hod.first().name} ({existing_hod.first().staff_id})'
                })
        
        # Validate additional admin count limit
        if self.is_admin:
            max_allowed = AdminSettings.get_max_additional_admins()
            existing_admins = Staff.objects.filter(is_admin=True)
            if self.pk:
                existing_admins = existing_admins.exclude(pk=self.pk)
            
            if existing_admins.count() >= max_allowed:
                raise ValidationError({
                    'is_admin': f'Cannot assign admin role. The maximum limit of additional admins ({max_allowed}) has been reached.'
                })
        
        # Validate Class Incharge semester & batch uniqueness
        if not self.has_role('Class Incharge'):
            self.assigned_semester = None
            self.assigned_batch = None
        else:
            if not self.assigned_semester:
                raise ValidationError({
                    'assigned_semester': 'Class Incharge must be assigned to a specific semester (1-8).'
                })
            
            if not self.assigned_batch:
                self.assigned_batch = 'All'
            
            batch = self.assigned_batch
            from django.db.models import Q
            existing_ci = Staff.objects.filter(
                assigned_semester=self.assigned_semester
            ).filter(
                Q(role='Class Incharge') | Q(secondary_roles__icontains='Class Incharge')
            ).exclude(staff_id=self.staff_id)
            
            if batch == 'All':
                if existing_ci.exists():
                    c_incharge = existing_ci.first()
                    raise ValidationError({
                        'assigned_semester': f'Semester {self.assigned_semester} already has a Class Incharge: {c_incharge.name} ({c_incharge.staff_id})'
                    })
            elif batch == 'A':
                conflicting = existing_ci.filter(Q(assigned_batch__in=['All', 'A']) | Q(assigned_batch__isnull=True) | Q(assigned_batch=''))
                if conflicting.exists():
                    c_incharge = conflicting.first()
                    batch_str = f"Batch {c_incharge.assigned_batch}" if (c_incharge.assigned_batch and c_incharge.assigned_batch != 'All') else "Whole Semester"
                    raise ValidationError({
                        'assigned_semester': f'Semester {self.assigned_semester} Batch A conflicts with existing Class Incharge: {c_incharge.name} ({batch_str})'
                    })
            elif batch == 'B':
                conflicting = existing_ci.filter(Q(assigned_batch__in=['All', 'B']) | Q(assigned_batch__isnull=True) | Q(assigned_batch=''))
                if conflicting.exists():
                    c_incharge = conflicting.first()
                    batch_str = f"Batch {c_incharge.assigned_batch}" if (c_incharge.assigned_batch and c_incharge.assigned_batch != 'All') else "Whole Semester"
                    raise ValidationError({
                        'assigned_semester': f'Semester {self.assigned_semester} Batch B conflicts with existing Class Incharge: {c_incharge.name} ({batch_str})'
                    })



        # Validate timetable incharge limit (max 2)
        if self.is_timetable_incharge:
            existing_tt = Staff.objects.filter(is_timetable_incharge=True)
            if self.pk:
                existing_tt = existing_tt.exclude(pk=self.pk)
            if existing_tt.count() >= 2:
                raise ValidationError({
                    'is_timetable_incharge': 'Cannot assign timetable incharge. The maximum limit of 2 timetable incharges has been reached.'
                })

        # Validate scholarship officer limit (max 2)
        if self.is_scholarship_officer:
            existing_sch = Staff.objects.filter(is_scholarship_officer=True)
            if self.pk:
                existing_sch = existing_sch.exclude(pk=self.pk)
            if existing_sch.count() >= 2:
                raise ValidationError({
                    'is_scholarship_officer': 'Cannot assign scholarship officer. The maximum limit of 2 scholarship officers has been reached.'
                })

    def set_password(self, raw_password):
        self.password = make_password(raw_password)

    def check_password(self, raw_password):
        return check_password(raw_password, self.password)

    def __str__(self):
        return f"{self.salutation} {self.name}"

    @property
    def publication_count(self):
        return self.journals.count() + self.conferences.count() + self.books.count()


class StaffGenerator(Staff):
    class Meta:
        proxy = True
        verbose_name = "Generate Staff"
        verbose_name_plural = "Generate Staff"


class AdminSettings(models.Model):
    max_additional_admins = models.PositiveIntegerField(
        default=3,
        verbose_name="Max Additional Admins",
        help_text="The maximum number of staff members (excluding the HOD) that can be set as Admin (is_admin=True)."
    )

    class Meta:
        verbose_name = "Admin Settings"
        verbose_name_plural = "Admin Settings"

    def clean(self):
        from django.core.exceptions import ValidationError
        # Enforce singleton pattern
        if not self.pk and AdminSettings.objects.exists():
            raise ValidationError("Only one Admin Settings configuration can exist.")
        
        # Enforce that max_additional_admins cannot be less than current additional admins
        current_admin_count = Staff.objects.filter(is_admin=True).count()
        if self.max_additional_admins < current_admin_count:
            raise ValidationError({
                'max_additional_admins': f"Cannot set limit to {self.max_additional_admins} because there are currently {current_admin_count} active additional admins. Disable some admins first."
            })
        super().clean()

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get_max_additional_admins(cls):
        config = cls.objects.first()
        if config:
            return config.max_additional_admins
        return 3  # default fallback

    def __str__(self):
        return f"Global Admin Settings (Max Additional Admins: {self.max_additional_admins})"


class Lab(models.Model):
    name = models.CharField(max_length=255, unique=True, verbose_name="Lab Name")
    short_name = models.CharField(
        max_length=50, 
        unique=True, 
        verbose_name="Lab Short Name",
        help_text="Unique short identifier for the lab (e.g. IT-LAB-01)"
    )
    staff = models.ForeignKey(
        Staff, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        related_name='assigned_labs',
        verbose_name="Lab Incharge",
        help_text="The staff member in charge of this lab."
    )
    assistant_staff = models.ForeignKey(
        Staff,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_assistant_labs',
        verbose_name="Lab Assistant",
        help_text="The assistant staff member assigned to this lab."
    )
    from_date = models.DateField(null=True, blank=True, verbose_name="From Date")
    to_date = models.DateField(null=True, blank=True, verbose_name="To Date")

    class Meta:
        verbose_name = "Lab"
        verbose_name_plural = "Labs"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.short_name})"


class ClassMapping(models.Model):
    class_name = models.CharField(max_length=255, verbose_name="Class Name", help_text="e.g. III Year IT - Sem 5")
    room_name = models.CharField(max_length=100, verbose_name="Class Room Name", help_text="e.g. LH-201, Room 102")
    semester = models.IntegerField(null=True, blank=True, verbose_name="Semester (1-8)")
    from_date = models.DateField(null=True, blank=True, verbose_name="From Date")
    to_date = models.DateField(null=True, blank=True, verbose_name="To Date")

    class Meta:
        verbose_name = "Class Mapping"
        verbose_name_plural = "Class Mappings"
        ordering = ['semester', 'class_name']

    def __str__(self):
        return f"{self.class_name} ({self.room_name})"


class StaffPublication(models.Model):
    """Individual publication entry for staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='publication_list')
    title = models.CharField(max_length=500)
    venue_or_journal = models.CharField(max_length=300, blank=True)
    year = models.CharField(max_length=20, blank=True)
    PUB_TYPE_CHOICES = [
        ('Journal', 'Journal'),
        ('Conference', 'Conference'),
        ('Book', 'Book'),
        ('Book Chapter', 'Book Chapter'),
        ('Other', 'Other'),
    ]
    pub_type = models.CharField(max_length=20, choices=PUB_TYPE_CHOICES, default='Journal')
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-order', '-year', 'title']

    def __str__(self):
        return f"{self.title} ({self.year})"

    @property
    def mla_format(self):
        parts = []
        if self.staff:
            parts.append(f"{self.staff.name.strip()} {self.staff.initial.strip()},".strip())
        if self.title:
            title = self.title.strip()
            if not title.endswith('.'):
                title += '.'
            parts.append(f'"{title}"')
        if self.venue_or_journal:
            parts.append(f"{self.venue_or_journal.strip()},")
        if self.year:
            parts.append(f"{self.year.strip()}.")
        return " ".join(parts)


class StaffQualification(models.Model):
    """Educational qualifications of staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='qualifications')
    degree = models.CharField(max_length=100)
    specialization = models.CharField(max_length=255, blank=True, null=True, help_text="Specialization (e.g. Computer Science)")
    university = models.CharField(max_length=255)
    year_completed = models.CharField(max_length=10)
    certificate = models.FileField(
        upload_to=staff_qualification_document_path,
        blank=True,
        null=True,
        help_text="Upload Certificate",
        validators=[validate_file_size]
    )
    order = models.PositiveIntegerField(default=0)
    approval_status = models.CharField(
        max_length=20,
        choices=[('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')],
        default='Pending'
    )

    class Meta:
        ordering = ['-year_completed', '-order', 'degree']

    def __str__(self):
        return f"{self.degree} from {self.university} ({self.year_completed})"


class StaffPastDesignation(models.Model):
    """Past and alternative designations of staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='past_designations')
    designation = models.CharField(max_length=100)
    from_date = models.DateField(null=True, blank=True)
    to_date = models.DateField(null=True, blank=True)
    order_img = models.FileField(
        upload_to=staff_designation_document_path,
        blank=True,
        null=True,
        help_text="Upload Order Document",
        validators=[validate_file_size]
    )
    order = models.PositiveIntegerField(default=0)
    approval_status = models.CharField(
        max_length=20,
        choices=[('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')],
        default='Pending'
    )
    is_additional = models.BooleanField(default=False)

    class Meta:
        ordering = ['-from_date', '-order', 'designation']

    def __str__(self):
        return f"{self.designation} ({self.from_date} to {self.to_date or 'Present'})"


class StaffMembership(models.Model):
    """Professional memberships of staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='memberships')
    institute_name = models.CharField(max_length=255)
    membership_no = models.CharField(max_length=100)
    membership_type = models.CharField(max_length=100)
    year = models.CharField(max_length=10, blank=True)
    month = models.CharField(max_length=20, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-year', '-order', 'institute_name']

    def __str__(self):
        return f"{self.membership_type} at {self.institute_name} ({self.year})"


class StaffAwardHonour(models.Model):
    """Individual award, honour, or membership entry."""
    staff = models.ManyToManyField(Staff, related_name='award_list', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_awards')
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True)
    year = models.CharField(max_length=20, blank=True)
    CATEGORY_CHOICES = [
        ('Award', 'Award'),
        ('Honour', 'Honour'),
        ('Membership', 'Membership'),
    ]
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='Award')
    awarded_by = models.CharField(max_length=200, blank=True)
    supporting_document = models.FileField(
        upload_to=staff_award_document_path,
        blank=True,
        null=True,
        help_text="Upload Certificate/Letter",
        validators=[validate_file_size]
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-order', '-year', 'title']

    def __str__(self):
        return f"{self.title} ({self.category})"


class StaffSeminar(models.Model):
    """Seminar, workshop, conference, symposia, FDP, STTP, training entry."""
    staff = models.ManyToManyField(Staff, related_name='seminar_list', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_seminars')
    title = models.CharField(max_length=400)
    EVENT_TYPE_CHOICES = [
        ('Conference', 'Conference'),
        ('Seminar', 'Seminar'),
        ('Workshop', 'Workshop'),
        ('Symposia', 'Symposia'),
        ('FDP', 'FDP'),
        ('STTP', 'STTP'),
        ('Summer/Winter School', 'Summer/Winter School'),
        ('Orientation Programme', 'Orientation Programme'),
        ('Refresher Course / Training', 'Refresher Course / Training'),
    ]
    event_type = models.CharField(max_length=60, choices=EVENT_TYPE_CHOICES, default='Seminar')
    venue_or_description = models.CharField(max_length=300, blank=True)
    organized_by = models.CharField(max_length=300, blank=True)
    sponsoring_agency = models.CharField(max_length=300, blank=True)
    national_international = models.CharField(max_length=30, choices=[('National', 'National'), ('International', 'International')], default='National', blank=True)
    proceedings_title = models.CharField(max_length=400, blank=True)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    total_days = models.PositiveIntegerField(null=True, blank=True)
    year = models.CharField(max_length=20, blank=True)
    supporting_document = models.FileField(
        upload_to=staff_seminar_document_path,
        blank=True,
        null=True,
        help_text="Upload Completion Certificate (Required)",
        validators=[validate_file_size]
    )
    order_certificate = models.FileField(
        upload_to=staff_seminar_order_path,
        blank=True,
        null=True,
        help_text="Upload Deputation Order Copy (Optional)",
        validators=[validate_file_size]
    )
    mode = models.CharField(
        max_length=20,
        choices=[('Online', 'Online'), ('Offline', 'Offline')],
        default='Offline'
    )
    participation_role = models.CharField(
        max_length=20,
        choices=[('Attended', 'Attended'), ('Conducted', 'Conducted')],
        default='Attended'
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-date_from', '-year', '-order', 'title']

    def save(self, *args, **kwargs):
        import datetime
        d_from = self.date_from
        d_to = self.date_to

        if isinstance(d_from, str):
            try:
                d_from = datetime.datetime.strptime(d_from, '%Y-%m-%d').date()
            except ValueError:
                d_from = None
        elif isinstance(d_from, datetime.datetime):
            d_from = d_from.date()

        if isinstance(d_to, str):
            try:
                d_to = datetime.datetime.strptime(d_to, '%Y-%m-%d').date()
            except ValueError:
                d_to = None
        elif isinstance(d_to, datetime.datetime):
            d_to = d_to.date()

        if d_from and d_to:
            self.total_days = (d_to - d_from).days + 1
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.title} ({self.event_type})"


class StaffStudentGuided(models.Model):
    """PG or PhD student guided by staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='student_guided_list')
    student_name = models.CharField(max_length=255)
    degree_type = models.CharField(max_length=10, choices=[('PG', 'PG'), ('PhD', 'PhD')])
    status = models.CharField(max_length=20, choices=[('Ongoing', 'Ongoing'), ('Completed', 'Completed')], default='Ongoing')
    year = models.CharField(max_length=20, blank=True)
    viva_date = models.DateField(null=True, blank=True, help_text="Viva Voce Examination Date (Completed Ph.D. scholars)")
    supporting_document = models.FileField(
        upload_to=staff_student_guided_document_path,
        blank=True,
        null=True,
        help_text="Memo/Provisional Certificate for PG/PhD, Allocation Order for New Students",
        validators=[validate_file_size]
    )
    department = models.CharField(max_length=255, blank=True, default='')
    specialization = models.CharField(max_length=255, blank=True, default='', help_text="Specialization / Area of Research")
    roll_number = models.CharField(max_length=100, blank=True, default='')
    thesis_title = models.CharField(max_length=500, blank=True, default='')
    thesis_document = models.FileField(
        upload_to=staff_student_guided_thesis_path,
        blank=True,
        null=True,
        validators=[validate_file_size],
        help_text="Upload Thesis PDF"
    )
    papers_pdf = models.FileField(
        upload_to=staff_student_guided_papers_path,
        blank=True,
        null=True,
        validators=[validate_file_size],
        help_text="Upload Publication Papers PDF"
    )
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-order', 'degree_type', 'student_name']

    def __str__(self):
        return f"{self.student_name} ({self.degree_type})"


class StaffResearchProject(models.Model):
    """Research Project undertaken by staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='research_projects')
    title = models.CharField(max_length=400)
    description = models.TextField(blank=True, default='')
    funded_by = models.CharField(max_length=255, blank=True, default='')
    funding_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text="Funding amount in INR")
    supporting_document = models.FileField(
        upload_to=staff_research_project_path,
        blank=True,
        null=True,
        validators=[validate_file_size],
        help_text="Upload Project Sanction Order or related supporting document (PDF)"
    )
    status = models.CharField(
        max_length=20,
        choices=[('Ongoing', 'Ongoing'), ('Completed', 'Completed')],
        default='Ongoing'
    )
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['-order', '-start_date', 'title']

    def __str__(self):
        return f"{self.title} ({self.status})"


class StaffNPTELCertificate(models.Model):
    """NPTEL course certificate earned by staff."""
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='nptel_certificates')
    course_name = models.CharField(max_length=255, verbose_name="Course / Certificate Name")
    mark = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name="Score / Mark (%)"
    )
    certificate_file = models.FileField(
        upload_to=staff_nptel_certificate_path,
        validators=[validate_file_size],
        verbose_name="Certificate File (PDF / Image)",
        help_text="Upload NPTEL certificate (PDF or Image)"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f"{self.staff.name} - {self.course_name} ({self.mark}%)"


class Subject(models.Model):
    name = models.CharField(max_length=255)
    code = models.CharField(max_length=50) 
    semester = models.IntegerField(help_text="1-8")
    
    SUBJECT_Types = [
        ('Theory', 'Theory'),
        ('Lab', 'Lab'),
    ]
    subject_type = models.CharField(max_length=10, choices=SUBJECT_Types, default='Theory')
    credits = models.IntegerField(default=3, help_text="Credit points for this subject")
    
    staff = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True, related_name='subjects')
    staff_batch_b = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True, related_name='subjects_b')
    assistant_staff = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True, related_name='assisted_subjects', verbose_name="Lab Assistant Staff (Batch A/Both)", help_text="The assistant staff member assigned to support this lab subject.")
    assistant_staff_batch_b = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True, related_name='assisted_subjects_b', verbose_name="Lab Assistant Staff (Batch B)", help_text="The assistant staff member assigned for Batch B of this lab subject.")
    assistant_staffs = models.ManyToManyField(Staff, blank=True, related_name='assisted_subjects_multi', verbose_name="Lab Assistants (Batch A/Both)", help_text="Multiple assistant staff members assigned to support this lab subject.")
    assistant_staffs_batch_b = models.ManyToManyField(Staff, blank=True, related_name='assisted_subjects_b_multi', verbose_name="Lab Assistants (Batch B)", help_text="Multiple assistant staff members assigned for Batch B of this lab subject.")
    
    ASSIGNED_BATCH_CHOICES = [
        ('A', 'Batch A'),
        ('B', 'Batch B'),
        ('Both', 'Both'),
    ]
    assigned_batch = models.CharField(
        max_length=10, 
        choices=ASSIGNED_BATCH_CHOICES, 
        default='Both',
        help_text="Designate if this course assignment applies to Batch A, Batch B, or Both."
    )
    
    classroom = models.ForeignKey('ClassMapping', on_delete=models.SET_NULL, null=True, blank=True, related_name='subjects', verbose_name="Classroom Mapping")
    lab = models.ForeignKey('Lab', on_delete=models.SET_NULL, null=True, blank=True, related_name='subjects', verbose_name="Lab Mapping")
    location_name = models.CharField(max_length=255, blank=True, null=True, verbose_name="Location Name", help_text="Assigned class room or lab room name e.g. LH-201, OS Lab")

    def get_location_display(self):
        if self.location_name:
            return self.location_name
        if self.lab:
            return self.lab.name
        if self.classroom:
            return f"{self.classroom.room_name} ({self.classroom.class_name})"
        return f"Sem {self.semester} Room"

    def __str__(self):
        return f"{self.code} - {self.name} (Sem {self.semester})"


class ExamSchedule(models.Model):
    semester = models.IntegerField()
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    date = models.DateField()
    session = models.CharField(max_length=2, choices=[('FN', 'Forenoon'), ('AN', 'Afternoon')])
    time = models.CharField(max_length=50, blank=True) # e.g. "10:00 AM - 01:00 PM"

    class Meta:
        ordering = ['date', 'session']

    def __str__(self):
        return f"Sem {self.semester} - {self.subject.code}"

class PublishedTimetableVersion(models.Model):
    academic_year = models.CharField(max_length=20, default='2026-2027', help_text="Academic year e.g. 2026-2027")
    semester = models.IntegerField(help_text="Semester 1 to 8")
    version_name = models.CharField(max_length=100, default='v1.0', null=True, blank=True, help_text="Timetable Version Name")
    from_date = models.DateField(null=True, blank=True, help_text="Effective From Date")
    to_date = models.DateField(null=True, blank=True, help_text="Effective To Date")
    published_by = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True)
    published_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True, help_text="Is current active published version")
    timetable_data_json = models.TextField(default='{}', help_text="JSON snapshot of saved timetable grid entries")

    class Meta:
        ordering = ['-published_at']

    def __str__(self):
        return f"Sem {self.semester} ({self.from_date} to {self.to_date}) - {self.version_name}"


class SemesterSetting(models.Model):
    """Stores per-semester timetable visibility and default effective date settings."""
    semester = models.IntegerField(
        unique=True,
        validators=[MinValueValidator(1), MaxValueValidator(8)],
        help_text="Semester 1 to 8"
    )
    is_enabled = models.BooleanField(
        default=True,
        help_text="When disabled, timetables for this semester are hidden across staff and student portals."
    )
    academic_year = models.CharField(max_length=20, default='2026-2027', blank=True)
    from_date = models.DateField(null=True, blank=True, help_text="Effective From Date")
    to_date = models.DateField(null=True, blank=True, help_text="Effective To Date")
    updated_by = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['semester']
        verbose_name = "Semester Setting"
        verbose_name_plural = "Semester Settings"

    @classmethod
    def get_disabled_semesters(cls):
        return set(cls.objects.filter(is_enabled=False).values_list('semester', flat=True))

    @classmethod
    def is_semester_enabled(cls, semester):
        if not semester:
            return True
        try:
            sem_int = int(semester)
        except (TypeError, ValueError):
            return True
        setting = cls.objects.filter(semester=sem_int).only('is_enabled').first()
        return setting.is_enabled if setting is not None else True

    def __str__(self):
        state = "Enabled" if self.is_enabled else "Disabled"
        return f"Semester {self.semester} ({state})"


class Timetable(models.Model):
    DAYS_OF_WEEK = [
        ('Monday', 'Monday'),
        ('Tuesday', 'Tuesday'),
        ('Wednesday', 'Wednesday'),
        ('Thursday', 'Thursday'),
        ('Friday', 'Friday'),
    ]
    academic_year = models.CharField(max_length=20, default='2026-2027', help_text="Academic year e.g. 2026-2027")
    semester = models.IntegerField()
    day = models.CharField(max_length=10, choices=DAYS_OF_WEEK)
    period = models.IntegerField(help_text="1 to 7")
    batch = models.CharField(max_length=3, choices=[('All', 'All'), ('A', 'Batch A'), ('B', 'Batch B')], default='All')
    subject = models.ForeignKey(Subject, on_delete=models.SET_NULL, null=True, blank=True)
    staff = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True) # Optional: Assign staff directly
    version = models.ForeignKey(PublishedTimetableVersion, on_delete=models.SET_NULL, null=True, blank=True, related_name='timetable_entries')
    is_published = models.BooleanField(default=True, help_text="Indicates whether this timetable entry is published")
    from_date = models.DateField(null=True, blank=True, help_text="Effective From Date")
    to_date = models.DateField(null=True, blank=True, help_text="Effective To Date")

    class Meta:
        ordering = ['academic_year', 'semester', 'day', 'period']
        unique_together = ('academic_year', 'semester', 'day', 'period', 'batch', 'version')

    def __str__(self):
        return f"Sem {self.semester} - {self.day} - Period {self.period} ({self.batch})"

class StaffLeaveRequest(models.Model):
    LEAVE_TYPES = [
        ('CL', 'Casual Leave (CL)'),
        ('Religious', 'Religious Holiday'),
        ('Medical', 'Medical Leave'),
        ('Earned', 'Earned Leave'),
        ('OD', 'On Other Duty'),
        ('Special', 'Special Casual Leave'),
    ]
    
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]
    
    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='leave_requests')
    leave_type = models.CharField(max_length=20, choices=LEAVE_TYPES)
    start_date = models.DateField()
    end_date = models.DateField()
    reason = models.TextField()
    document = models.FileField(
        upload_to=staff_leave_document_path,
        blank=True,
        null=True,
        help_text="Required for Medical Leave and On Other Duty",
        validators=[validate_file_size]
    )
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    rejection_reason = models.TextField(blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.staff.name} - {self.get_leave_type_display()} ({self.status})"

class News(models.Model):
    TARGET_CHOICES = [
        ('All', 'All'),
        ('Staff', 'Staff Only'),
        ('Student', 'Student Only'),
    ]
    
    content = models.TextField()
    link = models.URLField(blank=True, null=True, help_text="Optional link to external resource")
    date = models.DateTimeField(auto_now_add=True)
    target = models.CharField(max_length=20, choices=TARGET_CHOICES, default='All')
    start_date = models.DateField(null=True, blank=True, help_text="Date when this announcement should start showing")
    end_date = models.DateField(null=True, blank=True, help_text="Date when this announcement should stop showing")
    is_active = models.BooleanField(default=True)
    
    # Document upload
    document = models.FileField(
        upload_to=news_documents_path,
        blank=True,
        null=True,
        help_text="Upload a document (PDF, DOC, etc.) related to this announcement"
    )
    
    # NEW gif indicator dates
    new_gif_start_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date when the NEW indicator should start showing"
    )
    new_gif_end_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date when the NEW indicator should stop showing (must not exceed news end date)"
    )

    class Meta:
        ordering = ['-date']
        verbose_name_plural = "News & Announcements"
    
    def clean(self):
        """Validate NEW gif dates."""
        from django.core.exceptions import ValidationError
        
        # Validate NEW gif end date doesn't exceed news end date
        if self.new_gif_end_date and self.end_date:
            if self.new_gif_end_date > self.end_date:
                raise ValidationError({
                    'new_gif_end_date': 'NEW indicator end date cannot exceed the news end date.'
                })
        
        # Validate gif start date is before end date
        if self.new_gif_start_date and self.new_gif_end_date:
            if self.new_gif_start_date > self.new_gif_end_date:
                raise ValidationError({
                    'new_gif_end_date': 'NEW indicator end date must be after start date.'
                })
    
    def should_show_new_indicator(self):
        """Check if NEW gif should be displayed."""
        from django.utils import timezone
        today = timezone.now().date()
        
        if not self.new_gif_start_date or not self.new_gif_end_date:
            return False
        
        return self.new_gif_start_date <= today <= self.new_gif_end_date

    def __str__(self):
        return f"{self.date} - {self.target}: {self.content[:30]}..."


class AuditLog(models.Model):
    """Stores audit trail for admin and application actions (logins, edits, etc.)."""
    ACTION_CHOICES = [
        ('login', 'Login'),
        ('logout', 'Logout'),
        ('create', 'Create'),
        ('update', 'Update'),
        ('delete', 'Delete'),
        ('view', 'View'),
        ('other', 'Other'),
    ]
    ACTOR_TYPE_CHOICES = [
        ('admin', 'Admin'),
        ('staff', 'Staff'),
        ('student', 'Student'),
        ('system', 'System'),
    ]
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES, default='other', db_index=True)
    actor_type = models.CharField(max_length=20, choices=ACTOR_TYPE_CHOICES, blank=True)
    actor_id = models.CharField(max_length=100, blank=True, help_text="Staff ID, roll no, or username")
    actor_name = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=500, blank=True)
    object_type = models.CharField(max_length=100, blank=True, help_text="e.g. Staff, Student, News")
    object_id = models.CharField(max_length=100, blank=True)
    message = models.TextField(blank=True)
    extra_data = models.JSONField(null=True, blank=True)

    class Meta:
        ordering = ['-timestamp']
        verbose_name = 'Audit Log'
        verbose_name_plural = 'Audits / Logs'

    def __str__(self):
        return f"{self.timestamp} | {self.get_action_display()} | {self.actor_type}:{self.actor_id or '—'} | {self.message[:50] or '—'}"


class ConferenceParticipation(models.Model):
    staff = models.ManyToManyField(Staff, related_name='conferences', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_conferences')
    students = models.ManyToManyField('students.Student', blank=True, related_name='scholar_m2m_conferences')
    national_international = models.CharField(max_length=20, choices=[('National', 'National'), ('International', 'International')], default='National')
    participation_type = models.CharField(max_length=20, choices=[('Presented', 'Presented'), ('Attended', 'Attended')], default='Presented')
    author_name = models.CharField(max_length=255, blank=True)
    year_of_publication = models.CharField(max_length=20, blank=True)
    title_of_paper = models.CharField(max_length=500, blank=True)
    title_of_proceedings = models.CharField(max_length=500, blank=True)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    location = models.CharField(max_length=255, blank=True)
    page_numbers_from = models.CharField(max_length=50, blank=True)
    page_numbers_to = models.CharField(max_length=50, blank=True)
    place_of_publication = models.CharField(max_length=255, blank=True)
    publisher_proceedings = models.CharField(max_length=500, blank=True)
    supporting_document = models.FileField(
        upload_to=staff_conference_document_path,
        blank=True,
        null=True,
        help_text="Upload Certificate/Paper",
        validators=[validate_file_size]
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title_of_paper} ({self.year_of_publication})"

    @property
    def mla_format(self):
        parts = []
        if self.author_name:
            parts.append(f"{self.author_name.strip()},")
        if self.title_of_paper:
            title = self.title_of_paper.strip()
            if not title.endswith('.'):
                title += '.'
            parts.append(f'"{title}"')
        if self.title_of_proceedings:
            parts.append(f"{self.title_of_proceedings.strip()},")
            
        date_str = ""
        if self.date_from:
            date_str += self.date_from.strftime("%b %Y")
        elif self.year_of_publication:
            date_str += self.year_of_publication.strip()
        if date_str:
            parts.append(f"{date_str.strip()},")
            
        if self.page_numbers_from and self.page_numbers_to:
            parts.append(f"pp. {self.page_numbers_from.strip()}-{self.page_numbers_to.strip()}.")
        elif self.page_numbers_from:
            parts.append(f"p. {self.page_numbers_from.strip()}.")
            
        if self.year_of_publication:
            parts.append(f"{self.year_of_publication.strip()}.")
            
        return " ".join(parts)

class JournalPublication(models.Model):
    staff = models.ManyToManyField(Staff, related_name='journals', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_journals')
    students = models.ManyToManyField('students.Student', blank=True, related_name='scholar_m2m_journals')
    national_international = models.CharField(max_length=20, choices=[('National', 'National'), ('International', 'International')], default='National')
    published_month = models.CharField(max_length=20, blank=True)
    published_year = models.CharField(max_length=20, blank=True)
    author_name = models.CharField(max_length=255, blank=True)
    title_of_paper = models.CharField(max_length=500)
    journal_name = models.CharField(max_length=500)
    volume_number = models.CharField(max_length=50, blank=True)
    issue_number = models.CharField(max_length=50, blank=True)
    year_of_publication_doi = models.CharField(max_length=255, blank=True)
    page_numbers_from = models.CharField(max_length=50, blank=True)
    page_numbers_to = models.CharField(max_length=50, blank=True)
    supporting_document = models.FileField(
        upload_to=staff_journal_document_path,
        blank=True,
        null=True,
        help_text="Upload Paper Copy",
        validators=[validate_file_size]
    )
    is_scopus = models.BooleanField(default=False, verbose_name="SCOPUS")
    is_wos = models.BooleanField(default=False, verbose_name="WOS")
    is_sci = models.BooleanField(default=False, verbose_name="SCI")
    is_scie = models.BooleanField(default=False, verbose_name="SCIE")
    is_ugc = models.BooleanField(default=False, verbose_name="UGC")
    created_at = models.DateTimeField(auto_now_add=True)

    def get_journal_types(self):
        types = []
        if self.is_scopus: types.append("SCOPUS")
        if self.is_wos: types.append("WOS")
        if self.is_sci: types.append("SCI")
        if self.is_scie: types.append("SCIE")
        if self.is_ugc: types.append("UGC")
        return types

    def __str__(self):
        return f"{self.title_of_paper} - {self.journal_name}"

    @property
    def mla_format(self):
        parts = []
        if self.author_name:
            parts.append(f"{self.author_name.strip()},")
        if self.title_of_paper:
            title = self.title_of_paper.strip()
            if not title.endswith('.'):
                title += '.'
            parts.append(f'"{title}"')
        if self.journal_name:
            parts.append(f"{self.journal_name.strip()},")
        if self.volume_number:
            parts.append(f"Volume {self.volume_number.strip()},")
        if self.issue_number:
            parts.append(f"Number {self.issue_number.strip()},")
        
        date_str = ""
        if self.published_month:
            date_str += f"{self.published_month.strip()} "
        if self.published_year:
            date_str += f"{self.published_year.strip()}"
        if date_str:
            parts.append(f"{date_str.strip()},")
            
        if self.page_numbers_from and self.page_numbers_to:
            parts.append(f"pp. {self.page_numbers_from.strip()}-{self.page_numbers_to.strip()}.")
        elif self.page_numbers_from:
            parts.append(f"p. {self.page_numbers_from.strip()}.")
            
        if self.published_year:
            parts.append(f"{self.published_year.strip()}.")
            
        return " ".join(parts)

class BookPublication(models.Model):
    staff = models.ManyToManyField(Staff, related_name='books', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_books')
    students = models.ManyToManyField('students.Student', blank=True, related_name='scholar_m2m_books')
    type = models.CharField(max_length=20, choices=[('Book', 'Book'), ('Popular Article', 'Popular Article')], default='Book')
    author_name = models.CharField(max_length=255, blank=True)
    title_of_book = models.CharField(max_length=500)
    publisher_name = models.CharField(max_length=255, blank=True)
    publisher_address = models.TextField(blank=True)
    isbn_issn_number = models.CharField(max_length=100, blank=True)
    page_numbers_from = models.CharField(max_length=50, blank=True)
    page_numbers_to = models.CharField(max_length=50, blank=True)
    month_of_publication = models.CharField(max_length=20, blank=True)
    year_of_publication = models.CharField(max_length=20, blank=True)
    url_address = models.URLField(blank=True, null=True)
    supporting_document = models.FileField(
        upload_to=staff_book_document_path,
        blank=True,
        null=True,
        help_text="Upload Cover Page/Proof",
        validators=[validate_file_size]
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title_of_book} ({self.type})"

    @property
    def mla_format(self):
        parts = []
        if self.author_name:
            parts.append(f"{self.author_name.strip()},")
        if self.title_of_book:
            title = self.title_of_book.strip()
            if not title.endswith('.'):
                title += '.'
            parts.append(f'"{title}"')
        if self.publisher_name:
            parts.append(f"{self.publisher_name.strip()},")
        if self.publisher_address:
            parts.append(f"{self.publisher_address.strip()},")
            
        date_str = ""
        if self.month_of_publication:
            date_str += f"{self.month_of_publication.strip()} "
        if self.year_of_publication:
            date_str += f"{self.year_of_publication.strip()}"
        if date_str:
            parts.append(f"{date_str.strip()},")
            
        if self.page_numbers_from and self.page_numbers_to:
            parts.append(f"pp. {self.page_numbers_from.strip()}-{self.page_numbers_to.strip()}.")
        elif self.page_numbers_from:
            parts.append(f"p. {self.page_numbers_from.strip()}.")
            
        if self.year_of_publication:
            parts.append(f"{self.year_of_publication.strip()}.")
            
        return " ".join(parts)


class StaffPatent(models.Model):
    PATENT_TYPE_CHOICES = [
        ('Indian', 'Indian'),
        ('International', 'International'),
    ]
    STATUS_CHOICES = [
        ('Applied', 'Applied'),
        ('Published', 'Published'),
        ('Granted', 'Granted'),
    ]

    staff = models.ManyToManyField(Staff, related_name='patents', blank=True)
    student = models.ForeignKey('students.Student', on_delete=models.SET_NULL, null=True, blank=True, related_name='scholar_patents')
    students = models.ManyToManyField('students.Student', blank=True, related_name='scholar_m2m_patents')
    title = models.CharField(max_length=500, verbose_name='Title of Invention')
    application_number = models.CharField(max_length=100, blank=True, verbose_name='Application Number')
    patent_type = models.CharField(max_length=20, choices=PATENT_TYPE_CHOICES, default='Indian', verbose_name='Patent Type')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Applied', verbose_name='Status')
    application_year = models.CharField(max_length=10, blank=True, verbose_name='Year of Application')
    grant_year = models.CharField(max_length=10, blank=True, verbose_name='Year of Grant (if Granted)')
    inventors = models.CharField(max_length=500, blank=True, verbose_name='Inventor Names (auto-generated)')
    funding_agency = models.CharField(max_length=255, blank=True, verbose_name='Funding Agency (if any)')
    description = models.TextField(blank=True, verbose_name='Brief Description')
    supporting_document = models.FileField(
        upload_to=staff_patent_document_path,
        blank=True,
        null=True,
        help_text='Upload Patent Certificate / Filing Receipt (Max 100KB)',
        validators=[validate_file_size]
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-application_year', '-created_at']

    def __str__(self):
        return f"{self.title} [{self.patent_type} · {self.status}]"


class MailLog(models.Model):
    """Tracks email notifications sent to parents/students."""
    student = models.ForeignKey('students.Student', on_delete=models.CASCADE, related_name='mail_logs')
    staff = models.ForeignKey(Staff, on_delete=models.SET_NULL, null=True, blank=True)
    remark_type = models.CharField(max_length=100, default='Attendance Deficit')
    month = models.CharField(max_length=20)
    year = models.CharField(max_length=4)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-sent_at']

    def __str__(self):
        return f"Mail to {self.student.student_name} ({self.remark_type}) - {self.sent_at}"


class ClassSubstitutionRequest(models.Model):
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled')
    ]
    
    ATTENDANCE_OPTION_CHOICES = [
        ('WITH_ATTENDANCE', 'With Attendance (Credited to Temp Staff)'),
        ('WITHOUT_ATTENDANCE', 'Without Attendance (Credited to Primary Subject Staff)'),
    ]

    requester = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='substitution_requests_made')
    substitute = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='substitution_requests_received')
    
    date = models.DateField()
    period = models.IntegerField(help_text="1 to 7")
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    
    # Optional link to leave request
    leave_request = models.ForeignKey('StaffLeaveRequest', on_delete=models.SET_NULL, null=True, blank=True)
    
    attendance_option = models.CharField(
        max_length=20,
        choices=ATTENDANCE_OPTION_CHOICES,
        default='WITH_ATTENDANCE',
        help_text="Specifies whether attendance credit goes to temp staff or primary subject staff."
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    rejection_reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-date', 'period']
        unique_together = ('requester', 'date', 'period')

    def __str__(self):
        return f"{self.requester.name} -> {self.substitute.name} on {self.date} (P{self.period})"


class StaffHourSwapRequest(models.Model):
    SWAP_TYPE_CHOICES = [
        ('temporary', 'Temporary (Single Date)'),
        ('permanent', 'Permanent (Weekly Timetable)'),
    ]

    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]
    
    ATTENDANCE_CREDIT_CHOICES = [
        ('SWAPPED_TEACHER', 'Swapped Staff gets Attendance Credit'),
        ('PRIMARY_TEACHER', 'Primary Subject Staff retains Credit'),
    ]

    swap_type = models.CharField(max_length=20, choices=SWAP_TYPE_CHOICES, default='temporary')

    requester = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='hour_swaps_requested')
    target_staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='hour_swaps_received')
    
    requester_date = models.DateField(null=True, blank=True, help_text="Date of requester's period to give up")
    requester_day = models.CharField(max_length=15, blank=True, null=True, help_text="Day of week for requester's period")
    requester_period = models.IntegerField(help_text="Requester's period (1-7)")
    requester_subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='swap_requester_subjects')
    requester_timetable = models.ForeignKey(Timetable, on_delete=models.SET_NULL, null=True, blank=True, related_name='permanent_swaps_as_requester')
    
    target_date = models.DateField(null=True, blank=True, help_text="Date of target staff's period to take in exchange")
    target_day = models.CharField(max_length=15, blank=True, null=True, help_text="Day of week for target staff's period")
    target_period = models.IntegerField(help_text="Target staff's period (1-7)")
    target_subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='swap_target_subjects')
    target_timetable = models.ForeignKey(Timetable, on_delete=models.SET_NULL, null=True, blank=True, related_name='permanent_swaps_as_target')

    academic_year = models.CharField(max_length=20, blank=True, null=True)
    semester = models.IntegerField(blank=True, null=True)
    batch = models.CharField(max_length=10, blank=True, null=True)
    
    reason = models.TextField(blank=True, null=True, help_text="Reason for requesting swap")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    rejection_reason = models.TextField(blank=True, null=True)
    
    attendance_credit = models.CharField(
        max_length=30,
        choices=ATTENDANCE_CREDIT_CHOICES,
        default='SWAPPED_TEACHER'
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-requester_date', 'requester_period']

    def __str__(self):
        if self.swap_type == 'permanent':
            return (
                f"Permanent Swap (Sem {self.semester}: "
                f"{self.requester.name} {self.requester_day} P{self.requester_period} <-> "
                f"{self.target_staff.name} {self.target_day} P{self.target_period}) [{self.status}]"
            )
        return f"Swap ({self.requester.name} P{self.requester_period} [{self.requester_date}] <-> {self.target_staff.name} P{self.target_period} [{self.target_date}]) [{self.status}]"




DEFAULT_DEPARTMENT_TASKS = [
    (1, "Department Administration", "Administration"),
    (2, "Board of Studies", "Academic & Governance"),
    (3, "Department Advisory Committee (Retd. Staff)", "Governance & Advisory"),
    (4, "All India Council for Technical Education (AICTE)", "Accreditation & Approvals"),
    (5, "Internal Quality Assurance Cell (IQAC)", "Quality Assurance"),
    (6, "National Assessment and Accreditation Council (NAAC)", "Accreditation & Approvals"),
    (7, "National Board of Accreditation (NBA)", "Accreditation & Approvals"),
    (8, "Department Research Committee (DRC)", "Research & Higher Studies"),
    (9, "Department Planning Board", "Administration & Planning"),
    (10, "Curriculum and Syllabus", "Curriculum & Academics"),
    (11, "Timetable", "Academic Management"),
    (12, "Value Added Course (VAC)", "Curriculum & Academics"),
    (13, "SWAYAM Courses", "Online & E-Learning"),
    (14, "I Year – Department Coordinator", "Academic Coordination"),
    (15, "2025 – 2029 Batch Class in Charge", "Class Incharge"),
    (16, "2024 – 2028 Batch Class in Charge", "Class Incharge"),
    (17, "2023 – 2027 Batch Class in Charge", "Class Incharge"),
    (18, "Class Monitoring Committee", "Student Affairs"),
    (19, "Research Activities and PhD Programme Coordination", "Research & Higher Studies"),
    (20, "Students Attendance and Remedial Coaching", "Student Support"),
    (21, "Mentor - Mentee", "Student Support & Counseling"),
    (22, "Continuous Assessment Test (CAT)", "Examinations & Assessment"),
    (23, "University Examinations", "Examinations & Assessment"),
    (24, "Placement Activities", "Career & Placement"),
    (25, "Career Guidance & Counselling", "Career & Placement"),
    (26, "Skill Development", "Student Support"),
    (27, "Internship Activities", "Career & Placement"),
    (28, "Institution of Engineers - India (IEI) Association", "Professional Societies"),
    (29, "Alumni Association", "Alumni & Outreach"),
    (30, "Institution Innovation Council (IIC)", "Innovation & Entrepreneurship"),
    (31, "Sports and Games Activities", "Student Co-Curricular"),
    (32, "Website & Social Media Maintenance", "IT & Infrastructure"),
    (33, "Laboratory Maintenance & Incharges", "IT & Infrastructure"),
    (34, "Professional Societies & Student Chapters", "Professional Societies"),
    (35, "Entrepreneurship Development Cell (EDC)", "Innovation & Entrepreneurship"),
    (36, "Higher Education Cell", "Research & Higher Studies"),
    (37, "Discipline & Anti-Ragging Committee", "Student Welfare & Conduct"),
    (38, "Red Cross / NSS / Social Service", "Student Co-Curricular"),
    (39, "Women Empowerment Cell", "Student Welfare & Conduct"),
    (40, "Consultancy & Testing Services", "Industry & Consultancy"),
    (41, "Industry Institute Interaction Cell (IIIC)", "Industry & Consultancy"),
    (42, "Prevention of Sexual Harassment", "Student Welfare & Conduct"),
    (43, "Help Desk", "Administration & Support"),
    (44, "Staff Welfare Committee", "Staff Welfare & Development"),
    (45, "Staff Professional Development Committee", "Staff Welfare & Development"),
    (46, "Budget", "Finance & Maintenance"),
    (47, "Department Fund Maintenance", "Finance & Maintenance"),
    (48, "RUSA Library Grant for Book Purchase", "Library & Learning Resources"),
    (49, "Stock Maintenance", "Finance & Maintenance"),
    (50, "Infrastructure & Facilities Management", "IT & Infrastructure"),
    (51, "Classroom Maintenance", "IT & Infrastructure"),
    (52, "Department File Maintenance", "Administration & Support"),
    (53, "Annual Report Preparation and Maintenance", "Administration & Support"),
    (54, "Class Committee Arrangements, Staff Meeting Arrangements, Minutes of Meeting Preparation and Maintenance", "Administration & Support"),
    (55, "Magazine Preparation", "Publications & Media"),
    (56, "Pledge Coordination", "Student Co-Curricular"),
    (57, "Cultural & Festivals", "Student Co-Curricular"),
    (58, "Literary Activities", "Student Co-Curricular")
]


class DepartmentTask(models.Model):
    task_number = models.IntegerField(
        unique=True,
        blank=True,
        null=True,
        help_text="Task number e.g. 1, 2, 3... (Leave blank to automatically assign the next number)"
    )
    name = models.CharField(max_length=255, verbose_name="Task / Role Name")

    category = models.CharField(max_length=100, default="Department Administration", blank=True)
    assigned_staff = models.ManyToManyField(
        Staff,
        blank=True,
        related_name='assigned_department_tasks',
        verbose_name="Assigned Staff Members"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['task_number']
        verbose_name = "Department Task / Role"
        verbose_name_plural = "Department Tasks & Roles"

    def __str__(self):
        return f"{self.task_number}. {self.name}"

    def save(self, *args, **kwargs):
        if not self.task_number:
            from django.db.models import Max
            max_num = DepartmentTask.objects.aggregate(Max('task_number'))['task_number__max'] or 0
            self.task_number = max_num + 1
        super().save(*args, **kwargs)

    @property
    def assigned_staff_count(self):
        return self.assigned_staff.count()

    @property
    def assigned_staff_names_display(self):
        names = [s.name for s in self.assigned_staff.all()]
        return ", ".join(names) if names else "Unassigned"

    @classmethod
    def seed_default_tasks(cls):
        """Ensures all default 58 tasks exist in the database."""
        for num, name, cat in DEFAULT_DEPARTMENT_TASKS:
            cls.objects.get_or_create(
                task_number=num,
                defaults={'name': name, 'category': cat}
            )


class AcademicCalendarOverride(models.Model):
    DAY_TYPE_CHOICES = [
        ('Holiday', 'Holiday'),
        ('WorkingDay', 'Working Day (Day Order)'),
    ]
    DAY_ORDER_CHOICES = [
        ('Monday', 'Monday Order'),
        ('Tuesday', 'Tuesday Order'),
        ('Wednesday', 'Wednesday Order'),
        ('Thursday', 'Thursday Order'),
        ('Friday', 'Friday Order'),
    ]
    SEMESTER_TYPE_CHOICES = [
        ('All', 'All'),
        ('Odd', 'Odd Semester'),
        ('Even', 'Even Semester'),
    ]

    date = models.DateField(unique=True)
    day_type = models.CharField(max_length=20, choices=DAY_TYPE_CHOICES, default='Holiday')
    day_order = models.CharField(
        max_length=20,
        choices=DAY_ORDER_CHOICES,
        blank=True,
        null=True,
        help_text="Effective Day Order for timetable (e.g. Monday Order for a working Saturday)"
    )
    title = models.CharField(
        max_length=200,
        blank=True,
        default='',
        help_text="e.g. Commencement of Even Semester, Holiday, National Energy Conservation Day"
    )
    description = models.TextField(blank=True, null=True)
    academic_year = models.CharField(max_length=20, blank=True, default='2026-2027', db_index=True)
    semester_type = models.CharField(max_length=10, choices=SEMESTER_TYPE_CHOICES, default='All')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['date']
        verbose_name = "Academic Calendar Entry"
        verbose_name_plural = "Academic Calendar Entries"

    def __str__(self):
        label = self.title or ('Holiday' if self.day_type == 'Holiday' else 'Instructional Day')
        if self.day_type == 'Holiday':
            return f"Holiday on {self.date}: {label}"
        order_str = f" ({self.day_order} Order)" if self.day_order else ""
        return f"Working Day on {self.date}{order_str}: {label}"


class StaffNotification(models.Model):
    NOTIFICATION_TYPES = [
        ('hour_swap', 'Mutual Hour Swap'),
        ('permanent_swap', 'Permanent Timetable Swap'),
        ('substitution', 'Class Substitution'),
        ('leave', 'Leave Request'),
        ('bonafide', 'Bonafide Certificate'),
        ('document', 'Document Request'),
        ('portfolio', 'Portfolio Approval'),
        ('general', 'General Notification'),
    ]

    staff = models.ForeignKey(Staff, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=255)
    message = models.TextField()
    notification_type = models.CharField(max_length=50, choices=NOTIFICATION_TYPES, default='general')
    url = models.CharField(max_length=500, blank=True, null=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.staff.name} - {self.title}"




