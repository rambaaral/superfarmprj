from django.apps import AppConfig


class ApplicationsConfig(AppConfig):
    name = "applications"
    verbose_name = "이용신청"

    def ready(self):
        from . import mailer, service, withdrawal_hooks

        withdrawal_hooks.register()
        # 보관(M5): 보관이 시작된 신청은 바꿀 수 없다.
        from . import archive

        if archive.started not in service.archive_started_checks:
            service.archive_started_checks.append(archive.started)
        # 메일 예약(M4): 신청이 바뀐 뒤(커밋 뒤) 대기열에 넣는다. 보내는 일은 예약 작업 hpc_send_mail이 한다.
        service.application_changed.connect(mailer.on_changed, dispatch_uid="hpc-mail-queue")
