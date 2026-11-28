#!/bin/sh
# 로컬 시험용: Django가 test_ 로 시작하는 시험 DB를 만들 수 있게 한다. DB를 처음 만들 때 한 번 실행된다.
set -e
mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" -e "GRANT ALL PRIVILEGES ON \`test\_%\`.* TO '$MARIADB_USER'@'%'; FLUSH PRIVILEGES;"
