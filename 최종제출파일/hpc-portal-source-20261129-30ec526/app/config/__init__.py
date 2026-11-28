"""PyMySQL을 Django의 MySQL 드라이버로 쓴다.

운영 호스팅은 mysqlclient(C 확장)를 설치할 수 없다고 안내한다.
Django는 드라이버 판 번호를 mysqlclient 기준으로 검사하므로 판 번호를 맞춰 준다.
"""
import pymysql

pymysql.version_info = (2, 2, 7, "final", 0)
pymysql.install_as_MySQLdb()
