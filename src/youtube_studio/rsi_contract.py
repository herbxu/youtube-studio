"""Versioned acceptance criteria; no media production or service calls."""
from copy import deepcopy


def metric(key, title, op, target, unit, method, scope=None):
    return dict(id=key, title=title, op=op, target=target, unit=unit,
                method=method, scope=scope)


def stage(key, title, dependencies, artifacts, repair, metrics):
    return dict(id=key, title=title, dependencies=dependencies, artifacts=artifacts,
                repair=repair, metrics=metrics)


def all_items(key, title, method, scope=None):
    return metric(key, title, "ratio_min", 1, "覆盖率", method, scope)


def zero(key, title, method, scope=None):
    return metric(key, title, "eq", 0, "处", method, scope)


# Fingerprint of the complete contract embedded in existing v1 plans.
V1_DIGEST = "2ace1800a5c2afda01503930f9ffd0a73082fff43fef69aaefa24ee035c29b70"
V2_DIGEST = "b63047189c99de3ef8314aac40039127241b4115738b0b47aade4b10cd548bcc"
VERSION = "rsi-acceptance/3"
QUESTIONS = ("当时要作哪笔选择", "哪条证据最关键", "什么结果会让作者改口")
PREVIEW_CHECKS = ("前30秒复述问题及继续听的理由", "关屏复述最难比较", "静音辨认同一比较的对象与变化")


