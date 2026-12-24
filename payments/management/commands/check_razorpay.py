"""Say what the Razorpay settings of this server still lack. Prints no part of any key.

Run it on the server after changing a Razorpay setting, and before taking real money.
"""

import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from payments import gateway
from payments.models import RazorpayEvent

REQUIRED = ['RAZORPAY_KEY_ID', 'RAZORPAY_KEY_SECRET', 'RAZORPAY_WEBHOOK_SECRET']


class Command(BaseCommand):
    help = "Check this server's Razorpay settings, and ask Razorpay whether it accepts the keys."

    def handle(self, *args, **options):
        to_fix = [f'{name} is empty.' for name in REQUIRED if not getattr(settings, name)]
        if settings.RAZORPAY_KEY_ID:
            to_fix += self._check_mode(settings.RAZORPAY_KEY_ID)
        if gateway.is_configured():
            to_fix += self._ask_razorpay()
        to_fix += self._check_webhook()
        if to_fix:
            raise CommandError('\n'.join(['To fix:', *to_fix]))

    def _check_mode(self, key_id):
        if key_id.startswith('rzp_test_'):
            self.stdout.write('Mode TEST: no real money.')
        elif key_id.startswith('rzp_live_'):
            self.stdout.write('Mode LIVE: real money.')
            if settings.DEBUG:
                return ['Live keys are set while DEBUG is on. They belong only on the real server.']
        else:
            return ['RAZORPAY_KEY_ID starts with neither rzp_test_ nor rzp_live_.']
        return []

    def _ask_razorpay(self):
        try:
            gateway.check_keys()
        except gateway.GatewayRejected as exc:
            return [f'{exc}. Check the keys, and the IP list at Razorpay if you use one.']
        except gateway.GatewayError as exc:
            return [f'{exc}. The keys could not be checked: run this again later.']
        self.stdout.write('Razorpay accepts the keys.')
        return []

    def _check_webhook(self):
        path = reverse('razorpay-webhook')
        hosts = [host for host in settings.ALLOWED_HOSTS if _is_public_name(host)]
        for host in hosts:
            self.stdout.write(f'Webhook address to give Razorpay, one is enough: https://{host}{path}')
        last = RazorpayEvent.objects.first()
        if last is None:
            self.stdout.write(
                'No webhook has been accepted yet. If you have already paid, compare the address '
                'and the secret with the form at Razorpay, and look for "Refused a Razorpay '
                'event" in the log.')
        else:
            self.stdout.write(
                f'A webhook was last accepted at {last.created_at:%Y-%m-%d %H:%M} UTC. After '
                'changing keys, pay once and see that this time moves.')
        if settings.RAZORPAY_WEBHOOK_SECRET_PREVIOUS:
            self.stdout.write(
                'RAZORPAY_WEBHOOK_SECRET_PREVIOUS is set. Empty it a day after changing the secret.')
        return [] if hosts else ['ALLOWED_HOSTS names no public address Razorpay could reach.']


def _is_public_name(host: str) -> bool:
    """True for a name like shop.example.com, not for a number, a pattern or localhost."""
    return re.fullmatch(r'[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z][a-z0-9-]+', host.lower()) is not None
