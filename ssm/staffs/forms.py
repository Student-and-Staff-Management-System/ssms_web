from django import forms
from django.core.validators import RegexValidator
from .models import Staff
import datetime

# Common Validators
alpha_space_validator = RegexValidator(r'^[a-zA-Z\s\.]+$', "Name must contain only letters, dots and spaces.")
alphanumeric_validator = RegexValidator(r'^[a-zA-Z0-9]*$', "Must be alphanumeric.")

class StaffRegistrationForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput)
    
    # Strict Field Validators
    name = forms.CharField(validators=[alpha_space_validator])
    initial = forms.CharField(validators=[alpha_space_validator], required=False)
    
    date_of_birth = forms.DateField(required=True, widget=forms.DateInput(attrs={'type': 'date'}))
    date_of_joining = forms.DateField(required=True, widget=forms.DateInput(attrs={'type': 'date'}))

    mobile_number = forms.CharField(max_length=15, required=True, widget=forms.TextInput(attrs={'placeholder': '10-digit number'}))
    address = forms.CharField(required=True, widget=forms.Textarea(attrs={'rows': 3}))

    class Meta:
        model = Staff
        fields = [
            'staff_id', 'name', 'initial', 'email', 'password', 'photo',
            'salutation', 'date_of_birth', 'date_of_joining', 'mobile_number', 'address'
        ]

    def clean_staff_id(self):
        staff_id = self.cleaned_data.get('staff_id')
        qs = Staff.objects.filter(staff_id=staff_id)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError(f"A staff member with ID '{staff_id}' already exists.")
        # Optional: Force ID format (e.g. STF-001) if required, assuming free text for now but alphanumeric check good?
        # if not staff_id.isalnum(): raise forms.ValidationError("Staff ID must be alphanumeric.")
        return staff_id

    def clean_email(self):
        email = self.cleaned_data.get('email')
        qs = Staff.objects.filter(email=email)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("This email is already registered.")
        return email

    def clean_password(self):
        password = self.cleaned_data.get('password')
        if len(password) < 6:
            raise forms.ValidationError("Password must be at least 6 characters long.")
        return password

    def clean(self):
        cleaned_data = super().clean()
        dob = cleaned_data.get('date_of_birth')
        doj = cleaned_data.get('date_of_joining')

        if dob:
            age = (datetime.date.today() - dob).days / 365.25
            if age < 18:
                self.add_error('date_of_birth', "Staff must be at least 18 years old.")
        
        if dob and doj and doj < dob:
            self.add_error('date_of_joining', "Date of Joining cannot be before Date of Birth.")

        return cleaned_data

    def save(self, commit=True):
        staff = super().save(commit=False)
        staff.set_password(self.cleaned_data["password"])
        if commit:
            staff.save()
        return staff

from .models import StaffLeaveRequest

class StaffLeaveRequestForm(forms.ModelForm):
    class Meta:
        model = StaffLeaveRequest
        fields = ['leave_type', 'start_date', 'end_date', 'reason', 'document']
        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date'}),
            'end_date': forms.DateInput(attrs={'type': 'date'}),
            'reason': forms.Textarea(attrs={'rows': 3, 'placeholder': 'Reason for leave...'}),
        }
    
    def __init__(self, *args, **kwargs):
        self.staff = kwargs.pop('staff', None)
        super(StaffLeaveRequestForm, self).__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        start = cleaned_data.get('start_date')
        end = cleaned_data.get('end_date')
        leave_type = cleaned_data.get('leave_type')
        document = cleaned_data.get('document')
        
        if start and end:
            if end < start:
                self.add_error('end_date', "End date cannot be before start date.")
            
            requested_days = (end - start).days + 1
            
            # Document Validation
            if leave_type in ['Medical', 'OD'] and not document:
                self.add_error('document', f"Document is required for {dict(StaffLeaveRequest.LEAVE_TYPES).get(leave_type)}.")

            # Leave Limit Validation
            if self.staff:
                # Calculate Academic Year Start (January 1st) - Calendar Year Update
                today = datetime.date.today()
                ay_start = datetime.date(today.year, 1, 1)
                
                limits = {
                    'CL': 12,
                    'Religious': 3,
                    'Special': 15
                }
                
                if leave_type in limits:
                    limit = limits[leave_type]
                    # Fetch approved/pending leaves of this type in this AY
                    existing_leaves = StaffLeaveRequest.objects.filter(
                        staff=self.staff,
                        leave_type=leave_type,
                        status__in=['Approved', 'Pending'],
                        start_date__gte=ay_start
                    )
                    
                    total_days_taken = 0
                    for leave in existing_leaves:
                        days = (leave.end_date - leave.start_date).days + 1
                        total_days_taken += days
                        
                    if total_days_taken + requested_days > limit:
                         remaining = limit - total_days_taken
                         remaining = max(0, remaining)
                         leave_name = dict(StaffLeaveRequest.LEAVE_TYPES).get(leave_type)
                         raise forms.ValidationError(f"{leave_name} limit exceeded. You have {remaining} days remaining for this academic year. Requested: {requested_days} days.")
        
        return cleaned_data

