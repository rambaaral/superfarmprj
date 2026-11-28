# 패키지 판 올리기와 취약점 점검(로컬 Docker). 저장소 맨 위에서 돌린다.
#   powershell -File docker\freeze.ps1           requirements.in으로 일회용 설치 → requirements.txt를 다시 쓴다 → 알려진 취약점 점검
#   powershell -File docker\freeze.ps1 -Audit    지금 requirements.txt만 점검한다(파일을 바꾸지 않는다)
# 점검 도구(pip-audit)는 일회용 컨테이너 안에만 깐다. 패키지 이름·판만 공개 취약점 DB(PyPI)에 조회한다.
param([switch]$Audit)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$image = "python:3.13-slim"
if (-not $Audit) {
    $frozen = docker run --rm -v "${root}:/src:ro" $image sh -c "pip install -q --no-cache-dir -r /src/requirements.in >/dev/null 2>&1 && pip freeze"
    if ($LASTEXITCODE -ne 0 -or -not $frozen) { throw "설치 실패" }
    [IO.File]::WriteAllLines((Join-Path $root "requirements.txt"), $frozen)
    Write-Host "requirements.txt를 다시 썼다:"; $frozen | ForEach-Object { Write-Host "  $_" }
}
docker run --rm -v "${root}:/src:ro" $image sh -c "pip install -q --no-cache-dir pip-audit >/dev/null 2>&1 && pip-audit -r /src/requirements.txt --strict"
if ($LASTEXITCODE -ne 0) { throw "알려진 취약점이 있거나 점검이 실패했다(위 출력)." }
Write-Host "알려진 취약점 없음. 판이 바뀌었으면 이미지 다시 빌드(docker compose build web) 뒤 전체 시험을 돌린다."
