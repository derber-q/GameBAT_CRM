"""Изолированные проверки без открытия рабочей SQLite; транспорт по умолчанию запрещён."""
import os
import sys
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'GameBAT_CRM.settings')
from django.conf import settings

settings.DATABASES['default']['NAME'] = ':memory:'
settings.DATABASES['default']['TEST'] = {'NAME': (':memory:' if os.environ.get('GAMEBAT_CHECK_TEST_DB_MEMORY')=='1'
    else str(root/'outputs/yanstore-sync-tests.sqlite3'))}
settings.DIGITAL_PURCHASE_SYNC_AVAILABLE = False
settings.PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']
from django.core.management import execute_from_command_line

with patch('requests.sessions.Session.request', side_effect=AssertionError('Реальный HTTP запрещён в проверках')):
    execute_from_command_line(['manage.py', *sys.argv[1:]])
