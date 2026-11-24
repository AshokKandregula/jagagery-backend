from django.contrib import admin

from .models import LabReport, LotOrigin, ProductionStep


@admin.register(LabReport)
class LabReportAdmin(admin.ModelAdmin):
    list_display = ['batch', 'lab_name', 'report_date', 'sulphur_label', 'is_cleared']
    list_filter = ['is_cleared', 'sulphur_detected']
    search_fields = ['batch__batch_code', 'lab_name', 'fssai_licence']


@admin.register(LotOrigin)
class LotOriginAdmin(admin.ModelAdmin):
    list_display = ['batch', 'mill', 'farms']
    search_fields = ['batch__batch_code', 'mill']


@admin.register(ProductionStep)
class ProductionStepAdmin(admin.ModelAdmin):
    list_display = ['batch', 'label', 'happened_on']
