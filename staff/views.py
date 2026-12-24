"""Staff API: sign in, read 'me', and run the orders queue.

Flow:
  1. POST /api/staff/auth/login/  {username, password}  -> {token, user}
  2. GET  /api/staff/auth/me/     (Authorization: Token <key>)  -> the staff user
  3. GET  /api/staff/orders/      -> EVERY customer's orders (the mill queue)
  4. PATCH /api/staff/orders/<id>/ {status}  -> advance an order's state
"""

import logging
import secrets
from datetime import timedelta

from django.contrib.auth import authenticate, get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Prefetch
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.authentication import CustomerTokenAuthentication
from catalog.models import Batch, InventoryItem, Product, ProductVariant
from catalog.serializers import ProductSerializer
from compliance.models import LabReport, LotOrigin, ProductionStep
from orders.models import Cancellation, Coupon, Order, WholesaleQuote
from payments.attention import payments_needing_attention
from payments.cancel import cancel_order
from payments.gateway import GatewayError
from payments.ledger import PaymentRefused
from payments.refunds import give_back, is_not_ours_to_keep, refund_order

from .authentication import StaffTokenAuthentication
from .models import StaffSignupGate, StaffToken
from .permissions import IsStaff
from .serializers import (
    StaffAuthResponseSerializer,
    StaffBatchSerializer,
    StaffCouponSerializer,
    StaffDetailSerializer,
    StaffDashboardSerializer,
    StaffInventorySerializer,
    StaffLabReportSerializer,
    StaffLotOriginSerializer,
    StaffLoginSerializer,
    StaffLotRecordSerializer,
    StaffOrderCancelSerializer,
    StaffOrderDetailSerializer,
    StaffOrderSerializer,
    StaffOrderStatusSerializer,
    StaffProductionStepSerializer,
    StaffProductCreateErrorSerializer,
    StaffProductCreateSerializer,
    StaffProductGstRateErrorSerializer,
    StaffProductGstRateSerializer,
    StaffRefundCreateSerializer,
    StaffRefundSerializer,
    StaffSignupErrorSerializer,
    StaffSignupSerializer,
    StaffUserSerializer,
    StaffWholesaleQuoteSerializer,
)


User = get_user_model()
logger = logging.getLogger(__name__)


class StaffAuthMixin:
    """Shared auth/permission config for staff CRUD viewsets.

    Accepting BOTH token schemes lets a signed-in customer get a clean 403 (not 401) —
    the same 401-vs-403 behaviour used by the orders queue.
    """

    authentication_classes = [StaffTokenAuthentication, CustomerTokenAuthentication]
    permission_classes = [IsStaff]


