from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from .organic import NOT_CERTIFIED_MESSAGE, ORGANIC_PATTERN, says_organic


# GST rate limits, shared by the model and the API so both give the same answer.
GST_RATE_MIN = Decimal('0')
GST_RATE_MAX = Decimal('28')
GST_RATE_DEFAULT = Decimal('5.00')
GST_RATE_RANGE_MESSAGE = 'GST rate must be between 0 and 28.'


class ProductQuerySet(models.QuerySet):
    def in_the_shop(self, on_date=None):
        """Published products, without those that say organic and cannot prove it."""
        claims_organic = (
            models.Q(name__iregex=ORGANIC_PATTERN)
            | models.Q(subtitle__iregex=ORGANIC_PATTERN)
            | models.Q(description__iregex=ORGANIC_PATTERN)
        )
        is_certified = models.Q(
            organic_certificate__valid_until_on__gte=on_date or timezone.localdate(),
        )
        return self.filter(~claims_organic | is_certified, is_published=True)


class Product(models.Model):
    """A sellable jaggery item of a given type (e.g. 'Organic Sugarcane Jaggery').

    Products are reusable catalog masters. Physical lots are connected later through
    InventoryItem allocations, never owned directly by the product.
    """

    # TextChoices = a fixed set of allowed values for a field, with a stored
    # code ('SUGARCANE') and a human label ('Sugarcane'). Defined once, reused.
    class JaggeryType(models.TextChoices):
        SUGARCANE = 'SUGARCANE', 'Sugarcane'
        PALM = 'PALM', 'Palm'
        COCONUT = 'COCONUT', 'Coconut'

    name = models.CharField(max_length=200)
    jaggery_type = models.CharField(
        max_length=20,
        choices=JaggeryType.choices,
        default=JaggeryType.SUGARCANE,
    )
    description = models.TextField(blank=True)
    subtitle = models.CharField(max_length=180, blank=True)
    use_cases = models.JSONField(default=list, blank=True)
    nutrition = models.JSONField(default=dict, blank=True)
    rating = models.DecimalField(max_digits=2, decimal_places=1, default=Decimal('0.0'))
    review_count = models.PositiveIntegerField(default=0)

    # Catalog only shows published products (PRD FR-1).
    is_published = models.BooleanField(default=False)

    # GST charged on top of this product's (tax-exclusive) price, as a percentage
    # (PRD FR-31). 0 means sold without GST. It is copied onto each order line at
    # checkout, so changing it never rewrites an existing order.
    gst_rate = models.DecimalField(
        max_digits=4, decimal_places=2, default=GST_RATE_DEFAULT,
        validators=[
            MinValueValidator(GST_RATE_MIN, message=GST_RATE_RANGE_MESSAGE),
            MaxValueValidator(GST_RATE_MAX, message=GST_RATE_RANGE_MESSAGE),
        ],
    )

    # Printed on the label. Empty means nobody has recorded it yet.
    country_of_origin = models.CharField(max_length=60, blank=True)

    # Timestamps Django fills in automatically.
    created_at = models.DateTimeField(auto_now_add=True)  # set once, when created
    updated_at = models.DateTimeField(auto_now=True)      # updated on every save

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ['name']  # default sort order when listing products

    def __str__(self):
        # What shows in the admin and shell instead of "Product object (1)".
        return self.name

    def clean(self):
        """Keep publication about catalog completeness, not operational stock."""
        if self.is_published and (
            not self.pk or not self.variants.filter(is_active=True).exists()
        ):
            raise ValidationError(
                'Cannot publish: this product needs at least one active variant.'
            )
        if self.is_published and self.claims_organic_without_proof:
            raise ValidationError(NOT_CERTIFIED_MESSAGE)

    @property
    def valid_organic_certificate(self):
        certificate = getattr(self, 'organic_certificate', None)
        return certificate if certificate and certificate.is_valid else None

    @property
    def is_in_shop(self):
        """The same rule as `in_the_shop`, for one product already loaded."""
        return self.is_published and not self.claims_organic_without_proof

    @property
    def claims_organic_without_proof(self):
        return (
            says_organic(self.name, self.subtitle, self.description)
            and self.valid_organic_certificate is None
        )


class OrganicCertificate(models.Model):
    """Proof that a product may be called organic, until its last valid day."""

    product = models.OneToOneField(
        Product, on_delete=models.CASCADE, related_name='organic_certificate',
    )
    number = models.CharField(max_length=60)
    certifier = models.CharField(max_length=160)
    valid_until_on = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'{self.certifier} · {self.number}'

    @property
    def is_valid(self):
        return self.valid_until_on >= timezone.localdate()


