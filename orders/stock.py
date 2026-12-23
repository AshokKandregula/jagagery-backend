"""Stock locks, and giving an order's stock back to the lots it was taken from."""

from django.db.models import F

from catalog.models import InventoryItem


def lock_stock(variant_ids) -> None:
    """Lock all stock of these variants, always in key order so that two orders cannot deadlock."""
    rows = InventoryItem.objects.select_for_update().filter(variant__in=variant_ids)
    list(rows.order_by('pk').values_list('pk', flat=True))


def return_stock(order) -> None:
    """Undo what checkout took. Call it once, inside the transaction that cancels the order."""
    lines = list(order.items.exclude(batch=None))
    lock_stock({line.variant_id for line in lines})
    for line in lines:
        item, _ = InventoryItem.objects.get_or_create(
            variant_id=line.variant_id, batch_id=line.batch_id,
        )
        item.quantity = F('quantity') + line.quantity
        item.save(update_fields=['quantity', 'updated_at'])
