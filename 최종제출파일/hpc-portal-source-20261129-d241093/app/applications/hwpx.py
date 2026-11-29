"""신청서 HWPX 채우기. feature-lab documents.php의 hpc_fill_hwpx()(legacy 엔진)를 옮긴 것.

가능성 시험(hpc-site output/django-probe-20261123/app/probe/hwpx.py)에서 PHP 결과와 항목별 바이트 일치를 확인한 코드를 가져왔다.
줄 순서와 규칙을 PHP 원본과 맞춰 두었다. 고칠 때는 docs/m3/php-ref/ref.php 기준값(applications/tests/testdata/php-ref)과 다시 대조한다.

M3에서 더한 것: 화면의 입력 검사를 거치지 않은 자료(옮겨 온 자료)도 PHP와 같은 결과가 나오게 했다.
- 없는 항목·None·불 값·숫자는 PHP가 글자로 바꾸는 규칙대로 쓴다(_s).
- 작성일은 PHP 날짜 읽기가 받는 형식 가운데 날짜로 뜻이 정해지는 것들을 받는다(_php_date). 「내일」 같은 상대 표현과 빈 값은 받지 않는다.
"""
import copy
import re
import zipfile
from datetime import date, datetime, timedelta, timezone

from lxml import etree

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HH = "http://www.hancom.co.kr/hwpml/2011/head"
HC = "http://www.hancom.co.kr/hwpml/2011/core"
NS = {"hp": HP, "hh": HH}

DOMAINS = ["농업기초", "식량", "원예", "축산", "식물", "동물", "미생물", "보건", "의료", "기타"]
USAGE_PERIOD_DEFAULT = "2027. 1. 1. ~ 2027. 6. 30."


class TemplateError(RuntimeError):
    pass


def _truthy(value):
    """PHP의 참·거짓 규칙(빈 문자열, '0', 0, 빈 목록, None은 거짓)."""
    return value not in (None, "", "0", 0, False, [], {})


def _s(value):
    """PHP가 값을 글자로 이어 붙일 때의 모양: null·false는 빈 글자, true는 1, 2.0은 2."""
    if value is None or value is False:
        return ""
    if value is True:
        return "1"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, (list, dict)):
        return "Array"
    return str(value)


