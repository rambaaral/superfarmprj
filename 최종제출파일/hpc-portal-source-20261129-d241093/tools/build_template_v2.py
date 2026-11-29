"""신청서 양식 판 2([별지 제5호 서식] 초고성능컴퓨터 사용자 계정 신청서)의 HWPX를 판 1 파일에서 만든다(결정 P018).

판 2의 공식 HWPX 원본이 없어, 같은 표를 쓰는 판 1 파일(app/applications/resources/application.hwpx)을 고쳐 만든다:
  1. 맨 위의 「붙임 | 초고성능컴퓨터 공동활용 신청서」 상자를 「[별지 제5호 서식]」 한 줄로 바꾼다.
  2. 표 아래의 「* 사용료 부과 여부 : …」 줄을 지운다(사용료는 신청 때 받지 않고 선발 때 알린다).
  3. 그 밖의 표(신청 항목 19행·개인정보 안내·제18조·제21조)는 그대로 둔다. [별지 5]와 문구가 같다.
계정 구분을 항목마다 한 줄로 쓰는 것, 동의·미동의 표시 등은 문서를 채울 때(applications/mapped.py) 한다.

쓰는 법(lxml이 필요하므로 컨테이너에서):
  docker compose exec -T -u root web python /tools/build_template_v2.py   # compose가 tools를 붙이지 않으면 아래처럼
  docker compose run --rm -u root -v ./tools:/tools web python /tools/build_template_v2.py
같은 입력이면 같은 바이트가 나온다(항목 순서·시각을 원본 그대로 쓴다). 끝나면 sha256을 낸다 — applications/formtpl.py의 BUILTIN과 맞춘다.
"""
import copy
import hashlib
import sys
import zipfile
from pathlib import Path

from lxml import etree

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
NS = {"hp": HP}
APP = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app")
SOURCE = APP / "applications" / "resources" / "application.hwpx"
TARGET = APP / "applications" / "resources" / "application-v2.hwpx"
SOURCE_SHA = "d6aa445e660414e97cd9ede5faf09466a1a8d33b1bd997635b8d8ed47f799e27"
FORM_NO = "[별지 제5호 서식]"


def text_of(node):
    return "".join(node.itertext())


def main():
    raw = SOURCE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA:
        raise SystemExit("판 1 파일이 알던 것과 다르다")
    with zipfile.ZipFile(SOURCE) as src:
        infos = src.infolist()
        blobs = {info.filename: src.read(info.filename) for info in infos}
    dom = etree.fromstring(blobs["Contents/section0.xml"], etree.XMLParser(remove_blank_text=False, resolve_entities=False, no_network=True))
    top = dom.xpath("/*/hp:p", namespaces=NS)

    # 1. 맨 위 상자(1행 3열 표)를 글자 한 줄로. 첫 문단은 구역 설정(secPr)을 들고 있으므로 문단은 두고 표만 뺀다.
    first = top[0]
    tables = first.xpath(".//hp:tbl", namespaces=NS)
    if len(tables) != 1 or (tables[0].get("rowCnt"), tables[0].get("colCnt")) != ("1", "3") or "붙임" not in text_of(tables[0]):
        raise SystemExit("맨 위 상자가 알던 모양이 아니다")
    box = tables[0]
    # 글자·문단 모양은 표 아래 「* 사용료 부과 여부」 줄의 것을 쓴다(왼쪽 맞춤의 본문 글자 — [별지 5]의 머리 문구와 같은 자리·크기).
    fee = [p for p in top if "사용료 부과 여부" in "".join(text_of(t) for t in p.xpath("./hp:run/hp:t", namespaces=NS))]
    if len(fee) != 1:
        raise SystemExit("사용료 줄을 찾지 못했다")
    fee_run = fee[0].xpath("./hp:run[hp:t]", namespaces=NS)[0]
    holder = box.getparent()
    holder.remove(box)
    first.set("paraPrIDRef", fee[0].get("paraPrIDRef", first.get("paraPrIDRef")))
    run = etree.SubElement(first, "{%s}run" % HP)
    run.set("charPrIDRef", fee_run.get("charPrIDRef", "0"))
    etree.SubElement(run, "{%s}t" % HP).text = FORM_NO
    for seg in first.xpath("./hp:linesegarray", namespaces=NS):  # 예전 줄 배치 정보는 버려 다시 흐르게 한다
        first.remove(seg)

    # 2. 사용료 줄 삭제
    fee[0].getparent().remove(fee[0])

    # 3. 남은 표가 알던 모양인지 확인
    shapes = [(t.get("rowCnt"), t.get("colCnt")) for t in dom.xpath("//hp:tbl", namespaces=NS)]
    if shapes != [("19", "11"), ("6", "2"), ("2", "1"), ("3", "2")]:
        raise SystemExit(f"표 모양이 다르다: {shapes}")

    body = etree.tostring(dom, encoding="UTF-8", xml_declaration=False)
    blobs["Contents/section0.xml"] = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + body + b"\n"
    blobs["Preview/PrvText.txt"] = "".join(text_of(t) + "\n" for t in dom.xpath("//hp:t", namespaces=NS)).encode("utf-8")
    with zipfile.ZipFile(TARGET, "w") as dst:
        for info in infos:
            if info.filename == "Preview/PrvImage.png":  # 판 1 모양의 미리보기 그림은 넣지 않는다
                continue
            entry = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            entry.compress_type = info.compress_type
            entry.external_attr = info.external_attr
            dst.writestr(entry, blobs[info.filename])
    print(TARGET, hashlib.sha256(TARGET.read_bytes()).hexdigest(), TARGET.stat().st_size)


if __name__ == "__main__":
    main()
