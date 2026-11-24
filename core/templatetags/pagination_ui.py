"""Общая навигация сохраняет фильтры и независимые страницы соседних списков."""
from django import template
from django.http import QueryDict

register = template.Library()


@register.inclusion_tag('core/_pagination.html', takes_context=True)
def page_navigation(context, page, parameter='page', label='Страницы', anchor=''):
    request = context.get('request')
    params = request.GET.copy() if request else QueryDict('', mutable=True)
    parameter = parameter or 'page'
    fragment = '#' + anchor.lstrip('#') if anchor else ''
    def url(number):
        values = params.copy()
        values[parameter] = str(number)
        return '?' + values.urlencode() + fragment
    return {
        'page': page, 'parameter': parameter, 'label': label,
        'action': (request.path if request else '') + fragment,
        'hidden_fields': [(key, value) for key, values in params.lists() if key != parameter
                          for value in values],
        'previous_url': url(page.previous_page_number()) if page and page.has_previous() else '',
        'next_url': url(page.next_page_number()) if page and page.has_next() else '',
    }
