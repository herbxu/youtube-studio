"""Extend selected quiet seams in PCM16. The source take stays sample-exact."""
import wave
from pathlib import Path

import numpy as np
from .core import normalize, require


def read_pcm(audio):
    with wave.open(str(audio),'rb') as f:
        require(f.getnchannels()==1 and f.getsampwidth()==2,'停顿处理需要单声道PCM16')
        return f.getparams(), np.frombuffer(f.readframes(f.getnframes()),dtype='<i2')


def quiet_cut(samples, rate, start, end):
    width = round(.02*rate)
    first, last = max(0,round(start*rate)), min(len(samples),round(end*rate))-width
    require(last>=first, '词间没有足够安静的接缝，保留原录音')
    starts = np.arange(first,last+1,max(1,round(.005*rate)))
    rms = np.array([np.sqrt(np.mean((samples[a:a+width].astype(float)/32768)**2)) for a in starts])
    k = int(np.argmin(rms))
    require(rms[k]<.0126,'停顿锚点附近无低能量接缝，不得切断发音')
    # Choose the lowest discontinuity inside the quiet window. No fades on speech.
    lo = int(starts[k]+width//4)
    levels = np.abs(samples[lo-1:lo+width//2].astype(int))
    jumps = np.maximum(levels[1:],levels[:-1])
    cut = lo+int(np.argmin(jumps))
    require(jumps.min()<=128, '接缝两侧波形偏离零点，保留原声')
    return cut/rate, float(20*np.log10(max(rms[k],1e-10)))


def internal_edits(samples, rate, rows, words):
    text, positions = '', []
    for i,w in enumerate(words):
        token = normalize(w['text'])
        text += token
        positions.extend([i]*len(token))
    result = []
    for row in rows:
        cue = normalize(row['after'])
        require(cue and text.find(cue)>=0 and text.find(cue)==text.rfind(cue),'停顿锚点必须唯一')
        pos = text.index(cue)+len(cue)
        require(pos<len(text),'停顿必须位于句群之间，不能补片尾静音')
        idx, nxt = positions[pos-1], positions[pos]
        require(idx!=nxt,'停顿锚点落在词内，改用完整词尾')
        end, following = words[idx]['end'], words[nxt]['start']
        require(0<=end<=following<=len(samples)/rate+.001, '对齐时间冲突，保留原声')
        existing = following-end
        extra = row['seconds']-existing
        if extra<.02:
            continue
        at, db = quiet_cut(samples,rate,end,following)
        result.append({'after':row['after'],'at':at,'insert_seconds':extra,'requested_gap_seconds':row['seconds'],
                       'measured_word_gap_seconds':existing,'seam_rms_dbfs':db})
    require(all(a['at']<b['at'] for a,b in zip(result,result[1:])),'停顿顺序无效')
    return result


def plan(audio, rows, transcript):
    params, samples = read_pcm(audio)
    return internal_edits(samples, params.framerate, rows, transcript['words'])


def edge_quiet(samples, rate):
    # Read outwards from the join. Only contiguous quiet counts towards the gap.
    width = round(.01*rate)
    count = 0
    for start in range(0,min(len(samples),2*rate)-width+1,width):
        if np.sqrt(np.mean((samples[start:start+width].astype(float)/32768)**2)) >= .0063:
            break
        count += width
    return count/rate


def boundary_edit(left, right, rate, target):
    before = edge_quiet(left[::-1],rate)
    after = edge_quiet(right,rate)
    extra = target-before-after
    if extra<.02:
        return []
    require(before>=.02, '前段结尾没有安全接缝，须复听原录音')
    end = len(left)/rate
    at, db = quiet_cut(left,rate,end-before,end)
    return [dict(at=at, insert_seconds=extra, measured_quiet_seconds=before+after,
                 requested_gap_seconds=target, seam_rms_dbfs=db)]


def between(current, following, seconds):
    a, left = read_pcm(current)
    b, right = read_pcm(following)
    require(a.framerate==b.framerate, '段间停顿需要同一采样率')
    return boundary_edit(left,right,a.framerate,seconds)


def insert(samples, rate, edits):
    pieces, cursor = [], 0
    for edit in edits:
        cut = round(edit['at']*rate)
        size = round(edit['insert_seconds']*rate)
        require(cursor<cut<len(samples) and size>0, '停顿位置无效')
        pieces.extend([samples[cursor:cut],np.zeros(size,dtype='<i2')])
        cursor = cut
    return np.concatenate([*pieces,samples[cursor:]])


def apply(audio, edits, output):
    require(Path(output).resolve()!=Path(audio).resolve(), '保留原录音')
    params, samples = read_pcm(audio)
    with wave.open(str(output),'wb') as f:
        f.setparams(params)
        f.writeframes(insert(samples,params.framerate,edits).tobytes())