STAGES = [
    stage("brief", "定题与完成目标", [], ["brief"], "本期目标与意见清单", [
        metric("question", "核心投资问题", "eq", 1, "个", "引用唯一主问题，说明观众要做的选择"),
        metric("alignment", "题目、开场、结尾一致", "eq", 3, "项/3项", "逐项写对应表达"),
        metric("expected", "三问的本期预期答案", "eq", 3, "问/3问", "定题表 responses 逐题写预期答案"),
        all_items("feedback", "作者意见映射", "逐条意见对应指标及复验方法", "feedback"),
    ]),
    stage("research", "研究与事实", ["brief"], ["sources"], "披露原件、算式与研究记录", [
        all_items("claims", "关键事实有可追查原件", "列全部关键主张、原件页码、公开日期及适用边界"),
        all_items("numbers", "数字口径完整", "对象、期间、单位、来源、披露/算例/推导逐项核对", "numbers"),
        zero("calculation", "复算错误", "按展示精度逐式复算", "numbers"),
        zero("future", "历史决定使用事后信息", "对照决策日及信息可得日"),
        zero("experience", "虚构作者经历", "原笔记对照；研究过不等于持有过"),
    ]),
    stage("structure", "结构与篇幅", ["research"], ["script", "outline"], "脚本结构与章节时长", [
        metric("opening", "投资选择出现时间", "max", 30, "秒", "配音前按实测语速估时，配音后用实际音轨复核"),
        metric("definition", "定义讲清时间", "max", 60, "秒", "从片头计时；日常话定义及边界", "concept"),
        metric("confusion", "易混情形", "min", 1, "个", "解释为何看似相同却不属于本概念", "concept"),
        metric("method_share", "定义和方法占纯口播篇幅", "ratio_min", .70, "比例", "按有唯一主用途的段落计口播单位，分母为全部口播", "concept"),
        metric("company_share", "最大单一公司案例篇幅", "ratio_max", .20, "比例", "逐家公司统计，取最高值；谷歌仅作为检验方法的例子", "concept"),
        metric("estimated_duration", "整片预计时长", "range", [570, 630], "秒", "已选音色实测语速、逐章贡献、正常停顿及片头片尾"),
    ]),
    stage("script", "脚本实质审稿", ["structure"], ["script", "script_review"], "对应原句、论据及反解释", [
        metric("decision", "标题承诺与证据收敛", "eq", 1, "项", "读取本轮审稿表的decision，核对主张、证据边界、反解释与结尾改变"),
        metric("trials", "批量制作前代表片段验证", "eq", 3, "项", "读取opening、comparison、voice的实际观察；绑定当前脚本、媒体、声音配置及风格规格"),
        metric("six_checks", "六项审稿", "eq", 6, "项/6项", "投资选择、证据、反解释、当时可知、删除测试、下一步；各引原句和依据"),
        all_items("evidence", "主张旁有事实或明确推导", "每个关键主张逐条对应原件或算式"),
        metric("alternative", "最强反解释", "min", 1, "个", "说明何种证据会推翻本期判断"),
        all_items("methods", "规避步骤可执行", "每步包括查什么、什么信号、怎样改变决定"),
        all_items("deletion", "正文删除测试覆盖", "每段写独有证据或影响的选择"),
        zero("redundancy", "无独有贡献的重复段落", "回答相同问题的例子只留一个"),
        metric("next", "下一步材料、指标、改口条件", "eq", 3, "项/3项", "结尾分别列明三项"),
        all_items("trade", "原笔记实际改变检查步骤", "原话、当时困惑、本期拟议表达分列，不能只挂名引用", "trade"),
    ]),
    stage("voice", "配音与接缝", ["script"], ["voice", "voice_receipts"], "对应阿里云录音、表达指令及接缝", [
        all_items("aliyun", "选定阿里云音色及请求覆盖", "片头正文片尾均核验请求、音色、表达指令及音频哈希"),
        all_items("pronunciation", "关键数字专名和频道名听审", "包括两处频道名完整句，原声校音并等响度比较"),
        all_items("joins", "接缝实际听审", "带相邻正文连听开头、片尾及每次拼接"),
        zero("errors", "错漏、重字、吞字、爆音及声线突变", "逐句听审，分项登记时间"),
        metric("opening", "实际投资问题落点", "max", 30, "秒", "实际口播起止；不能沿用估时"),
    ]),
    stage("storyboard", "分镜解释任务", ["script"], ["storyboard"], "镜头目的与口播映射", [
        all_items("purpose", "逐镜对象、变化及证据用途", "遮住画面说明少看懂什么，镜头ID完整"),
        all_items("evidence", "关键证据和变化可见", "关键论据逐一对应可辨认的视觉对象"),
        zero("irrelevant", "无解释贡献镜头", "删除通用配图及重复图解"),
    ]),
    stage("assets", "素材与来源", ["storyboard"], ["asset_manifest"], "素材原件与使用记录", [
        all_items("provenance", "来源、使用依据和目的", "逐文件记录来源、使用依据、用途及哈希"),
        zero("wrong", "对象时期错误、占位及无关素材", "对照披露原件和当前口播"),
    ]),
    stage("layout", "桌面布局与动作", ["voice", "assets"], ["composition", "cover", "frames", "opening_preview", "comparison_preview"], "布局、镜头编排及字幕安全区", [
        metric("rough_cut", "两段连续粗剪实审", "eq", 3, "项/3项", "在 responses 记秒点、实际回答和是否看懂"),
        all_items("desktop", "两档桌面逐镜检查", "1280×720与1920×1080，各含封面、片头、正文、片尾；分母为镜头数×2加独立封面两档"),
        metric("cover_title", "独立封面短标题行数", "eq", 1, "行", "完整术语优先单行；长标题在定题时明确适用范围", "short_title"),
        metric("opening_title", "片头短标题行数", "eq", 1, "行", "从成片取帧检查，不能只看独立封面", "short_title"),
        zero("defects", "遮挡、越界、无关标签及残留文字", "逐镜分别计数，再相加"),
        zero("motion_errors", "动作方向、比较条件或结果错误", "动作前中后取帧，加连续静音观看"),
        metric("margin", "必要信息最小安全边距", "min", 64, "1080p像素", "全出场区间取最小值，非装饰背景"),
        metric("body", "正文和比较文字最小字号", "min", 36, "1080p像素", "必要可读信息逐项测量"),
        metric("subtitle_min", "字幕最小字号", "min", 48, "1080p像素", "所有字幕样式取最小值"),
        metric("subtitle_max", "字幕最大字号", "max", 64, "1080p像素", "所有字幕样式取最大值"),
        metric("source_size", "必读出处最小字号", "min", 24, "1080p像素", "仅判断所需的来源信息"),
        metric("groups", "同屏独立信息组峰值", "max", 3, "组", "不含字幕和导航；按实际画面计数"),
        metric("hold", "证据停稳时间充足率", "min", 1, "倍", "每镜实际停稳秒数/max(2,必读字符数/6)，取最小比值"),
    ]),
    stage("mix", "配乐与混音", ["voice", "assets"], ["mix", "audio_report"], "旁白、器乐分轨与最终混音", [
        all_items("instrumental", "有来源的器乐", "逐曲查来源与实际使用音轨"),
        metric("voice_margin", "章及报数窗口人声领先", "min", 6, "dB", "实际解码分轨，每章及报数窗取最小值"),
        metric("loudness", "整片综合响度", "range", [-20, -16], "LUFS", "解码实际混音测量"),
        metric("peak", "真峰值", "max", -.5, "dBTP", "测量实际混音的真峰"),
        zero("defects", "意外断音、杂音及片尾硬切", "全片听审并对照分轨，核对报数与淡出"),
        metric("music_intent", "提问、比较、结论的配乐处理", "eq", 3, "项/3项", "记实际乐句与听感；报数和告别留空间"),
    ]),
    stage("captions", "字幕与章节", ["layout", "mix"], ["captions", "chapter_map", "timing_report"], "源字幕、实测起音、导航及简介", [
        all_items("semantic", "字幕逐条语义匹配", "画内字幕和SRT都核对原声及数字原义"),
        zero("errors", "数字单位否定词错误或重叠", "逐条比较而非只比同源文本"),
        metric("start", "起音偏差≤0.20秒比例", "ratio_min", .95, "比例", "每条取画内首帧与SRT相对真实起音的较大偏差"),
        metric("critical", "关键报数最大起音偏差", "max", .30, "秒", "全部关键报数逐项取最大绝对偏差", "numbers"),
        metric("chapter", "实际切章最大偏差", "max", .20, "秒", "实片切换相对实际口播章起点", "chapters"),
        all_items("description", "简介章节时间一致", "同源实际章时点向下取整到秒", "chapters"),
    ]),
    stage("export", "导出技术检查", ["captions"], ["movie", "export_report"], "时间线、音轨或编码参数", [
        metric("duration", "实际整片时长", "range", [570, 630], "秒", "ffprobe实测，不靠静音和重复画面凑长"),
        metric("width", "横屏宽度", "eq", 1920, "像素", "检查最终编码视频流"),
        metric("height", "横屏高度", "eq", 1080, "像素", "检查最终编码视频流"),
        metric("av_sync", "音画最大时差", "max", .15, "秒", "流时长与实际同步点取最大偏差"),
        zero("decode", "全片解码错误", "完整解码实际MP4"),
        zero("black", "意外黑场≥0.3秒", "检测后逐段核对意图，保存排除依据"),
    ]),
    stage("review", "正常速度全片终审", ["export"], ["movie", "cover", "review_log", "package"], "问题源文件及所有连带产物", [
        all_items("viewing", "正常速度有声观看覆盖", "记录实际连续区间、速度1、声音开启与观察，合并去重算覆盖秒数"),
        all_items("shots", "全镜头复查覆盖", "逐镜核对静态布局及连续动作"),
        metric("recall", "合稿复述", "eq", 3, "问/3问", "记录观众问题、关键证据、改口条件的实际回答"),
        all_items("retests", "历史问题及同类问题复验", "按问题ID追踪本版原处、同类镜头和声画字幕连带范围", "repairs"),
        zero("open", "未解决问题与待验", "逐项清点，未知不能填零"),
        metric("metadata", "封面标题简介正文一致", "eq", 4, "项/4项", "检查四者承诺、事实及指向是否一致"),
        metric("files", "上传包文件数", "eq", 6, "件", "文件名必须为频道六件套，附完整哈希清单"),
    ]),
    stage("delivery", "本地交付及备份", ["review"], ["delivery_receipt"], "交付副本与独立备份", [
        metric("hashes", "两处六件套匹配审阅版本", "eq", 6, "件/6件", "使用deliver回执，逐件核对两个目录和已审候选"),
        zero("extra", "额外交付文件", "只保留规定六文件"),
        metric("date", "备份日期与实际操作日一致", "eq", 1, "项", "读取回执，不使用选题日期"),
    ]),
    stage("learning", "问题归因与规则复盘", ["delivery"], ["retrospective"], "问题台账、候选规则及统计口径", [
        all_items("findings", "问题归因与复验记录完整", "每个问题有版本、秒点/段落、原因、源文件、标准、修复与复验", "repairs"),
        metric("report", "本期效率记录", "eq", 1, "份", "首轮通过率、终审新问题、每问题返工轮数、付费请求；未知标未测"),
        zero("duplicates", "可复用结果的重复计费", "按相同请求指纹、实际不同服务请求号统计"),
        zero("unproven_rules", "未经三例验证即推广的规则", "旧失败、新通过、独立选题通过，且共用同一检查方法"),
    ]),
]

