"""Auth endpoints: request an OTP, verify it (with DPDP consent), and read 'me'.

Flow (design 3d/3j):
  1. POST /api/auth/otp/request/  {phone}                       -> we text a 6-digit code
  2. POST /api/auth/otp/verify/   {phone, code, consent_*}      -> returns an auth token
  3. GET  /api/auth/me/           (Authorization: Token <key>)  -> the logged-in customer
"""

import secrets
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .authentication import CustomerTokenAuthentication
from .models import AuthToken, ConsentRecord, Customer, OtpCode
from .serializers import CustomerSerializer, OtpRequestSerializer, OtpVerifySerializer

OTP_TTL_MINUTES = 5   # a code is valid for 5 minutes


def _is_six_digits(code: str) -> bool:
    return len(code) == 6 and code.isascii() and code.isdigit()


class OtpRequestView(APIView):
    """Step 1: generate a one-time code for a phone number."""

    permission_classes = [AllowAny]        # you must be able to call this before logging in

    @extend_schema(request=OtpRequestSerializer, responses={201: None})
    def post(self, request):
        serializer = OtpRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)      # 400 automatically if phone missing
        phone = serializer.validated_data['phone']

        # A cryptographically-random 6-digit code, zero-padded (e.g. '004173').
        code = f'{secrets.randbelow(1_000_000):06d}'
        OtpCode.objects.create(
            phone=phone,
            code=code,
            expires_at=timezone.now() + timedelta(minutes=OTP_TTL_MINUTES),
        )
        # TODO(fulfilment epic): actually send `code` via an SMS/WhatsApp provider.
        # For now it lives only in the database; tests read it from there.
        return Response(
            {'detail': 'OTP sent.', 'expires_in': OTP_TTL_MINUTES * 60},
            status=status.HTTP_201_CREATED,
        )


class OtpVerifyView(APIView):
    """Step 2: check the code, capture consent, create/find the customer, return a token."""

    permission_classes = [AllowAny]

    @extend_schema(request=OtpVerifySerializer, responses={200: CustomerSerializer})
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

        if settings.OTP_ACCEPT_ANY_CODE and _is_six_digits(data['code']):
            # TEMPORARY (development only, see settings.OTP_ACCEPT_ANY_CODE): no SMS is
            # sent yet, so any six-digit code signs in. Outstanding codes are burned so
            # none is left usable.
            OtpCode.objects.filter(phone=data['phone'], is_used=False).update(is_used=True)
        else:
            # Most recent unused code for this phone that matches what they typed.
            otp = (
                OtpCode.objects
                .filter(phone=data['phone'], code=data['code'], is_used=False)
                .first()   # model Meta orders newest-first
            )
            if otp is None or not otp.is_valid():
                return Response(
                    {'detail': 'Invalid or expired code.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            otp.is_used = True                   # burn the code so it can't be reused
            otp.save(update_fields=['is_used'])

        # get_or_create: returning customers keep their record; new numbers get one.
        customer, _created = Customer.objects.get_or_create(phone=data['phone'])

        # Record BOTH consents as separate, timestamped rows (DPDP evidence).
        ConsentRecord.objects.create(
            customer=customer,
            purpose=ConsentRecord.Purpose.FULFILMENT,
            granted=True,
        )
        ConsentRecord.objects.create(
            customer=customer,
            purpose=ConsentRecord.Purpose.MARKETING,
            granted=data['consent_marketing'],
        )

        # Mint an auth token (40 hex chars) and hand it back.
        token = AuthToken.objects.create(key=secrets.token_hex(20), customer=customer)
        return Response(
            {'token': token.key, 'customer': CustomerSerializer(customer).data},
            status=status.HTTP_200_OK,
        )


class MeView(APIView):
    """Step 3: return the currently-authenticated customer (proves the token works)."""

    authentication_classes = [CustomerTokenAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: CustomerSerializer})
    def get(self, request):
        # request.user is the Customer our token authentication attached.
        return Response(CustomerSerializer(request.user).data)
