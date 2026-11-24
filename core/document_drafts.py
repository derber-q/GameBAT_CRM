"""Подтверждение успешного создания очищает только соответствующий черновик."""
import uuid


def complete_document_draft(request, kind, token):
    if kind not in ('sale', 'supply'):
        return
    try:
        token = str(uuid.UUID(str(token)))
    except (ValueError, TypeError, AttributeError):
        return
    completed = request.session.get('document_draft_completed', [])
    entry = {'kind': kind, 'token': token}
    request.session['document_draft_completed'] = [row for row in completed if row != entry][-39:] + [entry]
