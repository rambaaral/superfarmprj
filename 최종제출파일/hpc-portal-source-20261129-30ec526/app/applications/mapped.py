"""신청서 HWPX 채우기 — mapped 방식(판 2부터, 결정 P018). 판의 schema["doc"]에 적힌 표의 칸 좌표대로 값을 쓴다.

판 1(legacy, hwpx.fill_hwpx)과 같은 방법으로 칸을 쓴다: 칸의 첫 문단·첫 글자 모양을 본떠 줄마다 문단을 새로 만들고,
예전 줄 배치 정보는 버려 다시 흐르게 한다. 표가 쪽을 넘어 나뉘어도 아래 테두리가 남게 하는 처리도 같다.
판 1의 코드는 옛 PHP와 바이트까지 같아야 해서 건드리지 않고, 필요한 부분을 여기에 따로 두었다.

칸 종류(kind):
  text     template의 {항목}을 값으로 바꾼다. 줄바꿈(\\n)마다 문단 하나.
  choice   lines의 [값, 글자]마다 한 문단: 고른 값은 ■, 나머지는 □ (계정 구분 — 항목마다 한 줄).
  multi    여러 개 고르는 항목(업무분야): ■·□ + 글자를 per_line개씩 한 줄에.
  consent  「□ 동의 □ 미동의」 줄에서 고른 쪽을 ■로. 그 아래 안내 문장(※ …)은 양식의 글자 그대로 둔다.
  sign     작성일, 신청인 (날인), 확인자(부서장) (날인) 세 줄.
"""
import copy
import functools
import re
import zipfile

from lxml import etree

from .hwpx import HH, HP, NS, TemplateError, _parse, _php_date, _s, _serialize, _text, _truthy

PLACEHOLDER = re.compile(r"\{([a-z0-9_]{1,40})\}")
SIGN_MARK = "(날인)"


def date_text(value):
    """2027-01-01 → 「2027. 1. 1.」. 읽을 수 없으면 빈 글자."""
    found = re.match(r"\A(\d{4})-(\d{2})-(\d{2})\Z", _s(value))
    return f"{int(found.group(1))}. {int(found.group(2))}. {int(found.group(3))}." if found else ""


def values(data):
    """template의 {항목}에 넣을 값. 저장된 항목 그대로에 문서용으로 다듬은 것을 더한다."""
    out = {key: _s(value) for key, value in (data or {}).items() if not isinstance(value, (list, dict))}
    out["project_no_paren"] = " (%s)" % _s(data.get("project_no")) if _truthy(data.get("project_no")) else ""
    out["period_start_text"] = date_text(data.get("period_start"))
    out["period_end_text"] = date_text(data.get("period_end"))
    out["disk_unit"] = _s(data.get("disk_unit")) or "GB"
    return out


def fill_template(template, data):
    known = values(data)
    return PLACEHOLDER.sub(lambda m: known.get(m.group(1), ""), str(template))


def _mark(chosen):
    return "■" if chosen else "□"


def _consent_lines(old_lines, value):
    """「□ 동의 □ 미동의」 줄만 고친다. 값이 참이면 동의에, 거짓(명시)이면 미동의에 ■. 정해지지 않았으면 둘 다 □."""
    out = []
    for line in old_lines:
        if re.search(r"[□■]\s*동의", line) and "미동의" in line:
            line = re.sub(r"[□■](\s*)동의", lambda m: _mark(value is True) + m.group(1) + "동의", line, count=1)
            line = re.sub(r"[□■](\s*)미동의", lambda m: _mark(value is False) + m.group(1) + "미동의", line, count=1)
        out.append(line)
    return "\n".join(out)


