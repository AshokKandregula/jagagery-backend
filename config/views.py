"""Project-level views (those that belong to no single app)."""

import logging

from django.db import DatabaseError, connection
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from payments.reconcile_watch import is_reconcile_late

logger = logging.getLogger(__name__)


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


class HealthCheckView(APIView):
    """A yes-or-no question a monitor may ask without an account: 200 or 503."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def is_healthy(self) -> bool:
        raise NotImplementedError

    def answer(self):
        try:
            healthy = self.is_healthy()
        except DatabaseError as exc:
            # Django reports the 503 itself as an error; this adds the reason to the log.
            logger.warning('The database cannot be reached: %s', type(exc).__name__)
            healthy = False
        if healthy:
            return Response({'status': 'ok'})
        return Response({'status': 'failing'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


_health_check = inline_serializer(
    name='HealthCheck',
    fields={'status': serializers.CharField(help_text='"ok" with 200, "failing" with 503.')},
)


class ReadyView(HealthCheckView):
    """Whether this server can do its work: it reaches its database."""

    def is_healthy(self) -> bool:
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        return True

    @extend_schema(
        summary='Readiness check', responses={200: _health_check, 503: _health_check},
    )
    def get(self, request):
        return self.answer()


class JobsView(HealthCheckView):
    """Whether the payment check still runs. For a monitor outside the server."""

    def is_healthy(self) -> bool:
        return not is_reconcile_late()

    @extend_schema(
        summary='Scheduled work check', responses={200: _health_check, 503: _health_check},
    )
    def get(self, request):
        return self.answer()
