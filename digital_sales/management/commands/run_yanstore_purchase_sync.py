import signal
import threading
from django.core.management.base import BaseCommand,CommandError
from django.db import close_old_connections
from digital_sales.api_import import available
from digital_sales.api_worker import sync_one


class Command(BaseCommand):
    help='GET-синхронизация закупок; требует отдельно установленного и включённого модуля.'

    def add_arguments(self,parser):
        parser.add_argument('--once',action='store_true')
        parser.add_argument('--config',type=int)

    def handle(self,*args,**options):
        if not available(): raise CommandError('Модуль закупок API выключен. Активация — отдельный этап.')
        stop=threading.Event()
        for sig in (signal.SIGINT,signal.SIGTERM): signal.signal(sig,lambda *args: stop.set())
        while not stop.is_set():
            close_old_connections()
            sync_one(config_id=options['config'])
            if options['once']: break
            stop.wait(5)