# 서명 칸의 자리([별지 5] 원본에서 잰 비율). 길이 단위는 HWPUNIT(1/7200인치) — 채운 글자는 10pt라 한글 한 자가 1000이다.
SIGN_INDENT = 26500   # 신청인·확인자 줄의 들여쓰기(칸 너비의 56%쯤)
SIGN_RIGHT = 3000     # 「(날인)」 뒤에 남기는 오른쪽 여유
SIGN_GAP = 8          # 이름과 「(날인)」 사이의 빈칸 수(긴 쪽 줄 기준)
SIGN_CELL_PAD = 141   # 칸 안쪽 여백
SPACE_WIDTH = 500     # 빈칸 하나의 너비(어림)


def _width(text):
    """글자 너비 어림(10pt): 한글·한자·전각은 1000, 빈칸은 SPACE_WIDTH, 그 밖(영문·숫자·기호)은 550."""
    return sum(1000 if ord(ch) >= 0x1100 else SPACE_WIDTH if ch == " " else 550 for ch in text)


def fill(data, out_path, template_path, schema):
    doc = (schema or {}).get("doc") or {}
    with zipfile.ZipFile(template_path) as src:
        infos = src.infolist()
        blobs = {info.filename: src.read(info.filename) for info in infos}
    dom = _parse(blobs["Contents/section0.xml"])
    header = _parse(blobs["Contents/header.xml"])
    tables = dom.xpath("//hp:tbl", namespaces=NS)
    try:
        table = tables[int(doc.get("table", 0))]
    except (IndexError, TypeError, ValueError):
        raise TemplateError("양식 버전 불일치")
    if table.get("rowCnt") != str(doc.get("rows")) or table.get("colCnt") != str(doc.get("cols")):
        raise TemplateError("양식 버전 불일치")
    table.set("pageBreak", "CELL")
    table.set("noAdjust", "0")
    table.xpath("./hp:pos", namespaces=NS)[0].set("treatAsChar", "0")

    def cell_at(row, col):
        found = table.xpath('./hp:tr/hp:tc[hp:cellAddr[@rowAddr="%d" and @colAddr="%d"]]' % (int(row), int(col)), namespaces=NS)
        if not found:
            raise TemplateError("양식 입력 위치 없음")
        return found[0]

    def lines_of(cell):
        return ["".join(_text(t) for t in p.xpath(".//hp:t", namespaces=NS)) for p in cell.xpath("./hp:subList/hp:p", namespaces=NS)]

    # 표가 쪽을 넘어 나뉘어도 아래 테두리가 남게 한다(마지막 행의 첫 칸).
    last_cell = cell_at(int(doc["rows"]) - 1, 0)
    border = copy.deepcopy(header.xpath('//hh:borderFill[@id="%s"]' % last_cell.get("borderFillIDRef"), namespaces=NS)[0])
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

    def write(cell, value):
        sub = cell.xpath("./hp:subList", namespaces=NS)[0]
        para = sub.xpath("./hp:p", namespaces=NS)[0]
        runs = para.xpath("./hp:run", namespaces=NS)
        char = runs[0].get("charPrIDRef", "") if runs else "0"
        if char not in styles:
            clone = copy.deepcopy(header.xpath('//hh:charPr[@id="%s"]' % char, namespaces=NS)[0])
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
        for child in list(sub):
            sub.remove(child)
        sub.text = None
        for line in _s(value).replace("\r", "").split("\n"):
            q = etree.SubElement(sub, "{%s}p" % HP, attrs)
            q.set("id", "0")
            run = etree.SubElement(q, "{%s}run" % HP)
            run.set("charPrIDRef", char or "0")
            etree.SubElement(run, "{%s}t" % HP).text = line

    para_list = header.xpath("//hh:paraProperties", namespaces=NS)[0]

    def para_style(base, align, left=0):
        """문단 모양 base를 본떠 정렬·왼쪽 여백만 바꾼 새 문단 모양의 번호."""
        clone = copy.deepcopy(header.xpath('//hh:paraPr[@id="%s"]' % base, namespaces=NS)[0])
        new_id = str(max(int(p.get("id")) for p in header.xpath("//hh:paraPr", namespaces=NS)) + 1)
        clone.set("id", new_id)
        clone.xpath("./hh:align", namespaces=NS)[0].set("horizontal", align)
        # 여백은 두 군데에 적혀 있다: 새 단위(case)는 그대로, 옛 단위(default)는 두 배
        for path, scale in ((".//hp:case//*[local-name()='left']", 1), (".//hp:default//*[local-name()='left']", 2)):
            for node in clone.xpath(path, namespaces=NS):
                node.set("value", str(int(left) * scale))
        clone.tail = None
        para_list.append(clone)
        para_list.set("itemCnt", str(len(header.xpath("//hh:paraPr", namespaces=NS))))
        return new_id

    def write_sign(cell):
        """[별지 5]의 서명 칸 모양: 작성일은 가운데, 신청인·확인자 줄은 오른쪽으로 들여 같은 자리에서 시작하고 「(날인)」이 오른쪽 끝 가까이에 온다.
        이름이 길면 들여쓰기를 줄여 한 줄에 담는다(그래도 넘치면 줄이 넘어간다)."""
        year, month, day = _php_date(data.get("date"))
        heads = ["신청인  " + _s(data.get("name")), "확인자(부서장)  " + _s(data.get("approver"))]
        widest = max(_width(head) for head in heads)
        lines = [head + " " * (SIGN_GAP + round((widest - _width(head)) / SPACE_WIDTH)) + SIGN_MARK for head in heads]
        write(cell, "%d 년 %d 월 %d 일\n%s\n%s" % (year, month, day, lines[0], lines[1]))
        try:
            room = int(cell.xpath("./hp:cellSz/@width", namespaces=NS)[0]) - 2 * SIGN_CELL_PAD
        except (IndexError, ValueError):
            room = 0
        left = max(0, min(SIGN_INDENT, room - SIGN_RIGHT - max(_width(line) for line in lines)))
        paras = cell.xpath("./hp:subList/hp:p", namespaces=NS)
        base = paras[0].get("paraPrIDRef", "0")
        paras[0].set("paraPrIDRef", para_style(base, "CENTER"))
        indented = para_style(base, "LEFT", left)
        for para in paras[1:]:
            para.set("paraPrIDRef", indented)

    data = data or {}
    for spec in doc.get("cells") or []:
        try:
            row, col = spec["cell"]
            kind = spec["kind"]
        except (KeyError, TypeError, ValueError):
            raise TemplateError("양식 설정 오류")
        cell = cell_at(row, col)
        if kind == "text":
            write(cell, fill_template(spec.get("template", ""), data))
        elif kind == "choice":
            chosen = _s(data.get(spec.get("field")))
            write(cell, "\n".join(" %s %s" % (_mark(chosen == str(value)), label) for value, label in spec.get("lines") or []))
        elif kind == "multi":
            picked = data.get(spec.get("field"))
            picked = [v for v in (picked if isinstance(picked, list) else []) if isinstance(v, str)]
            names = [str(v) for v in spec.get("values") or schema_options(schema, spec.get("field"))]
            marks = [_mark(v in picked) + v for v in names]
            per_line = max(1, int(spec.get("per_line") or len(marks) or 1))
            write(cell, "\n".join("  ".join(marks[i:i + per_line]) for i in range(0, len(marks), per_line)))
        elif kind == "consent":
            value = data.get(spec.get("field"))
            write(cell, _consent_lines(lines_of(cell), True if value is True else False if value is False else None))
        elif kind == "sign":
            write_sign(cell)
        else:
            raise TemplateError("양식 설정 오류")

    blobs["Contents/header.xml"] = _serialize(header)
    blobs["Contents/section0.xml"] = _serialize(dom)
    blobs["Preview/PrvText.txt"] = "".join(_text(t) + "\n" for t in dom.xpath("//hp:t", namespaces=NS)).encode("utf-8")
    with zipfile.ZipFile(out_path, "w") as dst:
        for info in infos:
            if info.filename == "Preview/PrvImage.png":
                continue
            entry = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            entry.compress_type = info.compress_type
            entry.external_attr = info.external_attr
            dst.writestr(entry, blobs[info.filename])


