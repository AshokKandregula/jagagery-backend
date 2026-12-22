"""Give an order's stock back to the lots it was taken from."""

from django.db.models import F

from catalog.models import InventoryItem


def return_stock(order) -> None:
    """Undo what checkout took. Call it once, inside the transaction that cancels the order."""
    lines = order.items.exclude(batch=None).order_by('variant_id', 'batch_id')
    for line in lines:
        item, _ = InventoryItem.objects.select_for_update().get_or_create(
            variant_id=line.variant_id, batch_id=line.batch_id,
        )
        item.quantity = F('quantity') + line.quantity
        item.save(update_fields=['quantity', 'updated_at'])
