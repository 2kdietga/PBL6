import re

PARAMETERS = {
    'drowsiness_seconds': (2, 0.5, 10, 'Thời gian nhắm mắt liên tục (giây)'),
    'yawn_seconds': (2, 0.5, 10, 'Thời gian ngáp (giây)'),
    'head_enter_deg': (13, 11, 15, 'Góc bắt đầu phát hiện cúi đầu (°)'),
    'yaw_enter_deg': (35, 15, 45, 'Góc bắt đầu phát hiện quay đầu (°)'),
    'look_away_seconds': (2, 0.5, 15, 'Thời gian quay đầu liên tục (giây)'),
    'audio_repeat_seconds': (60, 5, 300, 'Khoảng cách giữa các lần cảnh báo (giây)'),
}


def defaults():
    return {key: spec[0] for key, spec in PARAMETERS.items()}


def validate_parameters(values):
    if not isinstance(values, dict) or set(values) != set(PARAMETERS):
        raise ValueError('Cấu hình phải có đúng 6 thông số được phép.')
    for key, value in values.items():
        if type(value) not in (int, float) or not PARAMETERS[key][1] <= value <= PARAMETERS[key][2]:
            raise ValueError(f'{key}: giá trị ngoài giới hạn.')
    return values


def valid_device_code(code):
    return isinstance(code, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,100}', code) is not None


def valid_version(value):
    return type(value) is int and 0 <= value <= 2147483647