def schema_options(schema, key):
    for spec in (schema or {}).get("fields") or []:
        if spec.get("key") == key:
            return [str(o.get("value", "")) for o in spec.get("options") or []]
    return []


@functools.lru_cache(maxsize=16)
def _notice_cache(template_path, sha, numbers):
    with zipfile.ZipFile(template_path) as src:
        dom = _parse(src.read("Contents/section0.xml"))
    tables = dom.xpath("//hp:tbl", namespaces=NS)
    out = []
    for number in numbers:
        if not 0 <= number < len(tables):
            continue
        rows = []
        for tr in tables[number].xpath("./hp:tr", namespaces=NS):
            cells = []
            for tc in tr.xpath("./hp:tc", namespaces=NS):
                lines = ["".join(_text(t) for t in p.xpath(".//hp:t", namespaces=NS)).strip()
                         for p in tc.xpath("./hp:subList/hp:p", namespaces=NS)]
                cells.append([line for line in lines if line != ""])
            rows.append(cells)
        if rows:
            out.append(rows)
    return out


def notices(template_path, sha, schema):
    """양식 뒤쪽의 안내 표(개인정보 수집·이용 안내, 제18조·제21조)를 문서에 적힌 글자 그대로 읽는다.
    웹의 확인 영역이 이것을 보여 준다 — 화면과 출력 문서의 안내문이 따로 놀지 않게 문서를 원본으로 삼는다.
    돌려주는 것: 표마다 [행마다 [칸마다 [줄 …]]]. 첫 행이 한 칸이면 그 표의 제목이다."""
    numbers = tuple(int(n) for n in (schema or {}).get("notice_tables") or [] if isinstance(n, int))
    return _notice_cache(str(template_path), str(sha), numbers)


