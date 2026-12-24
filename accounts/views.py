"""Auth endpoints: request an OTP, verify it (with DPDP consent), read 'me', sign out.

Flow (design 3d/3j):
  1. POST /api/auth/otp/request/  {phone}                       -> we text a 6-digit code
  2. POST /api/auth/otp/verify/   {phone, code, consent_*}      -> returns an auth token
  3. GET  /api/auth/me/           (Authorization: Token <key>)  -> the logged-in customer
  4. POST /api/auth/sign-out/     (Authorization: Token <key>)  -> the token stops working
"""

import secrets

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import CustomerTokenAuthentication
from .client_address import client_address
from .models import AuthToken, ConsentRecord, Customer
from .serializers import (
    CustomerSerializer,
    OtpLimitErrorSerializer,
    OtpRequestSerializer,
    OtpSentSerializer,
    OtpVerifySerializer,
    SignedInSerializer,
    SignInErrorSerializer,
)
from .sign_in_codes import (
    CODE_LIFETIME,
    RESEND_WAIT,
    CodeRefused,
    TooManyCodes,
    send_new_code,
    use_code,
)
from .sms import SmsNotSent


class OtpRequestView(APIView):
    """Step 1: send a one-time code to a phone number."""

    authentication_classes = []
    permission_classes = [AllowAny]        # you must be able to call this before logging in

    @extend_schema(
        request=OtpRequestSerializer,
        responses={
            201: OtpSentSerializer, 400: SignInErrorSerializer,
            429: OtpLimitErrorSerializer, 503: SignInErrorSerializer,
        },
    )
    def post(self, request):
        serializer = OtpRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            send_new_code(serializer.validated_data['phone'], client_address(request))
        except TooManyCodes as limit:
            body = OtpLimitErrorSerializer({'detail': str(limit), 'retry_after': limit.retry_after})
            return Response(body.data, status=status.HTTP_429_TOO_MANY_REQUESTS)
        except SmsNotSent as failure:
            return Response(
                {'detail': str(failure)}, status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        body = OtpSentSerializer({
            'detail': 'OTP sent.',
            'expires_in': CODE_LIFETIME.total_seconds(),
            'resend_in': RESEND_WAIT.total_seconds(),
        })
        return Response(body.data, status=status.HTTP_201_CREATED)


class OtpVerifyView(APIView):
    """Step 2: check the code, capture consent, create/find the customer, return a token."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        request=OtpVerifySerializer,
        responses={200: SignedInSerializer, 400: SignInErrorSerializer},
    )
    def post(self, request):
        serializer = OtpVerifySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        # DPDP: no fulfilment consent -> we cannot store the number or fulfil orders.
        if not data['consent_fulfilment']:
            return Response(
                {'detail': 'Consent to order fulfilment is required to continue.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            use_code(data['phone'], data['code'])
        except CodeRefused as refusal:
            return Response({'detail': str(refusal)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # get_or_create: returning customers keep their record; new numbers get one.
            customer, _created = Customer.objects.get_or_create(phone=data['phone'])
            # Record BOTH consents as separate, timestamped rows (DPDP evidence).
            ConsentRecord.objects.create(
                customer=customer, purpose=ConsentRecord.Purpose.FULFILMENT, granted=True,
            )
            ConsentRecord.objects.create(
                customer=customer, purpose=ConsentRecord.Purpose.MARKETING,
                granted=data['consent_marketing'],
            )
            token = AuthToken.objects.create(key=secrets.token_hex(20), customer=customer)
        return Response(SignedInSerializer({'token': token.key, 'customer': customer}).data)


class MeView(APIView):
    """Step 3: return the currently-authenticated customer (proves the token works)."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: CustomerSerializer})
    def get(self, request):
        # request.user is the Customer our token authentication attached.
        return Response(CustomerSerializer(request.user).data)


class SignOutView(APIView):
    """End this session. The customer's other devices stay signed in."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        request.auth.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
