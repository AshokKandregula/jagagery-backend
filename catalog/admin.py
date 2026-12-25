from django.contrib import admin

# The leading dot means "from THIS app's models.py".
from .models import Product, ProductVariant, Batch, InventoryItem, OrganicCertificate


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ['name', 'jaggery_type', 'is_published', 'updated_at']  # columns in the list
    list_filter = ['jaggery_type', 'is_published']                        # filter sidebar
    search_fields = ['name']                                             # search box


@admin.register(ProductVariant)
class ProductVariantAdmin(admin.ModelAdmin):
    list_display = ['product', 'form', 'pack_size_grams', 'price', 'is_sample', 'is_active']
    list_filter = ['form', 'is_active', 'is_sample']
    search_fields = ['product__name']   # "product__name" = search the related product's name


@admin.register(Batch)
class BatchAdmin(admin.ModelAdmin):
    list_display = ['batch_code', 'manufactured_on', 'expires_on', 'status', 'is_expired']
    list_filter = ['status']
    search_fields = ['batch_code']


@admin.register(InventoryItem)
class InventoryItemAdmin(admin.ModelAdmin):
    list_display = ['variant', 'batch', 'quantity', 'updated_at']


@admin.register(OrganicCertificate)
class OrganicCertificateAdmin(admin.ModelAdmin):
    list_display = ['product', 'certifier', 'number', 'valid_until_on']
