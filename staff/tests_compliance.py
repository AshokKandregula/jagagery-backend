"""Tests for staff Compliance endpoints: lab reports, lot origins, production steps."""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APITestCase

from catalog.models import Batch, Product
from compliance.models import LabReport


class StaffComplianceTests(APITestCase):
    def setUp(self):
        User.objects.create_user(username='mill', password='pw', is_staff=True)
        res = self.client.post(
            '/api/staff/auth/login/',
            {'username': 'mill', 'password': 'pw'}, format='json',
        )
        self.client.credentials(HTTP_AUTHORIZATION=f'Token {res.data["token"]}')

        self.product = Product.objects.create(name='Sugarcane Jaggery')
        self.batch = Batch.objects.create(
            batch_code='AJ-1',
            manufactured_on=date(2026, 1, 1), expires_on=timezone.localdate() + timedelta(days=365),
        )

    def test_create_lab_report(self):
        res = self.client.post('/api/staff/lab-reports/', {
            'batch': self.batch.id, 'lab_name': 'Envirocare',
            'report_date': '2026-01-02', 'sulphur_detected': False, 'is_cleared': True,
        }, format='json')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['batch_code'], 'AJ-1')
        self.assertEqual(res.data['sulphur_label'], 'Not detected')

    def test_clear_a_pending_lab_report(self):
        report = LabReport.objects.create(
            batch=self.batch, lab_name='Envirocare', report_date=date(2026, 1, 2),
            is_cleared=False,
        )
        res = self.client.patch(
            f'/api/staff/lab-reports/{report.id}/', {'is_cleared': True}, format='json',
        )
        self.assertEqual(res.status_code, 200)
        report.refresh_from_db()
        self.assertTrue(report.is_cleared)

    def test_create_lot_origin(self):
        res = self.client.post('/api/staff/lot-origins/', {
            'batch': self.batch.id, 'mill': 'Anakapalli', 'farms': 'Sattiraju · Bommu',
        }, format='json')
        self.assertEqual(res.status_code, 201)

    def test_create_and_list_production_steps(self):
        res = self.client.post('/api/staff/production-steps/', {
            'batch': self.batch.id, 'label': 'Nine-hour open-pan boil',
            'happened_on': '2026-01-01',
        }, format='json')
        self.assertEqual(res.status_code, 201)
        listing = self.client.get('/api/staff/production-steps/')
        self.assertEqual(len(listing.data), 1)

    def test_non_staff_forbidden(self):
        self.client.credentials()
        self.assertEqual(self.client.get('/api/staff/lab-reports/').status_code, 401)
