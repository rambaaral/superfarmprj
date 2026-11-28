from django.apps import AppConfig


class QnaConfig(AppConfig):
    name = "qna"
    verbose_name = "Q&A"

    def ready(self):
        from . import withdrawal_hooks

        withdrawal_hooks.register()