from .models import StaffQualification, StaffPastDesignation, StaffMembership, StaffResearchProject, StaffNPTELCertificate

class StaffQualificationForm(forms.ModelForm):
    class Meta:
        model = StaffQualification
        fields = ['degree', 'specialization', 'university', 'year_completed', 'certificate']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['certificate'].required = True

class StaffPastDesignationForm(forms.ModelForm):
    is_present = forms.BooleanField(
        required=False,
        label='Currently holding this position (Present)',
        widget=forms.CheckboxInput(attrs={'id': 'id_is_present', 'onchange': 'toggleToDate(this)'})
    )
    
    class Meta:
        model = StaffPastDesignation
        fields = ['designation', 'from_date', 'to_date', 'order_img']
        widgets = {
            'from_date': forms.DateInput(attrs={'type': 'date'}),
            'to_date': forms.DateInput(attrs={'type': 'date', 'id': 'id_to_date'}),
        }
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['order_img'].required = True
        # Pre-check 'is_present' if to_date is null on an existing instance
        if self.instance and self.instance.pk and not self.instance.to_date:
            self.initial['is_present'] = True
        # Reorder fields: designation → from_date → is_present → to_date → order_img
        desired_order = ['designation', 'from_date', 'is_present', 'to_date', 'order_img']
        self.fields = {k: self.fields[k] for k in desired_order if k in self.fields}
    
    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get('is_present'):
            cleaned_data['to_date'] = None
        return cleaned_data

class StaffMembershipForm(forms.ModelForm):
    class Meta:
        model = StaffMembership
        fields = ['institute_name', 'membership_no', 'membership_type', 'year', 'month']


class StaffResearchProjectForm(forms.ModelForm):
    class Meta:
        model = StaffResearchProject
        fields = ['title', 'description', 'funded_by', 'funding_amount', 'supporting_document', 'status', 'start_date', 'end_date']
        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date'}),
            'end_date': forms.DateInput(attrs={'type': 'date'}),
            'description': forms.Textarea(attrs={'rows': 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['title'].required = True
        self.fields['funded_by'].required = True
        if not self.instance or not self.instance.pk:
            self.fields['supporting_document'].required = True


class StaffNPTELCertificateForm(forms.ModelForm):
    ALLOWED_EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}

    class Meta:
        model = StaffNPTELCertificate
        fields = ['course_name', 'mark', 'certificate_file']
        widgets = {
            'course_name': forms.TextInput(attrs={'placeholder': 'e.g. Cloud Computing'}),
            'mark': forms.NumberInput(attrs={'min': '0', 'max': '100', 'step': '0.01', 'placeholder': 'e.g. 85.50'}),
            'certificate_file': forms.ClearableFileInput(attrs={'accept': '.pdf,image/*'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['course_name'].required = True
        self.fields['mark'].required = True
        is_edit = bool(self.instance and self.instance.pk)
        self.fields['certificate_file'].required = not is_edit

    def clean_course_name(self):
        name = (self.cleaned_data.get('course_name') or '').strip()
        if not name:
            raise forms.ValidationError("Course / certificate name is required.")
        return name

    def clean_mark(self):
        mark = self.cleaned_data.get('mark')
        if mark is None:
            raise forms.ValidationError("Mark is required.")
        if mark < 0 or mark > 100:
            raise forms.ValidationError("Mark must be between 0 and 100.")
        return mark

    def clean_certificate_file(self):
        uploaded = self.cleaned_data.get('certificate_file')
        if uploaded and hasattr(uploaded, 'name'):
            import os
            ext = os.path.splitext(uploaded.name)[1].lower()
            if ext and ext not in self.ALLOWED_EXTENSIONS:
                raise forms.ValidationError("Upload a valid PDF or image file (.pdf, .png, .jpg, .jpeg, .webp).")
        return uploaded