_MONTHS = {name: i + 1 for i, name in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"])}
_MONTHS.update({name[:3]: number for name, number in list(_MONTHS.items())})
_DATE_SHAPES = [  # (정규식, 연·월·일이 잡히는 순서. 대문자 M은 달 이름)
    (r"(\d{4})-(\d{1,2})-(\d{1,2})", "ymd"), (r"(\d{4})/(\d{1,2})/(\d{1,2})", "ymd"), (r"(\d{4})(\d{2})(\d{2})", "ymd"),
    (r"(\d{1,2})/(\d{1,2})/(\d{4})", "mdy"), (r"(\d{1,2})-(\d{1,2})-(\d{4})", "dmy"), (r"(\d{2})-(\d{2})-(\d{2})", "ymd"),
    (r"(\d{1,2}) ([A-Za-z]+) (\d{4})", "dMy"), (r"([A-Za-z]+) (\d{1,2}),? (\d{4})", "Mdy"),
]
_TIME_TAIL = r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?"


def _php_date(value):
    """PHP new DateTimeImmutable(값)이 읽는 날짜 가운데 뜻이 정해지는 형식. (연, 월, 일)을 돌려준다."""
    text = _s(value).strip()
    stamp = re.fullmatch(r"@(\d+)", text)
    if stamp:
        day = datetime.fromtimestamp(int(stamp.group(1)), tz=timezone.utc)
        return day.year, day.month, day.day
    for shape, order in _DATE_SHAPES:
        found = re.fullmatch(shape + _TIME_TAIL, text)
        if not found:
            continue
        parts = dict(zip(order.lower(), found.groups()))
        month = _MONTHS.get(parts["m"].lower()) if "M" in order else int(parts["m"])
        year, day = int(parts["y"]), int(parts["d"])
        if len(parts["y"]) == 2:
            year += 2000 if year < 70 else 1900
        if not month or not 1 <= month <= 12 or not 1 <= day <= 31:
            break
        moved = date(year, month, 1) + timedelta(days=day - 1)  # 2월 30일은 PHP처럼 3월 2일로 넘어간다
        return moved.year, moved.month, moved.day
    raise TemplateError("작성일을 읽을 수 없습니다.")


def _text(node):
    return "".join(node.itertext())


def _parse(raw):
    return etree.fromstring(raw, etree.XMLParser(remove_blank_text=False, resolve_entities=False, no_network=True))


def _serialize(root):
    body = etree.tostring(root, encoding="UTF-8", xml_declaration=False)
    return b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + body + b"\n"


def usage_period(data):
    for key in ("_usage_period", "period"):
        value = data.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip() != "":
            return str(value)
    return USAGE_PERIOD_DEFAULT


def fill_hwpx(data, out_path, template_path):
    with zipfile.ZipFile(template_path) as src:
        infos = src.infolist()
        blobs = {info.filename: src.read(info.filename) for info in infos}

    dom = _parse(blobs["Contents/section0.xml"])
    header = _parse(blobs["Contents/header.xml"])

    tables = dom.xpath("//hp:tbl", namespaces=NS)
    table = tables[1] if len(tables) > 1 else None
    # 양식 모양을 고정한다. 다른 양식이 들어오면 만들지 않는다.
    if table is None or table.get("rowCnt") != "19" or table.get("colCnt") != "11":
        raise TemplateError("양식 버전 불일치")
    table.set("pageBreak", "CELL")
    table.set("noAdjust", "0")
    table.xpath("./hp:pos", namespaces=NS)[0].set("treatAsChar", "0")

    def cell_at(row, col):
        found = table.xpath(
            './hp:tr/hp:tc[hp:cellAddr[@rowAddr="%d" and @colAddr="%d"]]' % (row, col), namespaces=NS
        )
        return found[0] if found else None

    # 표가 쪽을 넘어 나뉘어도 아래 테두리가 남게 한다.
    last_cell = cell_at(18, 0)
    border = copy.deepcopy(
        header.xpath('//hh:borderFill[@id="%s"]' % last_cell.get("borderFillIDRef"), namespaces=NS)[0]
    )
    max_border = max(int(b.get("id")) for b in header.xpath("//hh:borderFill", namespaces=NS))
    border.set("id", str(max_border + 1))
    bottom = border.xpath("./hh:bottomBorder", namespaces=NS)[0]
    bottom.set("type", "SOLID")
    bottom.set("width", "0.4 mm")
    border_list = header.xpath("//hh:borderFills", namespaces=NS)[0]
    border.tail = None
    border_list.append(border)
    border_list.set("itemCnt", str(len(header.xpath("//hh:borderFill", namespaces=NS))))
    last_cell.set("borderFillIDRef", str(max_border + 1))

    char_list = header.xpath("//hh:charProperties", namespaces=NS)[0]
    styles = {}

    def write(row, col, value):
        cell = cell_at(row, col)
        if cell is None:
            raise TemplateError("양식 입력 위치 없음")
        sub = cell.xpath("./hp:subList", namespaces=NS)[0]
        para = sub.xpath("./hp:p", namespaces=NS)[0]
        runs = para.xpath("./hp:run", namespaces=NS)
        char = runs[0].get("charPrIDRef", "") if runs else "0"
        if char not in styles:
            old = header.xpath('//hh:charPr[@id="%s"]' % char, namespaces=NS)[0]
            clone = copy.deepcopy(old)
            new_id = str(len(header.xpath("//hh:charPr", namespaces=NS)))
            clone.set("id", new_id)
            clone.set("textColor", "#000000")
            clone.set("height", "1000")
            clone.tail = None
            char_list.append(clone)
            char_list.set("itemCnt", str(len(header.xpath("//hh:charPr", namespaces=NS))))
            styles[char] = new_id
        char = styles[char]
        attrs = dict(para.attrib)
        # 문단·글자 모양은 남기고, 예전 줄 배치 정보는 버려 다시 흐르게 한다.
        for child in list(sub):
            sub.remove(child)
        sub.text = None
        for line in _s(value).replace("\r", "").split("\n"):
            q = etree.SubElement(sub, "{%s}p" % HP, attrs)
            q.set("id", "0")
            run = etree.SubElement(q, "{%s}run" % HP)
            run.set("charPrIDRef", char or "0")
            t = etree.SubElement(run, "{%s}t" % HP)
            t.text = line

    category = data.get("account_type")
    if category is None:
        category = "공동활용"
    text = "".join(_text(t) for t in cell_at(1, 2).xpath(".//hp:t", namespaces=NS))
    text = re.sub(
        r"[□■]\s*(운영자|전용|공동활용)",
        lambda m: ("■" if m.group(1) == category else "□") + " " + m.group(1),
        text,
    )
    write(1, 2, text)
    write(2, 2, "%s / %s" % (_s(data.get("organization")), _s(data.get("department"))))
    for key, col in (("position", 0), ("name", 2), ("email", 4), ("phone", 8)):
        write(5, col, data.get(key))
    domains = data.get("domains")
    if not isinstance(domains, (list, dict)):
        raise TemplateError("업무분야 자료 오류")  # PHP도 여기서 멈춘다(in_array에 배열이 아닌 값)
    domains = [v for v in (domains.values() if isinstance(domains, dict) else domains) if isinstance(v, str)]
    fields = [("■" if v in domains else "□") + v for v in DOMAINS]
    write(6, 2, "  ".join(fields[:5]) + "\n" + "  ".join(fields[5:]))
    write(8, 2, _s(data.get("project")) + (" (%s)" % _s(data.get("project_no")) if _truthy(data.get("project_no")) else ""))
    write(9, 2, data.get("purpose"))
    write(10, 2, data.get("method"))
    write(12, 1, usage_period(data))
    write(12, 5, "%s 노드" % _s(data.get("nodes")))
    write(12, 9, "%s GB" % _s(data.get("disk")))
    write(13, 2, data.get("programs"))
    write(15, 2, "(1안) %s  (2안) %s" % (_s(data.get("account1")), _s(data.get("account2"))))
    for row in (16, 17):
        old = "".join(_text(t) for t in cell_at(row, 2).xpath(".//hp:t", namespaces=NS))
        agreed = _truthy(data.get("privacy" if row == 16 else "security"))
        write(row, 2, re.sub(r"□\s*동의", "■ 동의", old, count=1) if agreed else old)
    year, month, day = _php_date(data.get("date"))
    write(
        18,
        0,
        "%d 년 %d 월 %d 일\n신청인  %s                 (날인)\n확인자(부서장)  %s                 (날인)"
        % (year, month, day, _s(data.get("name")), _s(data.get("approver"))),
    )

    for t in dom.xpath("//hp:t", namespaces=NS):
        if "사용료 부과 여부" in _text(t):
            para = t.getparent().getparent()
            para_pr = copy.deepcopy(
                header.xpath('//hh:paraPr[@id="%s"]' % para.get("paraPrIDRef"), namespaces=NS)[0]
            )
            new_id = str(len(header.xpath("//hh:paraPr", namespaces=NS)))
            para_pr.set("id", new_id)
            for m in para_pr.iter("{%s}prev" % HC):
                m.set("value", "1000")
            for m in para_pr.iter("{%s}intent" % HC):
                m.set("value", "0")
            para_list = header.xpath("//hh:paraProperties", namespaces=NS)[0]
            para_pr.tail = None
            para_list.append(para_pr)
            para_list.set("itemCnt", str(len(header.xpath("//hh:paraPr", namespaces=NS))))
            para.set("paraPrIDRef", new_id)
            nodes = para.xpath(".//hp:t", namespaces=NS)
            for node in nodes:
                for child in list(node):
                    node.remove(child)
                node.text = ""  # 빈 글자 노드를 남겨 PHP와 같은 모양(<hp:t></hp:t>)으로 쓴다
            fee = data.get("fee")
            nodes[0].text = "* 사용료 부과 여부 : %s 유상사용 신청    %s 무상사용 신청" % (
                "■" if fee == "paid" else "□",
                "■" if fee == "free" else "□",
            )
            for seg in para.xpath("./hp:linesegarray", namespaces=NS):
                para.remove(seg)
            break

    blobs["Contents/header.xml"] = _serialize(header)
    blobs["Contents/section0.xml"] = _serialize(dom)
    preview = "".join(_text(t) + "\n" for t in dom.xpath("//hp:t", namespaces=NS))
    blobs["Preview/PrvText.txt"] = preview.encode("utf-8")

    # 파이썬 zipfile은 항목을 제자리에서 바꾸지 못해 새로 쓴다. 항목 순서와 압축 방식은 양식 그대로 두고
    # (mimetype은 맨 앞·무압축), 빈 양식의 미리보기 그림만 뺀다.
    with zipfile.ZipFile(out_path, "w") as dst:
        for info in infos:
            if info.filename == "Preview/PrvImage.png":
                continue
            entry = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            entry.compress_type = info.compress_type
            entry.external_attr = info.external_attr
            dst.writestr(entry, blobs[info.filename])
