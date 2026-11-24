"""Предварительное соединение CI не подменяет файловую тестовую SQLite."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from django.test import SimpleTestCase


class SQLitePreflightIsolationTests(SimpleTestCase):
    def test_preopened_connection_is_replaced_and_test_schema_survives_reconnect(self):
        script='''
import sys
from pathlib import Path
from unittest.mock import patch
from django.conf import settings
root=Path(sys.argv[1])
# Сохраняем тип исходного соединения: прежнее :memory: воспроизводит потерю схемы.
if settings.DATABASES['default']['NAME']!=':memory:':
    settings.DATABASES['default']['NAME']=root/'preflight.sqlite3'
settings.DATABASES['default']['TEST']['NAME']=root/'suite.sqlite3'
import django
django.setup()
from django.db import connection
with connection.cursor() as cursor:
    cursor.execute('CREATE TABLE preflight_marker (value integer)')
with patch('django.core.management.call_command'):
    connection.creation.create_test_db(verbosity=0,keepdb=True,serialize=False)
with connection.cursor() as cursor:
    cursor.execute("SELECT count(*) FROM sqlite_master WHERE name='preflight_marker'")
    assert cursor.fetchone()[0]==0, 'Предварительная БД попала в тестовое соединение'
    cursor.execute('CREATE TABLE suite_marker (value integer)')
    cursor.execute('INSERT INTO suite_marker VALUES (42)')
connection.close()
with connection.cursor() as cursor:
    cursor.execute('SELECT value FROM suite_marker')
    assert cursor.fetchone()[0]==42, 'Тестовая схема потеряна после переподключения'
connection.close()
assert (root/'suite.sqlite3').exists()
'''
        with tempfile.TemporaryDirectory() as folder:
            result=subprocess.run([sys.executable,'-c',script,folder],cwd=Path(__file__).resolve().parents[1],
                env={**os.environ,'DJANGO_SETTINGS_MODULE':'deployment.ci_sqlite_settings'},
                capture_output=True,text=True,encoding='utf-8',timeout=45)
        self.assertEqual(result.returncode,0,result.stderr)
