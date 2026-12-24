"""Compliance & traceability (design 3l admin lot record + 3c certificate of origin).

The lot is the spine of the whole brand promise. Three pieces hang off a Batch:
  - LabReport   : optional lab evidence (FSSAI/sulphur/moisture)
  - LotOrigin   : where it came from (mill + farms) — printed on the certificate
  - ProductionStep : the cane->block journey timeline

Business rule: lab evidence is currently independent from commerce sellability. A
cleared report is required before any of its facts are public, on the shop or on the
Certificate of Origin.
"""

from django.db import models

from catalog.models import Batch


class LabReport(models.Model):
    """Optional lab evidence; `is_cleared` controls what is public, never what is sold."""

    batch = models.OneToOneField(Batch, on_delete=models.CASCADE, related_name='lab_report')
    lab_name = models.CharField(max_length=120)               # "Envirocare Labs"
    report_date = models.DateField()
    sulphur_detected = models.BooleanField(default=False)     # design: "Sulphur Not detected"
    moisture_pct = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    best_before = models.DateField(null=True, blank=True)
    fssai_licence = models.CharField(max_length=30, blank=True)
    is_cleared = models.BooleanField(default=False)           # True once the lot passes

    def __str__(self):
        state = 'cleared' if self.is_cleared else 'pending'
        return f'{self.batch.batch_code} · {self.lab_name} · {state}'

    @property
    def sulphur_label(self):
        return 'Detected' if self.sulphur_detected else 'Not detected'


class LotOrigin(models.Model):
    """Provenance facts printed on the Certificate of Origin."""

    batch = models.OneToOneField(Batch, on_delete=models.CASCADE, related_name='origin')
    mill = models.CharField(max_length=160)                   # "Anakapalli, Andhra Pradesh"
    farms = models.CharField(max_length=255, blank=True)      # "Sattiraju · Bommu · Devi · Rao"

    def __str__(self):
        return f'{self.batch.batch_code} · {self.mill}'


class ProductionStep(models.Model):
    """One stop in the lot's making (design 3l production log)."""

    batch = models.ForeignKey(Batch, on_delete=models.CASCADE, related_name='production_steps')
    label = models.CharField(max_length=120)                  # "Nine-hour open-pan boil"
    detail = models.CharField(max_length=200, blank=True)     # "Nageshwara Rao, pan 2"
    happened_on = models.DateField()

    class Meta:
        ordering = ['happened_on']

    def __str__(self):
        return f'{self.batch.batch_code} · {self.label}'
