"""Public Certificate of Origin (design 3c).

  GET /api/batches/<batch_code>/certificate/   -> provenance certificate for a cleared lot

Public on purpose: anyone with a lot number can "read it back to the field". A lot only
gets a certificate once its lab report is CLEARED.
"""

from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from catalog.models import Batch


class CertificateOfOriginView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request, batch_code):
        try:
            batch = Batch.objects.select_related('lab_report', 'origin').get(
                batch_code=batch_code,
            )
        except Batch.DoesNotExist:
            return Response({'detail': 'Unknown lot.'}, status=404)

        report = getattr(batch, 'lab_report', None)
        if report is None or not report.is_cleared:
            # No certificate until the lot is lab-cleared.
            return Response({'detail': 'This lot has no cleared certificate.'}, status=404)

        origin = getattr(batch, 'origin', None)
        steps = [
            {'label': s.label, 'detail': s.detail, 'happened_on': s.happened_on}
            for s in batch.production_steps.all()
        ]

        moisture = report.moisture_pct
        return Response({
            'lot': batch.batch_code,
            'pressed_on': batch.manufactured_on,
            'best_before': report.best_before,
            'mill': origin.mill if origin else '',
            'farms': origin.farms if origin else '',
            'sulphur': report.sulphur_label,          # "Not detected"
            'moisture_pct': None if moisture is None else str(moisture),
            'lab': report.lab_name,
            'report_date': report.report_date,
            'fssai_licence': report.fssai_licence,
            'production_log': steps,
        })
