#!/usr/bin/env python3
"""Single entrypoint for opinion video production."""
import argparse
import json
import sys
import subprocess
import os
from pathlib import Path

from .storage import runtime
from .core import StudioError, read, write, validate_script, file_hash
from .pipeline import Pipeline, REPO, STAGES, doctor, input_signature
from .editorial import review_script

AI_REVIEW_ACTIONS = {
    "init": "rsi-init", "check": "rsi-check", "record": "rsi-record",
    "drive": "rsi-drive", "learn": "rsi-rule", "progress": "rsi-progress",
    "benchmark": "rsi-benchmark", "metrics": "rsi-metrics",
    "repair": "rsi-auto", "cycle": "rsi",
    "trial-voice": "trial-voice", "excerpts": "prepare-excerpts", "trials": "prepare-trials",
    "scout": "scout", "resolve-screen":"resolve-screen", "screen": "screen", "screen-rough": "screen-rough",
    "audition": "audition", "compare-reads": "compare-reads", "first-read": "first-read", "rough-view": "rough-view", "assembly": "assembly", "first-view": "observe-cut", "publication": "record-publication",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    public_commands = ["ai-review","visual-check","bundle-check","cut-status","rough-check","produce","register-cut","deliver","export-upload","check-workspace","init","doctor","validate","review","quality","run","resume","status","preview","sample"]
    parser.add_argument("command", choices=public_commands + list(AI_REVIEW_ACTIONS.values()),
                        metavar="{" + ",".join(public_commands) + "}")
    from .rsi_contract import APPROACHES
    parser.add_argument("--response", type=Path, help="两稿盲读原始回答")
    parser.add_argument("--approach", choices=APPROACHES, default="投资思考")
    parser.add_argument("--action", choices=AI_REVIEW_ACTIONS, help="ai-review 内部动作，默认 check；drive 需提供检查程序，repair 需源参数绑定，不自动生成模型观察")
    parser.add_argument("--captions", type=Path, help="visual-check：同版SRT；--assets为实帧检查契约")
    parser.add_argument("--workflow", type=Path, help="AI 审片记录目录；新制作在配音及交付时绑定")
    parser.add_argument("--gate", choices=["voice", "release", "delivery", "closed"], default="release", help="整体验收检查到哪个闸门")
    parser.add_argument("--cloud",choices=["aliyun"],help="授权将当前带声整片代理和片段提交给阿里云百炼")
    parser.add_argument("--max-requests",type=int,help="本次额外付费请求数上限，云端审片必填")
    parser.add_argument("--retry-request",help="核账后仅重发一个已知请求指纹")
    parser.add_argument("--check-with", type=Path, help="AI 审片阶段检查程序，接收请求路径并输出当前观察表")
    parser.add_argument("--max-rounds", type=int, default=20, help="本次自主循环的检查轮次预算；用尽不代表通过")
    parser.add_argument("--episode", type=Path)
    parser.add_argument("--title", default="新一期观点视频")
    parser.add_argument("--mode", choices=["preview","final"], default="final")
    parser.add_argument("--through", choices=STAGES, default="verify")
    parser.add_argument('--shot', help='sample：只预览指定镜头及前后0.6秒')
    parser.add_argument('--start',type=float,help='sample：全片起始秒数')
    parser.add_argument('--end',type=float,help='sample：全片结束秒数')
    parser.add_argument('--port',type=int,default=3017,help='浏览器预览服务端口')
    parser.add_argument('--stop',action='store_true',help='停止本剧集的浏览器预览服务')
    parser.add_argument("--retry-uncertain", action="store_true", help="确认外部服务记录后，重试上次结果不确定的请求（可能重复计费）")
    parser.add_argument("--destination", type=Path, help="export-upload 新建备份目录，bundle-check 核对指定的同一期备份目录")
    parser.add_argument("--script", type=Path, help="Markdown 口播脚本")
    parser.add_argument("--assets", type=Path, help="可选的私有制作素材目录")
    parser.add_argument("--source", type=Path, help="record 可指向单份记录或本期 forms 目录，export-upload 指向上传成品根目录")
    parser.add_argument("--goal", action="append", help="本期可复验的质量目标，可重复指定")
    parser.add_argument("--script-review", type=Path, help="逐条引用口播的审稿记录，默认与脚本同名的 .review.json")
    parser.add_argument("--blind", action="store_true", help="review --script 只输出标题和口播正文，供独立首读")
    parser.add_argument("--init-review", action="store_true", help="为当前脚本生成待填写审稿表")
    parser.add_argument("--av-manifest", type=Path, help="实测章节、导航参考图和音频分轨清单")
    parser.add_argument("--repair-with", type=Path, help="本期修复程序，接收本轮带时间点的问题记录")
    parser.add_argument("--technical-preview", action="store_true", help="仅用预录音、既有时间戳生成离线技术候选")
    parser.add_argument("--build-with", type=Path, help="脚本通过后首次制作候选的本地程序")
    parser.add_argument("--backup-root", type=Path, help="验收通过后的独立备份根目录")
    args = parser.parse_args()
    if args.blind and (args.command != "review" or not args.script or args.init_review or args.script_review):
        parser.error("--blind 只能与 review --script 单独使用")
    if args.command == "ai-review":
        args.action = args.action or "check"
        public_command = f"ai-review --action {args.action}"
        args.command = AI_REVIEW_ACTIONS[args.action]
    else:
        if args.action is not None:
            parser.error("--action 仅用于 ai-review")
        public_command = args.command
    if args.command in ("compare-reads", "first-read", "rough-view", "resolve-screen", "scout", "screen", "screen-rough", "audition", "assembly", "trial-voice", "prepare-excerpts", "prepare-trials", "observe-cut", "record-publication"):
        if not args.workflow:
            parser.error("需要 --workflow 指向本期工作流")
        try:
            if args.command == "compare-reads":
                from .first_listener import compare_reads
                if not args.script or not args.source:
                    parser.error("compare-reads 需要 --source 旧稿和 --script 当前稿")
                result = compare_reads(args.workflow, args.script, args.source, args.response)
            elif args.command in ("first-read", "rough-view"):
                from .assembly import first_impression
                result = first_impression(args.workflow, args.script, args.source, rough=args.command=="rough-view")
            elif args.command=="resolve-screen":
                from .audience import linked
                from .rsi_workflow import load
                from .screening import resolve
                folder = linked(load(args.workflow)[0])
                if not folder:
                    raise StudioError("没有已登记的当前正片")
                result = resolve(folder)
            elif args.command in ("screen","screen-rough"):
                from .screening import screen
                result = screen(args.workflow,rough=args.command=="screen-rough",
                                cloud=args.cloud,limit=args.max_requests,retry=args.retry_request)
            elif args.command=="scout":
                from .casting import scout
                from .rsi_workflow import load
                from .script_review import review_path
                if not args.script or not args.assets:
                    parser.error("scout 需要 --script 和 --assets")
                result = scout(load(args.workflow)[0],args.assets.resolve(),args.script_review or review_path(args.script))
            elif args.command == "audition":
                from .speech_session import audition, blind_mix
                result = audition(args.workflow, args.source) if args.source else blind_mix(args.workflow)
            elif args.command in ("assembly", "trial-voice", "prepare-excerpts", "prepare-trials"):
                from .directing import excerpts, pilot
                from .script_review import review_path
                if not args.script:
                    parser.error("需要当前 --script")
                report = args.script_review or review_path(args.script)
                if args.command == "assembly":
                    from .assembly import assemble
                    if not args.assets:
                        parser.error("全片粗剪需要 --assets 指向本期私有素材目录")
                    result = assemble(args.workflow, args.script.resolve(), report.resolve(), args.assets.resolve())
                elif args.command == "trial-voice":
                    from .speech_session import selected_voice
                    result = selected_voice(args.script, report, args.workflow, args.assets)
                elif args.command == "prepare-excerpts":
                    result = excerpts(args.script, report, args.workflow)
                elif args.source:
                    result = pilot(args.script, report, args.source, args.workflow)
                else:
                    parser.error("--source 指向 excerpts 输出目录")
            else:
                from .audience import linked, first_view, publication
                from .rsi_workflow import load
                folder = linked(load(args.workflow)[0])
                if not folder or not args.source:
                    raise StudioError("需要当前候选和 --source 观察或回执文件")
                handler = first_view if args.command == "observe-cut" else publication
                result = handler(folder, args.source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        except (StudioError, OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
            print(json.dumps({"status":"error", "command":public_command, "error":str(exc)}, ensure_ascii=False))
            return 2
    if args.command in ("rsi-auto", "visual-check", "bundle-check"):
        try:
            if not args.source:
                raise StudioError("需要 --source 指向契约、正片或六件套目录")
            if args.command == "bundle-check":
                from .bundle_check import compare_package
                result = compare_package(args.source, args.workflow, args.destination, args.script)
            elif args.command == "visual-check":
                from .visual_audit import inspect
                if not args.assets or not args.destination:
                    raise StudioError("visual-check 需要 --assets 检查契约、--destination 截图目录")
                result = inspect(args.source, args.captions, read(args.assets), args.destination)
            else:
                from .autofix import loop
                if not args.destination:
                    raise StudioError("AI 审片自动修复需要 --destination 私有循环目录")
                result = loop(args.source, args.destination, args.max_rounds)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] == "passed" else 3
        except (StudioError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            print(json.dumps({"status": "error", "command": public_command, "error": str(exc)}, ensure_ascii=False))
            return 2
    if args.command in ("rough-check", "cut-status"):
        try:
            if args.command == "cut-status":
                from .cut_review import cut_status
                if not args.destination:
                    parser.error("cut-status 需要 --destination 指向同一期交付目录")
                result = cut_status(args.destination)
            else:
                from .rough_cut import report
                if not args.source:
                    parser.error("rough-check 需要 --source 指向 rough-cut-plan.json")
                result = report(args.source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        except (StudioError, OSError, TypeError, ValueError, KeyError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command in ("rsi-init", "rsi-check", "rsi-record", "rsi-drive", "rsi-rule", "rsi-progress"):
        from .rsi_workflow import initialize, assess, record, rule_check, metrics, drive
        if not args.workflow:
            parser.error("需要 --workflow 指向独立验收目录")
        if args.command in ("rsi-record", "rsi-rule") and not args.source:
            parser.error("需要 --source 指向阶段观察表或规则三例清单")
        try:
            if args.command == "rsi-init":
                result = initialize(args.workflow, args.title, production=True, approach=args.approach)
            elif args.command == "rsi-check":
                from .rsi_contract import GATES
                result = assess(args.workflow, args.gate, through=GATES[args.gate])
            elif args.command == "rsi-record":
                if args.source.is_dir():
                    from .rsi_workflow import record_ready
                    result = record_ready(args.workflow, args.source, args.gate)
                else:
                    result = record(args.workflow, args.source)
            elif args.command == "rsi-rule":
                result = rule_check(args.workflow, args.source)
            elif args.command == "rsi-drive":
                result = drive(args.workflow, args.check_with, args.repair_with, args.gate, args.max_rounds)
            else:
                result = metrics(args.workflow)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 3 if result.get("status") in ("needs_work", "candidate") else 0
        except (StudioError, OSError, ValueError, KeyError) as exc:
            print(json.dumps({"status":"error", "command":public_command, "error":str(exc)}, ensure_ascii=False))
            return 2
    if args.command in ("rsi-benchmark","rsi-metrics"):
        from .rsi_metrics import benchmark,summarize
        if not args.source:
            parser.error("需要 --source 指向三例清单、审阅根目录或 cuts 目录")
        try:
            src=args.source.expanduser().resolve()
            result=(benchmark(src) if args.command=="rsi-benchmark" else
                    summarize([src] if (src/"current.json").exists() else sorted(p.parent for p in src.glob("*/current.json"))))
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 3 if any(r["status"]!="validated" for r in result.get("rules",{}).values()) else 0
        except (StudioError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            print(str(exc),file=sys.stderr)
            return 2
    if args.command == "rsi":
        from .rsi import cycle
        if not all([args.script, args.source, args.destination, args.av_manifest]):
            parser.error("AI 审片成片循环需要 --script、--source、--destination 和 --av-manifest")
        try:
            result = cycle(args.script, args.script_review, args.source, args.destination, args.av_manifest, args.repair_with, args.goal, args.build_with, args.backup_root, args.workflow)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result["status"] == "delivered" else 3
        except (StudioError, ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
            print(json.dumps({"status":"error", "command":public_command, "error":str(exc)}, ensure_ascii=False))
            return 2
    if args.command == "review" and args.script:
        if args.episode:
            parser.error("review 请选择 --script 或 --episode 其中一种输入")
        from .portable import review_markdown
        try:
            script = args.script.expanduser()
            if args.blind:
                from .portable import narration
                title, paragraphs = narration(script)
                print(json.dumps({"title":title, "body":"\n\n".join(paragraphs)}, ensure_ascii=False))
                return 0
            if args.init_review:
                from .portable import narration
                from .script_review import template, review_path
                report = args.script_review or review_path(script)
                with report.open("x", encoding="utf-8") as out:
                    json.dump(template(script, narration(script)[1]), out, ensure_ascii=False, indent=2)
            result = review_markdown(script, args.script_review)
        except (StudioError, OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if args.init_review or result["editorial"]["status"] == "passed" else 3
    if args.command in {"register-cut", "deliver"}:
        from .cut_review import deliver, register_cut
        if not args.source or (args.command == "register-cut" and not args.destination):
            parser.error("register-cut 需要 --source 和 --destination；deliver 需要 --source 审阅轮次")
        if args.command == "deliver" and args.destination:
            parser.error("deliver 使用登记候选时的目标目录")
        try:
            result = (deliver(args.source,args.backup_root) if args.command == "deliver"
                      else register_cut(args.source, args.destination, args.goal, args.script, args.script_review, args.av_manifest, args.workflow))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 3 if args.command == "deliver" and result["status"] != "delivered" else 0
        except (StudioError, OSError, ValueError, KeyError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
    if args.command == "produce":
        if not args.script or not args.destination:
            parser.error("produce 需要 --script 和 --destination")
        from .local_env import load_local_env
        from .portable import produce
        load_local_env()
        try:
            result = produce(args.script, args.assets, args.destination, args.goal, args.script_review, args.av_manifest, args.technical_preview, args.workflow)
        except (StudioError, OSError, ValueError, KeyError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "export-upload":
        if not args.destination:
            parser.error("export-upload 需要 --destination")
        from .upload_backup import export_backup
        try:
            result = export_backup(args.destination, args.episode, args.source)
        except (StudioError, OSError, ValueError, KeyError) as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    from .local_env import load_local_env
    load_local_env()
    if args.command == 'check-workspace':
        from .handoff import workspace
        try: result=workspace(args.episode)
        except (StudioError,ValueError,OSError,KeyError) as exc: result={'ok':False,'error':str(exc)}
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0 if result['ok'] else 2
    if not args.episode:parser.error('--episode is required')
    root = args.episode.resolve()
    try:
        if args.stop and args.command!='preview': raise StudioError('--stop只用于preview')
        if args.shot or args.start is not None or args.end is not None:
            if args.command != 'sample': raise StudioError('局部范围参数只用于sample')
            if args.shot and (args.start is not None or args.end is not None): raise StudioError('--shot与时间范围不能同时使用')
            if (args.start is None) != (args.end is None): raise StudioError('--start与--end需要成对提供')
        if args.command == "init":
            if root.exists() and (not root.is_dir() or any((root/name).exists() for name in ("config.json", "brief.json", "script.json", "production"))):
                raise StudioError(f"已存在，未覆盖：{root}")
            root.mkdir(parents=True, exist_ok=True)
            from .local_env import default_config
            write(root/"config.json", default_config(REPO))
            write(root/"brief.json",{"title":args.title,"thesis":"","audience":"普通投资者","sources":[],"constraints":[]})
            result = {"episode":str(root),"next":"填写 brief.json 并用 youtube-write 生成 script.json；配置 providers 后运行 doctor"}
        elif not (root / "config.json").is_file():
            raise StudioError("剧集根目录没有 config.json；新剧集先运行 init，旧 production 工程需迁移")
        elif args.command == "doctor":
            result = doctor(root,args.through,args.mode)
            print(json.dumps(result,ensure_ascii=False,indent=2))
            return 0 if result["ok"] else 2
        elif args.command == "validate":
            doc = validate_script(read(root/"script.json"))
            result = {"ok":True,"units":len(doc["units"])}
        elif args.command == "review":
            result = review_script(validate_script(read(root/"script.json")))
        elif args.command == "quality":
            from .planning import quality_report
            doc = validate_script(read(root/"script.json"))
            qa_path = (root/"deliverables" if args.mode == "final" else runtime(root)/"build/preview")/"qa.json"
            qa = read(qa_path) if qa_path.exists() else None
            if qa:
                movie = qa_path.parent / ("output.mp4" if args.mode=="final" else "preview.mp4")
                if (not movie.is_file() or qa.get("input_signature") != input_signature(root)
                        or file_hash(movie) != qa.get("movie_sha256")):
                    qa = None
            timeline = read(runtime(root)/"build/timeline.json") if (runtime(root)/"build/timeline.json").exists() else None
            result = quality_report(root,doc,timeline,qa,args.mode)
        elif args.command == "status":
            result = read(runtime(root)/"state.json") if (runtime(root)/"state.json").exists() else {"status":"not_started"}
            if result.get("input_signature") and result["input_signature"] != input_signature(root):
                result = {**result,"status":"stale","previous_status":result["status"],"note":"输入或运行代码已变化，旧成片不是当前版本"}
            release_path = root/'deliverables/release.json'
            if release_path.is_file():
                from .handoff import asset_status
                record = read(release_path)
                result['archived_delivery'] = {
                    'record_type': record['record_type'],
                    'video_status': asset_status(release_path.parent, 'output.mp4', record['video']['sha256']),
                    'review': record.get('review'),
                }
        elif args.command == 'preview':
            from .pipeline import browser_for, hf
            if args.stop:
                return subprocess.call([str(REPO/'node_modules/.bin/hyperframes'),'preview',str(runtime(root)/'build/composition'),'--stop'])
            pipeline = Pipeline(root,args.mode,args.retry_uncertain,workflow=args.workflow)
            pipeline.execute('compose')
            browser = browser_for(pipeline.config)
            check = hf(['check','--json'],pipeline.project,browser=browser)
            payload,_ = json.JSONDecoder().raw_decode(check[check.index('{'):])
            if payload.get('ok') is not True: raise StudioError('浏览器预览检查未通过')
            if not 1024 <= args.port <= 65535: raise StudioError('端口须为1024–65535')
            env = dict(os.environ,HYPERFRAMES_BROWSER_PATH=browser)
            command = [str(REPO/'node_modules/.bin/hyperframes'),'preview',str(pipeline.project)]
            code = subprocess.call([*command,'--port',str(args.port),'--background','--no-open'],cwd=pipeline.project,env=env)
            if code: return code
            status = subprocess.check_output([*command,'--status','--json'],cwd=pipeline.project,env=env,text=True)
            result = json.loads(status)['result']
            if not result.get('ready'): raise StudioError('预览服务未就绪')
        elif args.command == 'sample':
            selection = (args.start,args.end) if args.start is not None else None
            result = Pipeline(root,'preview',args.retry_uncertain,selection,args.shot,workflow=args.workflow).execute('verify')
        else:
            result = Pipeline(root,args.mode,args.retry_uncertain,workflow=args.workflow).execute(args.through)
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    except (StudioError,FileNotFoundError,KeyError,ValueError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False),file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
