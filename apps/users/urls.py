from django.urls import path

from . import management_views
from . import views

app_name = 'user'
urlpatterns = [
    path('user/captcha', views.Captcha.as_view(), name='captcha'),
    path('user/language', views.Language.as_view(), name='language'),
    path('user/profile', views.User.as_view(schema=None), name='profile_alias'),
    path('user/test', views.User.as_view(schema=None), name='user_test'),
    path('user_manage/batch_delete', management_views.DeleteAccounts.as_view(), name='batch_delete'),
    path('user_manage/password', management_views.TemporaryPassword.as_view(), name='temporary_password'),
    path('user_manage', management_views.Accounts.as_view(), name='accounts'),
    path(
        'user_manage/<int:current_page>/<int:page_size>', management_views.AccountPage.as_view(), name='account_page'
    ),
    path('user_manage/<int:user_id>', management_views.AccountDetail.as_view(), name='account_detail'),
    path(
        'user_manage/<int:user_id>/re_password',
        management_views.ResetAccountPassword.as_view(),
        name='account_password',
    ),
    path('user/current/initial_password', management_views.InitialPassword.as_view(), name='initial_password'),
    path('user', views.User.as_view(), name='profile'),
    path('user/list', views.Directory.as_view(), name='list'),
    path('user/login', views.Login.as_view(), name='login'),
    path('user/logout', views.Logout.as_view(), name='logout'),
    path('user/register', views.Register.as_view(), name='register'),
    path('user/send_email', views.SendEmail.as_view(), name='send_email'),
    path('user/check_code', views.CheckCode.as_view(), name='check_code'),
    path('user/re_password', views.RePasswordView.as_view(), name='re_password'),
    path('user/current/send_email', views.SendEmailToCurrentUserView.as_view(), name='send_email_current'),
    path('user/current/reset_password', views.ResetCurrentUserPasswordView.as_view(), name='reset_password_current'),
]