# 문서 형식 선언의 바이트 모양: UTF-8뿐 아니라 UTF-16(두 바이트 순서)으로 적은 XML도 본다(P031)
_DTD_MARKS = tuple(word.encode(codec) for word in ("<!DOCTYPE", "<!ENTITY") for codec in ("utf-8", "utf-16-le", "utf-16-be"))


def hwpx_shape(path):
    """올린 HWPX의 표 모양(관리 화면의 확인용): [(행 수, 열 수) …]. 읽을 수 없으면 TemplateError."""
    try:
        with zipfile.ZipFile(path) as src:
            for info in src.infolist():
                # 문서 형식 선언·개체 선언(바깥 파일을 끌어오는 XXE의 통로)이 든 묶음은 받지 않는다. 우리 읽개는 풀지 않지만
                # 채운 문서에 그 선언이 그대로 실려 변환 도구나 받는 사람의 프로그램으로 넘어가기 때문이다.
                if info.filename.lower().endswith((".xml", ".hpf", ".rdf")):
                    if info.file_size > 20 * 1024 * 1024:   # 전에는 큰 항목을 검사 없이 지나쳤다(P031)
                        raise TemplateError("양식 파일의 XML 항목이 너무 큽니다.")
                    blob = src.read(info.filename)
                    if any(mark in blob for mark in _DTD_MARKS):
                        raise TemplateError("양식 파일에 문서 형식 선언(DOCTYPE·ENTITY)이 있어 받을 수 없습니다.")
            dom = _parse(src.read("Contents/section0.xml"))
            _parse(src.read("Contents/header.xml"))
    except (zipfile.BadZipFile, KeyError, etree.XMLSyntaxError, OSError, ValueError):
        raise TemplateError("양식 파일을 읽을 수 없습니다.")
    return [(int(t.get("rowCnt") or 0), int(t.get("colCnt") or 0)) for t in dom.xpath("//hp:tbl", namespaces=NS)]
