"""Безопасная причина сетевого сбоя: исключения могут содержать токен и текст заказа."""


def transport_reason(error):
    """Разбирает цепочку по типам, возвращает только фиксированную категорию."""
    reasons = {
        'gaierror': 'dns', 'NameResolutionError': 'dns',
        'ConnectionResetError': 'connection_reset', 'ConnectionAbortedError': 'connection_reset',
        'BrokenPipeError': 'connection_reset', 'RemoteDisconnected': 'connection_closed',
        'ConnectTimeout': 'connect_timeout', 'ConnectTimeoutError': 'connect_timeout',
        'ReadTimeout': 'read_timeout', 'ReadTimeoutError': 'read_timeout',
        'Timeout': 'timeout',
        'SSLError': 'tls', 'ProxyError': 'proxy', 'ConnectionRefusedError': 'connection_refused',
    }
    pending, seen = [error], set()
    while pending and len(seen) < 20:
        current = pending.pop()
        if not isinstance(current, BaseException) or id(current) in seen:
            continue
        seen.add(id(current))
        reason = reasons.get(type(current).__name__)
        if reason:
            return reason
        pending.extend((current.__cause__, current.__context__, getattr(current, 'reason', None)))
        pending.extend(value for value in current.args if isinstance(value, BaseException))
    return 'timeout' if isinstance(error, TimeoutError) else 'connection'
