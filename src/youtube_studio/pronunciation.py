"""Script-bound pronunciation suggestions and explicitly selected spoken spellings."""
import re
from .core import require

# Latin names and model numbers with an adjacent Latin token. Chinese names
# without machine-readable boundaries can be entered by the editor in the form.
TERM = re.compile(
    r"面朝北北|(?:小米|红米|苹果|华为|荣耀|一加|魅族)\s*[0-9]+(?:\s*[A-Za-z][A-Za-z0-9.-]*)*"
    r"|[0-9]+(?=\s*(?:系列|标准版|旗舰版|青春版|代手机))"
    r"|(?<![A-Za-z0-9])(?:[0-9]+(?:[.][0-9]+)?[ ]*[A-Za-z][A-Za-z0-9.-]*"
    r"|[A-Za-z][A-Za-z0-9.-]*)(?:[ ]+(?:[A-Za-z][A-Za-z0-9.-]*|[0-9]+))*"
)


def suggestions(paragraphs):
    rows = []
    for index, paragraph in enumerate(paragraphs, 1):
        for sentence in re.findall(r"[^。！？]+[。！？]?", paragraph):
            for term in dict.fromkeys(m.group().rstrip(".-") for m in TERM.finditer(sentence)):
                rows.append(dict(paragraph=index, display=term, context=sentence.strip(), spoken=""))
    return rows


def apply_readings(units, rows):
    require(isinstance(rows, (list, tuple)), "pronunciations 应为逐段读法列表")
    by_unit = {}
    for row in rows:
        require(isinstance(row, dict) and isinstance(row.get("spoken", ""), str), "读法条目应填写文字")
        spoken = row.get("spoken", "").strip()
        if not spoken:
            continue
        index, term = row["paragraph"], row["display"]
        require(type(index) is int and 1 <= index <= len(units) and isinstance(term, str) and term and term in units[index-1]["text"],
                "专名读法需要对应当前段落原文")
        mapping = by_unit.setdefault(index, {})
        require(mapping.get(term, spoken) == spoken, "同一段的同一专名有不同读法，请在素材包明确 spoken_text")
        mapping[term] = spoken
    for index, mapping in by_unit.items():
        unit = units[index-1]
        pattern = re.compile("|".join(
            (r"(?<![A-Za-z0-9])" if re.match(r"[A-Za-z0-9]", term) else "")
            + re.escape(term) + (r"(?![A-Za-z0-9])" if re.search(r"[A-Za-z0-9]$", term) else "")
            for term in sorted(mapping, key=len, reverse=True)))
        require({match.group() for match in pattern.finditer(unit["text"])} == set(mapping),
                "请核对完整型号边界和重叠的读法条目")
        spoken = pattern.sub(lambda m: mapping[m.group()], unit["text"])
        require(unit.get("spoken_text", spoken) == spoken or unit.get("spoken_text") == unit["text"],
                "专名表与素材包 spoken_text 不一致，请在源素材对齐两处")
        if spoken != unit.get("spoken_text", unit["text"]):
            require(not unit.get("audio") and not unit.get("words"), "读法已改，须更新素材包录音和时间戳")
        for term, reading in mapping.items():
            require(reading == term or reading not in pattern.sub("", unit["text"]),
                    "同段另有相同口语，请在专名表使用包含品牌或上下文的完整短语，以免误改字幕")
        unit["spoken_text"] = spoken
        display = unit.setdefault("display_terms", {})
        for term, reading in mapping.items():
            require(display.get(reading, term) == term, "一个口播读法映射到多个字幕写法")
            display[reading] = term


def admitted_readings(root, units):
    from .portable import narration
    from .script_review import admit, review_path
    from .core import read

    script = root / "admitted.md"
    admit(script)
    require(narration(script)[1] == [u["text"] for u in units], "已审稿与当前口播不符")
    apply_readings(units, read(review_path(script)).get("pronunciations", []))
