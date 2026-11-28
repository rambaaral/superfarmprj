from django.core.management.base import BaseCommand

from accounts import signup, withdrawal


class Command(BaseCommand):
    help = ("1시간마다 돌린다. 만료된 가입 대기 행·횟수 제한 통·오래된 로그인 실패 기록을 지우고(지금 사이트의 hpcm_cleanup), "
            "탈퇴한 지 1년이 지난 회원 정보를 지운다(D040).")

    def handle(self, *args, **options):
        result = signup.cleanup()
        result["members"] = withdrawal.purge_expired()
        self.stdout.write("정리: 가입 대기 {pending}행, 횟수 제한 {buckets}행, 로그인 실패 기록 {locks}행, "
                          "탈퇴 1년 지난 회원 정보 {members}건".format(**result))