SCOPES = {
    "concept": "本期为概念或方法类选题", "trade": "使用trade作者笔记",
    "feedback": "存在作者意见", "numbers": "存在关键数字",
    "chapters": "多章节", "short_title": "短片名/完整术语适用单行",
}
AUTO_SCOPES = {"repairs": "按历史失败与问题自动启用，不能手工关闭"}
GATES = {"voice": "script", "release": "review", "delivery": "delivery", "closed": "learning"}


def contract():
    return {"version": VERSION, "stages": deepcopy(STAGES), "scopes": dict(SCOPES), "automatic_scopes": dict(AUTO_SCOPES)}

# New productions keep measurable constraints separate from editorial heuristics.
DIRECTED = "directed/2"
LEGACY_CREATIVE = "ai-review/4"
CREATIVE_VERSION = "ai-review/5"


def previous_contract():
    result = contract()
    result["version"] = LEGACY_CREATIVE
    advice = {"structure": {"opening", "definition", "method_share", "company_share", "estimated_duration"},
              "voice": {"opening"}, "layout": {"groups", "hold"}, "export": {"duration"}}
    for section in result["stages"]:
        key = section["id"]
        section["guidance"] = [m for m in section["metrics"] if m["id"] in advice.get(key, ())]
        section["metrics"] = [m for m in section["metrics"] if m not in section["guidance"]]
        if key == "structure":
            section["metrics"].append(all_items("progression", "各段如何改变判断", "沿原稿和提纲复述每次认识变化，检查结尾是否回应最初的选择"))
        if key == "script":
            section["metrics"].append(metric("assembly", "全片粗剪复看", "eq", 1, "项",
                "绑定当前声画编排和粗剪，保留逐段观察及整体取舍"))
        if key == "layout":
            section["artifacts"] = ["composition", "cover", "frames"]
            section["metrics"] = [m for m in section["metrics"] if m["id"] != "rough_cut"]
    return result


