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
    leads = [{"paragraph":i,"text":p,"check":"核对人物、经历和价格出处。删去假设后重读结论，明确真实与示意的分界。"}
             for i,p in enumerate(paragraphs,1) if re.search("假如|假设|设想|举个例子|有个朋友|某家公司",p)]
    return {"status":"advisory", "verify_context":leads, "relisten":notes, "question_cuts":pauses,
            "instruction":"先让听众自己作答，再给结果。对照实录停顿、字幕和画面，问句不必一律加停顿。"}


DIMENSIONS = ("信息增量", "可信度", "继续观看", "作者辨识度")


def compare_reads(workflow, script, previous, response=None):
    """Only packet.json is for the reader. No filenames, source mapping or editor notes."""
    from secrets import choice
    from .core import digest, file_hash, read, require, write
    from .cut_review import locked
    from .portable import narration
    from .rsi_evidence import has_text
    from .rsi_workflow import load

    root, _, _ = load(workflow)
    def body(path):
        title, paragraphs = narration(path)
        return {"title":title, "body":"\n\n".join(paragraphs)}
    with locked(root):
        pair = [body(previous), body(script)]
        require(pair[0]["body"] != pair[1]["body"], "两稿正文相同")
        key = {"previous":file_hash(previous), "current":file_hash(script)}
        folder = root/"comparisons"/digest(key)
        seal, packet = folder/"binding.json", folder/"packet.json"
        if not seal.exists():
            require(not response, "先冻结两版，再收原始回答")
            label = choice(("A","B"))
            texts = dict(zip("AB", pair if label == "B" else reversed(pair)))
            form = {"pair":digest(texts), "reviewer":"", "kind":"", "independent":None,
                    "observations":{k:{"A":"","B":"","choice":""} for k in DIMENSIONS}}
            write(packet, {"scripts":texts, "template":form,
                           "prompt":"逐项写两篇的具体印象和原句或位置，选择 A、B、相当或无法判断。只看本包，独立填写。"})
            write(seal,{**key,"label":label,"packet":file_hash(packet)})
        binding = read(seal)
        raw = read(packet)
        require(binding["packet"] == file_hash(packet) and raw["scripts"][binding["label"]] == pair[1]
                and raw["scripts"]["B" if binding["label"]=="A" else "A"] == pair[0], "盲读材料已变化")
        if response:
            row = read(response)
            require(isinstance(row,dict) and row.get("pair")==digest(raw["scripts"]) and row.get("independent") is True
                    and has_text(row.get("reviewer")) and row.get("kind") in ("human","model_text"),
                    "需要同版独立读者的原始回答与身份类别")
            for k in DIMENSIONS:
                obs = row.get("observations",{}).get(k)
                require(isinstance(obs,dict) and all(has_text(obs.get(x)) for x in "AB") and
                        obs.get("choice") in ("A","B","相当","无法判断"), "两稿均需具体观察和选择："+k)
            target = folder/"answers"/(digest(row["reviewer"].strip())+".json")
            require(not target.exists(), "同一读者不能重复登记")
            write(target,row)
            binding.setdefault("answers",{})[target.name] = file_hash(target)
            write(seal,binding)
        write(root/"comparisons/current.json", {"id":folder.name, "seal":file_hash(seal)})
        return {"packet":str(packet),"responses":len(binding.get("answers",{})), "next":"独立读者只看 packet.json。原话单独保存，使用 --response 登记。"}


def comparison_report(root, script_hash=None):
    from .core import read, file_hash
    path = root/"comparisons/current.json"
    if not path.exists():
        return {"status":"unrecorded"}
    ptr = read(path)
    folder = path.parent/ptr["id"]
    seal = folder/"binding.json"
    if not seal.is_file() or file_hash(seal)!=ptr["seal"]:
        return {"status":"stale"}
    key = read(seal)
    if ((script_hash and key["current"]!=script_hash) or not (folder/"packet.json").is_file()
            or file_hash(folder/"packet.json")!=key["packet"]):
        return {"status":"stale"}
    results = []
    for name,sha in key.get("answers",{}).items():
        answer = folder/"answers"/name
        if not answer.is_file() or file_hash(answer)!=sha:
            return {"status":"stale"}
        row = read(answer)
        results.append({"kind":row["kind"],"original":str(answer),
                        "choices":{k:("新版" if c==key["label"] else "旧版" if c in ("A","B") else c)
                                   for k in DIMENSIONS for c in [row["observations"][k]["choice"]]}})
    return {"status":"observed" if results else "pending","script_sha256":key["current"],"results":results}
