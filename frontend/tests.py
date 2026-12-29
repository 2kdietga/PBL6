from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import DriverLicense, DriverProfile, User
from driving.models import DrivingShift
from vehicles.models import DriverVehicleAssignment, Vehicle, VehicleType


class NavigationTests(TestCase):
    ROUTES = {
        'ADMIN': ('dashboard', 'shifts', 'sessions', 'assignments', 'shift-report', 'violations', 'appeals',
                  'violation-types', 'drivers', 'vehicles', 'catalogs', 'devices', 'ota', 'password-change'),
        'USER': ('dashboard', 'shifts', 'sessions', 'vehicles', 'shift-report', 'violations', 'appeals',
                 'profile', 'face', 'license', 'password-change'),
        'TECHNICIAN': ('ota', 'password-change'),
    }

    def test_every_menu_page_opens_with_one_active_section(self):
        for role, routes in self.ROUTES.items():
            user = User.objects.create_user(role.lower(), password='x', role=role)
            if role == 'USER':  # The licence page needs a profile first.
                DriverProfile.objects.create(user=user, full_name='Tài xế', date_of_birth='1990-01-01', phone='0', address='Đ')
            self.client.force_login(user)
            for route in routes:
                with self.subTest(role=role, route=route):
                    response = self.client.get(reverse(f'frontend:{route}'))
                    self.assertEqual(response.status_code, 200)
                    active = [item for item in response.context['navigation'] if item['active']]
                    self.assertEqual(len(active), 0 if route == 'password-change' else 1)
                    tabs = response.context['section_tabs']
                    if tabs:
                        self.assertEqual(sum(tab['active'] for tab in tabs), 1)

    def test_technician_home_is_the_software_page(self):
        self.client.force_login(User.objects.create_user('kt', password='x', role='TECHNICIAN'))
        self.assertRedirects(self.client.get(reverse('frontend:dashboard')), reverse('frontend:ota'))


class HomeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('taixe', password='x')
        self.client.force_login(self.user)

    def titles(self):
        return [task['title'] for task in self.client.get(reverse('frontend:dashboard')).context['tasks']]

    def test_new_driver_is_sent_to_the_profile_first(self):
        self.assertEqual(self.titles(), ['Điền hồ sơ tài xế'])

    def test_driver_tasks_follow_the_record(self):
        now = timezone.now()
        driver = DriverProfile.objects.create(user=self.user, full_name='Tài xế', date_of_birth='1990-01-01',
                                              phone='0900000000', address='Đà Nẵng')
        self.assertEqual(self.titles(), ['Bổ sung giấy phép lái xe', 'Bổ sung ảnh khuôn mặt'])
        DriverLicense.objects.create(driver=driver, license_number='1', license_class='C', status='REJECTED',
            rejection_reason='Ảnh <b>mờ</b>', issued_date=timezone.localdate(), expiry_date=timezone.localdate() + timedelta(days=900),
            front_image_url='https://example.com/f.jpg', back_image_url='https://example.com/b.jpg')
        self.assertIn('GPLX bị từ chối', self.titles())
        self.assertContains(self.client.get(reverse('frontend:dashboard')), 'Ảnh &lt;b&gt;mờ&lt;/b&gt;')
        vehicle = Vehicle.objects.create(vehicle_type=VehicleType.objects.create(name='Xe thử', category='TRUCK'),
            license_plate='43C-1', brand='H', model='H', manufacture_year=2021, load_capacity=8000, gross_vehicle_weight=12000)
        assignment = DriverVehicleAssignment.objects.create(driver=driver, vehicle=vehicle, start_at=now)
        shift, = DrivingShift.objects.bulk_create([DrivingShift(assignment=assignment, start_at=now + timedelta(hours=1),
                                                               end_at=now + timedelta(hours=5))])
        self.assertIn('Xác nhận đã nhận lịch', self.titles())
        DrivingShift.objects.filter(pk=shift.pk).update(acknowledged_at=now)
        self.assertNotIn('Xác nhận đã nhận lịch', self.titles())
