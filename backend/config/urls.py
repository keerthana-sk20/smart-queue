from django.urls import path

from config.views import (
    DatabaseHealthView,
    admin_dashboard,
    doctor_dashboard,
    home,
    login,
    logout,
    patient_dashboard,
    register,
    status_page,
)

urlpatterns = [
    path("", home, name="home"),
    path("register/", register, name="register"),
    path("login/", login, name="login"),
    path("logout/", logout, name="logout"),
    path("patient/", patient_dashboard, name="patient-dashboard"),
    path("doctor/", doctor_dashboard, name="doctor-dashboard"),
    path("admin/", admin_dashboard, name="admin-dashboard"),
    path("status/", status_page, name="status"),
    path("api/health/", DatabaseHealthView.as_view(), name="database-health"),
]