class StaffSignupView(APIView):
    """Claim the durable bootstrap and create exactly the first staff account."""

    permission_classes = [AllowAny]

    @staticmethod
    def registration_closed():
        return Response(
            {'detail': 'Staff registration is closed.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    @extend_schema(
        request=StaffSignupSerializer,
        responses={
            201: StaffAuthResponseSerializer,
            400: StaffSignupErrorSerializer,
            403: StaffDetailSerializer,
        },
    )
    def post(self, request):
        serializer = StaffSignupSerializer(data=request.data)

        try:
            with transaction.atomic():
                # A consumed gate is permanent, even if its original user was deleted.
                if StaffSignupGate.objects.filter(
                    pk=1, claimed_at__isnull=False,
                ).exists():
                    return self.registration_closed()

                # Upgrade/install safety: a staff user created outside this endpoint also
                # consumes the bootstrap before this request can create another one.
                if User.objects.filter(is_staff=True).exists():
                    StaffSignupGate.claim_once()
                    return self.registration_closed()

                serializer.is_valid(raise_exception=True)

                # One conditional UPDATE is the concurrency boundary. Exactly one request
                # changes NULL -> timestamp; all contenders receiving 0 rows return 403.
                if not StaffSignupGate.claim_once():
                    return self.registration_closed()

                # Close a narrow race with staff creation outside this endpoint.
                if User.objects.filter(is_staff=True).exists():
                    return self.registration_closed()

                user = serializer.save()
                token = StaffToken.objects.create(key=secrets.token_hex(20), user=user)
        except IntegrityError:
            # The transaction (including the gate claim) has rolled back at this point.
            username = request.data.get('username', '')
            if username and User.objects.filter(username=username).exists():
                return Response(
                    {'username': ['A user with that username already exists.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            raise

        return Response(
            {'token': token.key, 'user': StaffUserSerializer(user).data},
            status=status.HTTP_201_CREATED,
        )


class StaffLoginView(APIView):
    """Exchange a username + password for a staff token.

    Only users with `is_staff=True` are allowed a token. A wrong password (or unknown
    user) is a 400; a correct password on a non-staff account is a 403 — different
    failures, different codes, so the admin app can message them appropriately.
    """

    permission_classes = [AllowAny]

    @extend_schema(
        request=StaffLoginSerializer,
        responses={
            200: StaffAuthResponseSerializer,
            400: StaffDetailSerializer,
            403: StaffDetailSerializer,
        },
    )
    def post(self, request):
        serializer = StaffLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)   # 400 if a field is missing
        data = serializer.validated_data

        # authenticate() returns None for a bad password, unknown user, or inactive user.
        user = authenticate(
            request, username=data['username'], password=data['password'],
        )
        if user is None:
            return Response(
                {'detail': 'Invalid username or password.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not user.is_staff:
            return Response(
                {'detail': 'This account is not a staff account.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        token = StaffToken.objects.create(key=secrets.token_hex(20), user=user)
        return Response(
            {'token': token.key, 'user': StaffUserSerializer(user).data},
            status=status.HTTP_200_OK,
        )


class StaffMeView(APIView):
    """Return the currently-authenticated staff user (proves the token works)."""

    authentication_classes = [StaffTokenAuthentication]
    permission_classes = [IsStaff]

    @extend_schema(responses={200: StaffUserSerializer})
    def get(self, request):
        return Response(StaffUserSerializer(request.user).data)


class StaffOrderViewSet(mixins.ListModelMixin,
                        mixins.RetrieveModelMixin,
                        mixins.UpdateModelMixin,
                        viewsets.GenericViewSet):
    """The mill's order queue: list/retrieve EVERY order and advance its status.

    Unlike the customer `OrderViewSet` (scoped to `request.user`), this queryset is
    deliberately unscoped — a staff member sees all customers' orders.

    We accept BOTH staff and customer tokens on this view *on purpose*: a customer token
    authenticates successfully but fails the IsStaff permission, yielding a 403 (not a
    401). That lets the admin app distinguish "you're signed out" from "you're not staff".
    """

    authentication_classes = [StaffTokenAuthentication, CustomerTokenAuthentication]
    permission_classes = [IsStaff]
    queryset = (
        Order.objects.select_related('cancellation__staff', 'payment')
        .prefetch_related(
            'items__variant__product', 'items__batch', 'payment__attempts__refunds',
        )
    )

    # Which status a given status may move TO. Forward-only; terminal states go nowhere.
    # Who may cancel, and until when, is in orders/cancellation.py.
    ALLOWED_TRANSITIONS = {
        Order.Status.PENDING: {Order.Status.PACKED},
        Order.Status.PACKED: {Order.Status.SHIPPED},
        Order.Status.SHIPPED: {Order.Status.DELIVERED},
        Order.Status.DELIVERED: set(),
        Order.Status.CANCELLED: set(),
    }

    def get_serializer_class(self):
        return StaffOrderSerializer if self.action == 'list' else StaffOrderDetailSerializer

    def get_queryset(self):
        # The queue holds work for the mill: an unpaid online order is not that yet.
        queryset = super().get_queryset()
        return queryset.for_the_mill() if self.action == 'list' else queryset

    @extend_schema(request=StaffOrderStatusSerializer, responses={200: StaffOrderDetailSerializer})
    def update(self, request, *args, **kwargs):
        """Handle PATCH/PUT: validate + apply a single status transition."""
        initial = self.get_object()

        serializer = StaffOrderStatusSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)   # 400 for an unknown status value
        new_status = serializer.validated_data['status']

        if initial.payment_due_at is not None:
            return self._refused(
                'This order is not paid yet. It is cancelled by itself if the '
                'payment does not arrive.',
            )
        if new_status == Order.Status.CANCELLED:
            return self._cancel(initial, reason=Cancellation.Reason.NOT_GIVEN)
        with transaction.atomic():
            # Read again under the lock: another request may have moved the order by now.
            order = Order.objects.select_for_update().get(pk=initial.pk)
            if new_status != order.status:
                if new_status not in self.ALLOWED_TRANSITIONS[order.status]:
                    return self._refused(f'Cannot move an order from {order.status} to {new_status}.')
                order.status = new_status
                order.save(update_fields=['status'])
        return self._read_again(initial)

    def _read_again(self, order):
        return Response(StaffOrderDetailSerializer(self.get_queryset().get(pk=order.pk)).data)

    @staticmethod
    def _refused(message):
        return Response({'detail': message}, status=status.HTTP_400_BAD_REQUEST)

    def _cancel(self, order, **why):
        try:
            cancel_order(order.pk, by=Cancellation.By.MILL, staff=self.request.user, **why)
        except PaymentRefused as exc:
            return self._refused(str(exc))
        return self._read_again(order)

    @extend_schema(
        request=StaffOrderCancelSerializer,
        responses={
            200: StaffOrderDetailSerializer, 400: StaffDetailSerializer,
            401: StaffDetailSerializer, 403: StaffDetailSerializer,
        },
    )
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel an order until it is shipped: stock and online money go back.

        A repeat changes nothing. `refund_due` says what Razorpay has not taken on yet.
        """
        order = self.get_object()
        serializer = StaffOrderCancelSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return self._cancel(order, **serializer.validated_data)

    @extend_schema(
        request=None,
        responses={
            200: StaffOrderDetailSerializer, 400: StaffDetailSerializer,
            401: StaffDetailSerializer, 403: StaffDetailSerializer,
        },
    )
    @action(detail=True, methods=['post'], url_path='retry-refund')
    def retry_refund(self, request, pk=None):
        """Try again what a cancelled order, or one switched to cash, still owes its customer."""
        order = self.get_object()
        if not is_not_ours_to_keep(order):
            return self._refused('Nothing has to go back: this order is not cancelled.')
        give_back(order.pk, after_failure=True, staff=request.user)
        return self._read_again(order)

    @extend_schema(
        request=StaffRefundCreateSerializer,
        responses={
            200: StaffRefundSerializer, 201: StaffRefundSerializer,
            400: StaffDetailSerializer, 401: StaffDetailSerializer,
            403: StaffDetailSerializer, 503: StaffDetailSerializer,
        },
    )
    @action(detail=True, methods=['post'])
    def refund(self, request, pk=None):
        """Refund an online payment in full or in part. Repeat with the same key to retry."""
        order = self.get_object()
        serializer = StaffRefundCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            refund, is_new = refund_order(
                order,
                key=serializer.validated_data['request_key'],
                amount=serializer.validated_data.get('amount'),
                reason=serializer.validated_data['reason'],
                requested_by=request.user,
            )
        except PaymentRefused as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except GatewayError as exc:
            logger.error('Order %s: no answer to a refund. %s', order.code, exc)
            return Response(
                {'detail': 'Razorpay did not answer. Send the same request_key again.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            StaffRefundSerializer(refund).data,
            status=status.HTTP_201_CREATED if is_new else status.HTTP_200_OK,
        )


class StaffProductViewSet(mixins.ListModelMixin,
                          mixins.CreateModelMixin,
                          mixins.RetrieveModelMixin,
                          viewsets.GenericViewSet):
    """Catalog management for staff: see EVERY product (drafts included) and toggle live.

    The public catalog (`catalog.ProductViewSet`) shows only `is_published=True`. Staff
    need the opposite — the drafts too — so they can prepare and then publish them.

    Publishing goes through explicit actions so catalog validation is consistent while
    stock arrival and lot compliance remain independent concerns.
    """

    authentication_classes = [StaffTokenAuthentication, CustomerTokenAuthentication]
    permission_classes = [IsStaff]
    serializer_class = ProductSerializer
    queryset = Product.objects.all().prefetch_related(
        'variants',
        Prefetch(
            'variants__inventory_items',
            queryset=(
                InventoryItem.objects.sellable()
                .select_related('batch__lab_report', 'batch__origin')
                .order_by('-batch__manufactured_on', '-batch_id')
            ),
            to_attr='sellable_allocations',
        ),
    ).order_by('name')

    @extend_schema(
        request=StaffProductCreateSerializer,
        responses={
            201: ProductSerializer,
            400: StaffProductCreateErrorSerializer,
            401: StaffDetailSerializer,
            403: StaffDetailSerializer,
        },
    )
    def create(self, request, *args, **kwargs):
        """Atomically create one forced-draft product and all requested variants."""
        serializer = StaffProductCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            with transaction.atomic():
                product = serializer.save()
        except IntegrityError:
            # Unique validation can race another request. Convert only a confirmed SKU
            # conflict to a useful 400; unknown database faults must remain visible.
            requested = [
                value.get('sku')
                for value in serializer.validated_data['variants']
                if value.get('sku') is not None
            ]
            conflicts = set(
                ProductVariant.objects.filter(sku__in=requested)
                .values_list('sku', flat=True)
            )
            if conflicts:
                errors = [
                    {'sku': ['This SKU is already used.']} if row.get('sku') in conflicts else {}
                    for row in serializer.validated_data['variants']
                ]
                return Response(
                    {'variants': errors}, status=status.HTTP_400_BAD_REQUEST,
                )
            raise

        return Response(
            ProductSerializer(product).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        """Take a catalog-valid product live independently of operational stock."""
        product = self.get_object()
        product.is_published = True
        try:
            product.clean()
        except ValidationError as exc:
            return Response(
                {'detail': exc.messages[0]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        product.save(update_fields=['is_published'])
        refreshed = self.get_queryset().get(pk=product.pk)
        return Response(ProductSerializer(refreshed).data)

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        """Take a product offline. Always allowed (no gate on hiding something)."""
        product = self.get_object()
        product.is_published = False
        product.save(update_fields=['is_published'])
        refreshed = self.get_queryset().get(pk=product.pk)
        return Response(ProductSerializer(refreshed).data)

    @extend_schema(
        # Spelled out rather than derived from the serializer: for PATCH the schema
        # generator would mark every field optional, but this action requires the rate.
        request={
            'application/json': {
                'type': 'object',
                'properties': {
                    'gst_rate': {
                        'type': 'string',
                        'format': 'decimal',
                        'description': 'GST percentage from 0 to 28, at most 2 decimal places.',
                    },
                },
                'required': ['gst_rate'],
            },
        },
        responses={
            200: ProductSerializer,
            400: StaffProductGstRateErrorSerializer,
            401: StaffDetailSerializer,
            403: StaffDetailSerializer,
        },
    )
    @action(detail=True, methods=['patch'], url_path='gst-rate')
    def gst_rate(self, request, pk=None):
        """Set the GST percentage charged on top of this product's price (0–28).

        A dedicated action rather than a general product update: the rate is the only
        thing it can change. It affects orders placed from now on; existing orders keep
        the rate that was copied onto their lines.
        """
        product = self.get_object()
        serializer = StaffProductGstRateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        product.gst_rate = serializer.validated_data['gst_rate']
        product.save(update_fields=['gst_rate', 'updated_at'])
        refreshed = self.get_queryset().get(pk=product.pk)
        return Response(ProductSerializer(refreshed).data)


class StaffBatchViewSet(StaffAuthMixin,
                        mixins.ListModelMixin,
                        mixins.CreateModelMixin,
                        mixins.RetrieveModelMixin,
                        viewsets.GenericViewSet):
    """List and record produced lots (batches). Newest first (model Meta ordering)."""

    serializer_class = StaffBatchSerializer
    queryset = Batch.objects.all()

    @extend_schema(responses={200: StaffLotRecordSerializer})
    @action(detail=True, methods=['get'], url_path='lot-record')
    def lot_record(self, request, pk=None):
        batch = self.get_object()
        report = getattr(batch, 'lab_report', None)
        origin = getattr(batch, 'origin', None)
        allocations = [
            {
                'sku': row.variant.sku,
                'product_name': row.variant.product.name,
                'form': row.variant.form,
                'pack_size_grams': row.variant.pack_size_grams,
                'packs': row.quantity,
                'allocated_kg': str(row.allocated_kg),
                'is_sellable': row.is_sellable,
            }
            for row in batch.inventory_items.select_related('variant__product').all()
        ]
        return Response({
            'id': batch.id,
            'code': batch.batch_code,
            'status': batch.status,
            'pressed_on': batch.manufactured_on,
            'best_before': batch.expires_on,
            'pressed_kg': batch.pressed_kg,
            'remaining_kg': batch.remaining_kg,
            'percent_left': round(
                float(batch.remaining_kg / batch.pressed_kg * 100), 1
            ) if batch.pressed_kg else 0,
            'purity_note': batch.purity_note,
            'lab': StaffLabReportSerializer(report).data if report else None,
            'origin': StaffLotOriginSerializer(origin).data if origin else None,
            'production_log': StaffProductionStepSerializer(
                batch.production_steps.all(), many=True,
            ).data,
            'allocations': allocations,
        })

    @action(detail=True, methods=['post'])
    def close(self, request, pk=None):
        initial = self.get_object()
        with transaction.atomic():
            batch = Batch.objects.select_for_update().get(pk=initial.pk)
            batch.status = Batch.Status.CLOSED
            batch.save(update_fields=['status'])
        return Response(self.get_serializer(batch).data)


class StaffInventoryViewSet(StaffAuthMixin,
                            mixins.ListModelMixin,
                            mixins.CreateModelMixin,
                            mixins.RetrieveModelMixin,
                            mixins.UpdateModelMixin,
                            viewsets.GenericViewSet):
    """List stock rows and adjust their quantity (PATCH {quantity})."""

    serializer_class = StaffInventorySerializer
    queryset = InventoryItem.objects.select_related(
        'variant__product', 'batch__lab_report',
    ).all()

    def create(self, request, *args, **kwargs):
        """Serialize capacity checks per lot and translate uniqueness races."""
        serializer = self.get_serializer(data=request.data)
        try:
            with transaction.atomic():
                batch_id = request.data.get('batch')
                if batch_id is not None:
                    list(
                        Batch.objects.select_for_update()
                        .filter(pk=batch_id)
                        .values_list('pk', flat=True)
                    )
                serializer.is_valid(raise_exception=True)
                self.perform_create(serializer)
        except IntegrityError:
            return Response(
                {'non_field_errors': [
                    'This allocation already exists; adjust the existing allocation.',
                ]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)

    def update(self, request, *args, **kwargs):
        """Lock affected lots before recalculating their allocated mass."""
        partial = kwargs.pop('partial', False)
        initial = self.get_object()
        try:
            with transaction.atomic():
                # The stock row before its lots, as checkout does, or the two can deadlock.
                locked = InventoryItem.objects.select_for_update().get(pk=initial.pk)
                requested_batch_id = request.data.get('batch', locked.batch_id)
                batch_ids = sorted({locked.batch_id, int(requested_batch_id)})
                list(
                    Batch.objects.select_for_update()
                    .filter(pk__in=batch_ids)
                    .order_by('pk')
                    .values_list('pk', flat=True)
                )
                instance = self.get_queryset().get(pk=locked.pk)
                serializer = self.get_serializer(
                    instance, data=request.data, partial=partial,
                )
                serializer.is_valid(raise_exception=True)
                self.perform_update(serializer)
        except (TypeError, ValueError):
            return Response(
                {'batch': ['Select a valid lot.']},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            return Response(
                {'non_field_errors': [
                    'This allocation already exists; adjust the existing allocation.',
                ]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(serializer.data)


class StaffLabReportViewSet(StaffAuthMixin,
                            mixins.ListModelMixin,
                            mixins.CreateModelMixin,
                            mixins.RetrieveModelMixin,
                            mixins.UpdateModelMixin,
                            viewsets.GenericViewSet):
    """Optional lab evidence; clearance controls certificate publication, not sales."""

    serializer_class = StaffLabReportSerializer
    queryset = LabReport.objects.select_related('batch').all()


class StaffLotOriginViewSet(StaffAuthMixin,
                            mixins.ListModelMixin,
                            mixins.CreateModelMixin,
                            mixins.RetrieveModelMixin,
                            mixins.UpdateModelMixin,
                            viewsets.GenericViewSet):
    """Provenance (mill + farms) printed on the Certificate of Origin."""

    serializer_class = StaffLotOriginSerializer
    queryset = LotOrigin.objects.select_related('batch').all()


class StaffProductionStepViewSet(StaffAuthMixin,
                                 mixins.ListModelMixin,
                                 mixins.CreateModelMixin,
                                 mixins.RetrieveModelMixin,
                                 mixins.UpdateModelMixin,
                                 mixins.DestroyModelMixin,
                                 viewsets.GenericViewSet):
    """The cane -> block production log for a lot."""

    serializer_class = StaffProductionStepSerializer
    queryset = ProductionStep.objects.select_related('batch').all()


class StaffCouponViewSet(StaffAuthMixin, viewsets.ModelViewSet):
    """Full CRUD for discount codes (design: HARVEST10)."""

    serializer_class = StaffCouponSerializer
    queryset = Coupon.objects.all().order_by('code')


class StaffWholesaleQuoteViewSet(StaffAuthMixin, viewsets.ModelViewSet):
    serializer_class = StaffWholesaleQuoteSerializer
    queryset = WholesaleQuote.objects.all()


class StaffDashboardView(StaffAuthMixin, APIView):
    """One query surface for the task-first mill overview."""

    @extend_schema(responses={200: StaffDashboardSerializer})
    def get(self, request):
        today = timezone.localdate()
        todays_orders = list(
            Order.objects.for_the_mill().filter(created_at__date=today)
            .select_related('customer')
            .prefetch_related('items__variant__product', 'payment')
        )
        revenue = sum(
            (order.payment.amount for order in todays_orders
             if hasattr(order, 'payment') and order.payment.status == 'PAID'),
            start=0,
        )
        queue_orders = (
            Order.objects.for_the_mill()
            .exclude(status__in=[Order.Status.DELIVERED, Order.Status.CANCELLED])
            .select_related('customer')
            .prefetch_related('items__variant__product')[:10]
        )
        queue = [{
            'id': order.id,
            'code': order.code,
            'customer_name': order.customer.name or order.customer.phone,
            'items': sum(item.quantity for item in order.items.all()),
            'items_summary': ', '.join(
                f'{item.quantity}× {item.variant.product.name}' for item in order.items.all()
            ),
            'value': str(order.total),
            'status': order.status,
            'status_display': order.get_status_display(),
        } for order in queue_orders]
        open_batch = (
            Batch.objects.filter(
                status=Batch.Status.OPEN,
                manufactured_on__lte=today,
                expires_on__gte=today,
            )
            .prefetch_related('inventory_items__variant__product')
            .order_by('-manufactured_on')
            .first()
        )
        low_stock = list(
            InventoryItem.objects.filter(quantity__lt=20)
            .select_related('variant__product', 'batch')
        )
        pending_labs = LabReport.objects.filter(is_cleared=False).count()
        near_expiry = Batch.objects.filter(
            status=Batch.Status.OPEN,
            expires_on__gte=today,
            expires_on__lte=today + timedelta(days=30),
        )
        unallocated = Batch.objects.filter(inventory_items__isnull=True)
        alerts = [
            {
                'kind': 'LOW_STOCK',
                'message': f'{row.variant.sku or row.variant} has {row.quantity} packs left',
                'resource_id': row.id,
            }
            for row in low_stock[:5]
        ]
        for order, problem in payments_needing_attention():
            alerts.append({
                'kind': 'PAYMENT',
                'message': f'{order.code} {problem}',
                'resource_id': order.id,
            })
        if pending_labs:
            alerts.append({
                'kind': 'LAB_PENDING',
                'message': f'{pending_labs} lot report(s) need clearance',
            })
        for batch in near_expiry[:5]:
            alerts.append({
                'kind': 'NEAR_EXPIRY',
                'message': f'Lot {batch.batch_code} expires on {batch.expires_on}',
                'resource_id': batch.id,
            })
        for batch in unallocated[:5]:
            alerts.append({
                'kind': 'UNALLOCATED_LOT',
                'message': f'Lot {batch.batch_code} has no SKU allocation',
                'resource_id': batch.id,
            })
        open_lot = None
        if open_batch:
            product_names = sorted({
                row.variant.product.name
                for row in open_batch.inventory_items.all()
            })
            open_lot = {
                'id': open_batch.id,
                'code': open_batch.batch_code,
                'product_names': product_names,
                'pressed_kg': str(open_batch.pressed_kg),
                'remaining_kg': str(open_batch.remaining_kg),
                'percent_left': round(
                    float(open_batch.remaining_kg / open_batch.pressed_kg * 100), 1
                ) if open_batch.pressed_kg else 0,
            }
        return Response({
            'orders_today': {
                'total': len(todays_orders),
                'paid': sum(
                    1 for order in todays_orders
                    if hasattr(order, 'payment') and order.payment.status == 'PAID'
                ),
                'cod': sum(
                    1 for order in todays_orders if order.payment_method == Order.PaymentMethod.COD
                ),
            },
            'revenue_today': f'{revenue:.2f}',
            'open_lot': open_lot,
            'low_stock_skus': len(low_stock),
            'near_expiry_lots': near_expiry.count(),
            'unallocated_lots': unallocated.count(),
            'queue': queue,
            'alerts': alerts,
        })
