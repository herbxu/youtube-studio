"""Paid AV inference for Beijing endpoints only. Never follow redirects or log API keys."""
import base64
import http.client
import json
import re
import time

from .core import StudioError, digest, file_hash, read, require, write
from .cut_review import locked
from .local_env import local_values

MODEL = "qwen3.8-omni-flash"
KEY = "DASHSCOPE_API_KEY"
VIDEO_BASE64_LIMIT = 10_000_000


def config():
    workspace = local_values({"DASHSCOPE_WORKSPACE_ID"}).get("DASHSCOPE_WORKSPACE_ID","").strip()
    require(not workspace or re.fullmatch("[a-zA-Z0-9-]{1,63}",workspace),"业务空间 ID 非法")
    host = f"{workspace}.cn-beijing.maas.aliyuncs.com" if workspace else "dashscope.aliyuncs.com"
    return {"provider":"aliyun","model":MODEL,"host":host,"route":"/compatible-mode/v1/chat/completions"}


def payload(encoded,prompt,fps):
    require(len(encoded)<VIDEO_BASE64_LIMIT,"视频 Base64 超过百炼限制，未发请求")
    item = {"type":"video_url","video_url":{"url":"data:video/mp4;base64,"+encoded},"fps":fps}
    request = {"model":MODEL,"messages":[{"role":"user","content":[item,{"type":"text","text":prompt}]}],
               "stream":True,"stream_options":{"include_usage":True},"modalities":["text"],
               "reasoning_effort":"none","max_tokens":2048}
    return json.dumps(request,ensure_ascii=False,separators=(",",":")).encode()


def decode(response):
    usage,req_id,model,finish = None,None,None,None
    pieces = []
    for raw in response:
        if not raw.startswith(b"data:"):
            continue
        line = raw[5:].strip()
        if line==b"[DONE]":
            break
        if not line:
            continue
        packet = json.loads(line)
        require(isinstance(packet,dict) and not packet.get("error"),"推理服务返回错误")
        req_id = packet.get("id") or req_id
        model = packet.get("model") or model
        usage = packet.get("usage") or usage
        for choice in packet.get("choices") or []:
            if choice.get("index",0)!=0:
                continue
            finish = choice.get("finish_reason") or finish
            msg = choice.get("delta") or {}
            if isinstance(msg.get("content"),str):
                pieces.append(msg["content"])
    return {"raw":"".join(pieces),"request_id":req_id or response.getheader("x-request-id"),"returned_model":model,
            "usage":usage,"finish":finish}


def modality_usage(usage):
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    return {k:details.get(k,usage.get(k)) for k in ("audio_tokens","video_tokens","image_tokens")}


def validate(answer,req):
    usage = answer.get("usage")
    require(answer.get("request_id") and answer.get("finish")=="stop" and answer.get("raw")
            and isinstance(usage,dict) and (usage.get("prompt_tokens") or 0)>0,
            f"响应不完整或无用量，已保存，核账后才能重发 {req}")
    m = modality_usage(usage)
    require(m["audio_tokens"]!=0 and not (m["video_tokens"]==0 and not m["image_tokens"]),
            f"回执显示缺少画面或音频，不作为声画观察 {req}")
    # Absent meter fields are unknown, not a measurement of decoded tensors.
    return {**answer,"modalities":m,"billing_id":req,
            "modality_meter":"both_reported" if m["audio_tokens"] and (m["video_tokens"] or m["image_tokens"])
            else "not_itemized"}


class Cloud:
    def __init__(self,cfg,ledger,limit,retry):
        self.cfg,self.ledger,self.limit,self.retry = cfg,ledger,limit,retry
        self.sent = 0
        require(cfg==config(),"审片只允许当前阿里云百炼配置")
        self.detail_fps = 6
        require(type(limit) is int and limit>0,"请明确设置本次最大新增付费请求数 --max-requests")
        require(not retry or re.fullmatch("[a-f0-9]{64}",retry),"只可指定一个完整的待核账请求指纹")

    def infer(self,clip,prompt,fps):
        encoded = base64.b64encode(clip.read_bytes()).decode("ascii")
        body = payload(encoded,prompt,fps)
        require(len(body)<64_000_000,"超过请求体积限制，未发请求")
        fingerprint = digest([self.cfg,file_hash(clip),prompt,fps])
        path = self.ledger/(fingerprint+".json")
        with locked(self.ledger):
            if path.exists():
                prior = read(path)
                require(prior["fingerprint"]==fingerprint,"请求指纹不一致")
                if prior["state"]=="received" and self.retry!=fingerprint:
                    require(digest(prior["answer"])==prior["checksum"],"云端推理回执已变化")
                    return validate(prior["answer"],fingerprint)
                require(self.retry==fingerprint,f"前次请求状态未确认，已停止重发。核账编号 {fingerprint}")
            require(self.sent<self.limit,"本次新增请求数已用完，已完成片段会复用")
            api_key = local_values({KEY}).get(KEY,"").strip()
            require(api_key and api_key.isascii() and api_key.isprintable(),
                    f"请在工作室 .env.local 配置北京地域 {KEY}，不复用配音专用密钥")
            if path.exists():
                write(self.ledger/"history"/f"{fingerprint}-{time.time_ns()}.json",prior)
                self.retry = None
            row = {"state":"uncertain","fingerprint":fingerprint,"model":self.cfg["model"],
                   "provider":"aliyun","time":time.time(),"clip_sha256":file_hash(clip),"fps":fps}
            write(path,row)
            self.sent += 1
            conn = http.client.HTTPSConnection(self.cfg["host"],timeout=240)
            try:
                conn.request("POST",self.cfg["route"],body,
                    {"Authorization":"Bearer "+api_key,"Content-Type":"application/json"})
                response = conn.getresponse()
                row["http_status"] = response.status
                if response.status!=200:
                    write(path,row)
                    raise StudioError(f"云端 HTTP {response.status}，请查权限、额度及请求记录 {fingerprint}")
                answer = decode(response)
            except (OSError,http.client.HTTPException,ValueError,AttributeError,TypeError,StudioError):
                write(path,row)
                raise StudioError(f"云端请求未完成，HTTP {row.get('http_status','未知')}。禁止自动重发，核账编号 {fingerprint}") from None
            finally:
                conn.close()
            write(path,{**row,"state":"received","answer":answer,"checksum":digest(answer)})
            return validate(answer,fingerprint)

    def close(self):
        pass


def totals(base,report):
    receipts = {}
    overview = report["whole_review"] if "whole_review" in report else report["ending_review"]
    for part in [*report["parts"],overview,*report["detail"]]:
        out = read(base/part["receipt"])["output"]
        receipts[out["billing_id"]] = out
    return {"distinct_requests":len(receipts),
            "unitemized":sum(r["modality_meter"]=="not_itemized" for r in receipts.values()),
            **{k:sum(r["usage"][k] for r in receipts.values())
               if all(type(r["usage"].get(k)) is int for r in receipts.values()) else None
               for k in ("prompt_tokens","completion_tokens","total_tokens")}}