class ProductVariant(models.Model):
    """A specific purchasable pack of a Product (e.g. '500g Powder'), with its own price."""

    class Form(models.TextChoices):
        POWDER = 'POWDER', 'Powder'
        CUBES = 'CUBES', 'Cubes'
        BLOCK = 'BLOCK', 'Block'
        LIQUID = 'LIQUID', 'Liquid'

    # The link: each variant belongs to ONE product. The ForeignKey lives here,
    # on the "many" side. related_name lets us do product.variants.all().
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='variants',
    )
    # Human-readable stock code shown on listing cards, e.g. 'VAJ-SUG-BLK-500'.
    # unique=True → no two variants share a code. null/blank allowed so we can add
    # this field to existing rows without a data migration and fill codes in later.
    sku = models.CharField(max_length=30, unique=True, null=True, blank=True)
    form = models.CharField(max_length=20, choices=Form.choices, default=Form.POWDER)
    pack_size_grams = models.PositiveIntegerField(help_text='Net weight in grams, e.g. 500')
    price = models.DecimalField(max_digits=8, decimal_places=2)   # selling price (₹)
    mrp = models.DecimalField(max_digits=8, decimal_places=2)     # max retail price (₹)
    is_sample = models.BooleanField(default=False)  # PRD FR-15: low-price sample packs
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['product', 'pack_size_grams']

    def __str__(self):
        # get_form_display() returns the human label ("Powder"), not the code ("POWDER").
        return f'{self.product.name} — {self.pack_size_grams}g ({self.get_form_display()})'


class Batch(models.Model):
    """A product-neutral produced/received lot with dates and purity proof.

    Product identity is added only when InventoryItem allocates a packaged variant to
    this lot. That keeps production provenance independent from catalog setup.
    """

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        CLOSED = 'CLOSED', 'Closed'

    batch_code = models.CharField(max_length=50, unique=True)  # no two batches share a code
    manufactured_on = models.DateField()                       # a date only (no time)
    expires_on = models.DateField()
    purity_note = models.TextField(blank=True, help_text='Lab/quality statement shown to customers')
    pressed_kg = models.DecimalField(max_digits=9, decimal_places=2, default=Decimal('0'))
    remaining_kg = models.DecimalField(max_digits=9, decimal_places=2, default=Decimal('0'))
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-manufactured_on']  # newest batches first ('-' = descending)

    def __str__(self):
        return f'Batch {self.batch_code}'

    @property
    def is_expired(self):
        """True if past expiry. PRD FR-8: expired batches must never be sold."""
        return self.expires_on < timezone.localdate()


class InventoryItemQuerySet(models.QuerySet):
    """Reusable commerce stock rules shared by catalog and checkout."""

    def sellable(self, on_date=None):
        day = on_date or timezone.localdate()
        return self.filter(
            # A subquery: checkout locks these rows, and PostgreSQL cannot lock a row
            # joined to a certificate that may be missing.
            variant__product__in=Product.objects.in_the_shop(day),
            variant__is_active=True,
            quantity__gt=0,
            batch__status=Batch.Status.OPEN,
            batch__manufactured_on__lte=day,
            batch__expires_on__gte=day,
        )


class InventoryItem(models.Model):
    """How much stock of a given Variant exists in a given Batch."""

    variant = models.ForeignKey(
        ProductVariant,
        on_delete=models.CASCADE,
        related_name='inventory_items',
    )
    batch = models.ForeignKey(
        Batch,
        on_delete=models.CASCADE,
        related_name='inventory_items',
    )
    quantity = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    objects = InventoryItemQuerySet.as_manager()

    class Meta:
        # Prevent two stock rows for the same variant+batch combination.
        constraints = [
            models.UniqueConstraint(
                fields=['variant', 'batch'],
                name='unique_variant_per_batch',
            )
        ]

    def __str__(self):
        return f'{self.variant} · {self.batch.batch_code}: {self.quantity} in stock'

    @property
    def allocated_kg(self):
        return Decimal(self.variant.pack_size_grams * self.quantity) / Decimal('1000')

    @property
    def is_sellable(self):
        return bool(
            self.variant.product.is_in_shop
            and self.variant.is_active
            and self.quantity > 0
            and self.batch.status == Batch.Status.OPEN
            and self.batch.manufactured_on <= timezone.localdate()
            and not self.batch.is_expired
        )