APPROACHES = {
    "公司研究": ("哪门生意发生了什么变化", "什么证据最能说明变化", "还有哪笔账算不清"),
    "商业调查": ("最初的疑点是什么", "哪份材料改变了理解", "还有什么解释说得通"),
    "历史复盘": ("当时知道什么", "后来什么结果最关键", "重看原判断会保留或改掉什么"),
    "原理解释": ("这个道理解释了什么现象", "哪个真实细节让你理解了它", "它在什么情况下不适用"),
    "投资思考": ("作者为什么困惑", "哪件事实影响了看法", "作者现在能判断到哪一步"),
}


def questions_for(plan):
    if plan["contract"]["version"] == CREATIVE_VERSION:
        return APPROACHES[plan["approach"]]
    return QUESTIONS


def production_contract():
    result = previous_contract()
    result["version"] = CREATIVE_VERSION
    labels = {
        "question": ("真实问题", "从一件可追查的事提出一个问题，允许暂时无解"),
        "alignment": ("承诺一致", "标题、开头和结尾是否在回答同一件事"),
        "expected": ("本期复述目标", "根据选题逐项记录允许的答案范围，包括未知"),
        "progression": ("段落推进", "每次材料怎样加深问题、改变或限制判断"),
        "evidence": ("关键主张有依据", "沿引用回查原件，去掉假设后重读论证"),
        "six_checks": ("六项实质审稿", "信息增量、研究深度、独立判断、去假设、真实性、观看价值"),
        "recall": ("本期自由复述", "逐题留原话，由审阅人对照定题范围判读"),
    }
    for stage in result["stages"]:
        keep = []
        for item in stage["metrics"]:
            key = item["id"]
            if key in ("methods", "next", "confusion", "trade"):
                continue
            if key in labels:
                item["title"], item["method"] = labels[key]
            keep.append(item)
        stage["metrics"] = keep
        if stage["id"] == "structure":
            stage["guidance"] = [m for m in stage["guidance"] if m["id"] == "estimated_duration"]
    return result
