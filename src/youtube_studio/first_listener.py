"""Offline edit leads. Never feed these hints to the independent first reader."""
import re

UNITS_PER_MINUTE = 250
UNIT = re.compile(r"[\u3400-\u9fff]|[A-Za-z]+|\d+(?:\.\d+)?")
CN = r"[零〇一二两三四五六七八九十百千万亿]"
NUMBER = re.compile(
    rf"\d+(?:\.\d+)?[%％]?|百分之{CN}+|(?:[一二两三四五六七八九][十百千万亿]|十(?!分)){CN}*(?:点{CN}+)?"
    rf"|(?:{CN}|半)(?=元|块|股|成|倍|仓|份|毛|年|个月|分钟|天|次|点{CN})"
)
SIGNALS = (
    (NUMBER, 2, "数字", "让观众先说清每个数是谁的、算哪段时间。报新数前让上一个结果落地。"),
    (re.compile("同比|环比|上季|去年|每股|一股|每次|每分钟|毛利|净利|本金|仓位|一共|总共|账户|剩下"), 3,
     "口径", "先弄清比较的是哪个对象、哪段时间和哪个基数。若从单价换到总额，补足数量。"),
    (re.compile("相比|分别|同时|另一|反而|但是|如果|假设|却|凭什么"), 2,
     "对照", "把两种选择放回同一件事，指出各自依据、代价和会改主意的条件。"),
    (re.compile("未披露|不能|不等于|还缺|尚未|无法|不代表|已经计入|算进"), 3,
     "边界", "把已知和猜测分开。哪条反例会让开场的选择改变？"),
    (re.compile("第一性原理|正期望|复利|仓位管理|价值投资|趋势交易|风险溢价|市场定价|估值|现金流|机会成本"), 2,
     "概念", "用一句话讲清因果，再回到当事人的动作。删掉术语后听众能复述理由吗？"),
    (re.compile("举个例子|再举|再看一个|换个例子|比方说|打个比方|比如"), 2,
     "换例", "新故事多证明了什么？若只换了名字，把判断放回原来的故事。"),
)
QUESTION = re.compile(r"[^。！？!?]*[？?]")


def ranked(paragraphs):
    """Rank the place where the listener has to connect claims, not only a single number."""
    rows, elapsed, previous = [], 0, set()
    for i, text in enumerate(paragraphs, 1):
        hits = [(min(3, len(rx.findall(text))) * weight, tag) for rx, weight, tag, _ in SIGNALS]
        tags = [tag for score, tag in hits if score]
        score = sum(n for n, _ in hits)
        if ("数字" in previous and "口径" in tags) or ("口径" in previous and "数字" in tags):
            score += 5
            tags.append("跨句换算")
        if QUESTION.search(text) and tags:
            score += 2
        rows.append(dict(paragraph=i, signals=tags, score=score, offset=elapsed))
        elapsed += len(UNIT.findall(text))
        previous = set(tags)
    return rows


def shortlist(paragraphs):
    rows = ranked(paragraphs)
    # Prioritise body problems, while retaining early and late alternatives for comparison.
    body = [r for r in rows[3:] if r["offset"] >= UNITS_PER_MINUTE and r["score"]]
    pool = body or [r for r in rows[3:] if r["score"]] or rows[3:] or rows[1:] or rows
    pivot = max(pool, key=lambda r: (r["score"], -abs(r["paragraph"] - len(rows)*.65)))
    picks = [pivot]
    for region in (rows[len(rows)*2//3:], rows[1:], rows[1:]):
        choices = [r for r in region if r["score"] and
                   all(abs(r["paragraph"]-p["paragraph"]) >= 3 for p in picks)]
        if choices:
            picks.append(max(choices, key=lambda r:r["score"]))
        if len(picks) == 3:
            break
    return [{"paragraph":r["paragraph"], "signals":r["signals"]} for r in picks]


def edit_notes(paragraphs):
    advice = {tag:hint for _, _, tag, hint in SIGNALS}
    notes = []
    for row in shortlist(paragraphs):
        i = row["paragraph"]
        tags = row["signals"]
        if not tags:
            continue
        focus = next(k for k in ("口径","换例","概念","边界","数字","对照") if k in tags)
        hint = advice[focus]
        if "跨句换算" in tags and re.search("本金|仓位|账户|剩下", "".join(paragraphs[max(0,i-2):i])):
            hint = "这笔钱到底少了多少？保留上一轮剩下的钱，让听众看到它怎样成为下一轮的本金。"
        notes.append({**row, "quote":paragraphs[i-1], "inspect":hint})
    pauses = []
    for i, text in enumerate(paragraphs, 1):
        for question in QUESTION.finditer(text):
            rest = text[question.end():].lstrip('”’」』" 　')
            if i == len(paragraphs) and not rest:
                continue
            pauses.append({"paragraph":i, "question":question.group().strip(),
                           "next":(rest or paragraphs[i])[:32],
                           "scope":"within" if rest else "between"})
    return {"status":"advisory", "relisten":notes, "question_cuts":pauses,
            "instruction":"先让听众自己作答，再给结果。对照实录停顿、字幕和画面，问句不必一律加停顿。"}
