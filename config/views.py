"""Project-level views (those that belong to no single app)."""

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .seller import SellerSerializer, seller_facts


class HealthView(APIView):
    """Liveness probe: answers 200 while the API process is up.

    It deliberately does not touch the database, so it stays fast and never
    fails because of something a restart of this process would not fix.
    """

    # Monitors have no account, and a stale token must not turn "up" into 401,
    # so authentication is skipped entirely rather than merely made optional.
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        summary='Liveness check',
        responses=inline_serializer(
            name='Health',
            fields={'status': serializers.CharField(help_text='Always "ok" when the API is up.')},
        ),
    )
    def get(self, request):
        return Response({'status': 'ok'})


class SellerView(APIView):
    """Facts about the shop for the product page and the help pages."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(responses=SellerSerializer)
    def get(self, request):
        return Response(SellerSerializer(seller_facts()).data)
