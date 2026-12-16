"""Provision the violation codes emitted by the Raspberry Pi AI runtime."""
from django.core.management.base import BaseCommand
from django.db import transaction

from violations.models import ViolationType


VIOLATION_TYPES = (
    ('DROWSINESS', 'Buồn ngủ',
     'Giám sát khuôn mặt và trạng thái tài xế. Nhắm mắt lâu, PERCLOS đạt ngưỡng, gật đầu hoặc ngáp lặp lại.'),
    ('DISTRACTED_LOOK_AWAY', 'Quay đầu mất tập trung',
     'Giám sát khuôn mặt và trạng thái tài xế. Góc yaw lệch trên 35° trong ít nhất 2 giây.'),
    ('DISTRACTED_LOOK_DOWN', 'Cúi nhìn xuống',
     'Giám sát khuôn mặt và trạng thái tài xế. Góc cúi trên 30° trong ít nhất 2 giây.'),
    ('YAWNING', 'Ngáp',
     'Giám sát khuôn mặt và trạng thái tài xế. Miệng mở vượt ngưỡng liên tục ít nhất 0,7 giây.'),
    ('HEAD_NOD', 'Gật/cúi đầu',
     'Giám sát khuôn mặt và trạng thái tài xế. Góc cúi so với mốc trên 20° trong ít nhất 0,45 giây.'),
    ('FACE_NOT_VISIBLE', 'Không thấy khuôn mặt',
     'Giám sát khuôn mặt và trạng thái tài xế. Camera hoạt động nhưng không phát hiện mặt ít nhất 2 giây.'),
    ('PHONE_INTERACTION', 'Nghi ngờ dùng điện thoại',
     'Nhận diện hành vi liên quan đến vật thể. Phát hiện điện thoại và tư thế cúi đầu phù hợp.'),
    ('PHONE_NEAR_EAR', 'Điện thoại gần tai',
     'Nhận diện hành vi liên quan đến vật thể. Điện thoại xuất hiện gần vùng tai qua nhiều lần quan sát.'),
    ('DRINKING_SUSPECTED', 'Nghi ngờ uống nước',
     'Nhận diện hành vi liên quan đến vật thể. Phát hiện chuỗi chuyển động vật thể gần miệng.'),
)


class Command(BaseCommand):
    help = 'Create the nine Raspberry Pi violation types; preserve existing catalog entries.'

    @transaction.atomic
    def handle(self, *args, **options):
        created_count = 0
        for code, name, description in VIOLATION_TYPES:
            _, created = ViolationType.objects.get_or_create(code=code,
                defaults={'name': name, 'description': description})
            created_count += int(created)
            self.stdout.write(f'{code}: {"created" if created else "already exists"}')
        self.stdout.write(self.style.SUCCESS(
            f'Catalog ready: {created_count} created, {len(VIOLATION_TYPES) - created_count} already present.'))
