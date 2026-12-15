from django.urls import path
from . import notification_views, views

app_name = 'wholesale_bot'
urlpatterns = [
    path('pending-orders/', notification_views.pending, name='pending_orders'),
    path('notifications/', notification_views.status, name='notification_status'),
    path('notifications/<int:attention_id>/acknowledge/', notification_views.acknowledge, name='acknowledge'),
    path('service-state/', views.service_state, name='service_state'),
    path('', views.dashboard, name='dashboard'),
    path('configuration/', views.configuration, name='configuration'),
    path('customers/<int:pk>/', views.customer_action, name='customer_action'),
    path('retry/<str:kind>/<int:pk>/', views.retry, name='retry'),
    path('orders/<uuid:pk>/original/', views.original, name='original'),
]
