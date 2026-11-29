from django.apps import AppConfig


class ForumConfig(AppConfig):
    name = "forum"
    verbose_name = "이용자 포럼"

    def ready(self):
        from . import withdrawal_hooks

        withdrawal_hooks.register()
