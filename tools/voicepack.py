#!/usr/bin/env python3
"""Заранее озвученные слова и фразы (Kokoro-82M, Apache-2.0) -> файлы для приложения.
  gen  --voice af_heart --shard 0 --of 10 --texts texts.json --out dir   (озвучка своей доли)
  pack --texts texts.json --clips dir --out voice                        (склейка в 64 осколка на голос)
Формат: voice/<голос>/s<N>.json {текст:[смещение,длина]} + s<N>.bin (ogg/opus подряд); N = djb2(текст) % 64."""
import argparse, json, os, subprocess, sys, glob, re
NS = 64
def h(s):
    b = s.encode('utf-16-le'); x = 5381
    for i in range(0, len(b), 2):
        x = ((x * 33) ^ int.from_bytes(b[i:i+2], 'little')) & 0xFFFFFFFF
    return x
ENC = ['-af', 'silenceremove=start_periods=1:start_threshold=-50dB,areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse', '-c:a', 'libopus', '-b:a', '22k', '-application', 'voip', '-f', 'ogg']
def encode(raw, fmt, sr, f):
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', fmt, '-ar', str(sr), '-ac', '1', '-i', '-'] + ENC + [f], input=raw, check=True)
def synth(a):
    """возвращает функцию text -> (сырые байты, формат ffmpeg, частота)"""
    import numpy as np
    if a.voice == 'ru':
        from piper import PiperVoice
        v = PiperVoice.load(a.piper)
        def f(t):
            parts = []; sr = v.config.sample_rate
            for c in v.synthesize(t):
                parts.append(c.audio_int16_bytes); sr = getattr(c, 'sample_rate', sr)
            return b''.join(parts), 's16le', sr
        return f
    from kokoro_onnx import Kokoro
    k = Kokoro(a.model, a.voices)
    def g(t):
        audio, sr = k.create(t, voice=a.voice, speed=1.0, lang='en-gb' if a.voice[0] == 'b' else 'en-us')
        return audio.astype('float32').tobytes(), 'f32le', sr
    return g
def gen_list(a, texts, out):
    os.makedirs(out, exist_ok=True); f0 = synth(a)
    mine = [(i, t) for i, t in enumerate(texts) if i % a.of == a.shard]; n = 0
    for i, t in mine:
        f = os.path.join(out, f'{i}.ogg')
        if os.path.exists(f): continue
        try:
            raw, fmt, sr = f0(t); encode(raw, fmt, sr, f)
        except Exception as e:
            print('ошибка', i, t[:40], e, file=sys.stderr); continue
        n += 1
        if n % 100 == 0: print(a.voice, a.shard, n, '/', len(mine), flush=True)
def gen(a): gen_list(a, json.load(open(a.texts)), a.out)
# ---- новые уроки: озвучиваем только то, чего нет в базовом пакете, и дописываем в voice/extra/ ----
norm = lambda t: re.sub(r'^["\u201c\u201d]+|["\u201c\u201d]+$', '', re.sub(r'\s+', ' ', str(t)).strip())
def collect(content):
    en, ru = set(), set()
    def add(t):
        if t is None: return
        t = norm(t)
        if 1 < len(t) < 420 and (re.search(r'[A-Za-z]{2}', t) or re.fullmatch(r'[AaIi]', t)): en.add(t)
    def addru(t):
        if t is None: return
        t = norm(t)
        if 1 < len(t) < 420 and re.search(r'[А-Яа-яЁё]{2}', t): ru.add(t)
    def pairs(s):
        for p in re.split(r';\s*', str(s or '')):
            q = p.split('|'); add(q[0]); addru(q[1] if len(q) > 1 else None)
    try:
        for u in json.load(open(os.path.join(content, 'units.json'), encoding='utf8')): pairs(u.get('w')); pairs(u.get('p'))
    except Exception as e: print('units.json:', e)
    try:
        for s in json.load(open(os.path.join(content, 'courses.json'), encoding='utf8')):
            for l in str(s.get('m', '')).split('\n'):
                if len(l) < 3: continue
                k, b = l[0], l[2:]
                if k in 'WP': pairs(b)
                elif k == 'D': q = re.sub(r'^[A-Z]:\s*', '', b).split(' | '); add(q[0]); addru(q[1] if len(q) > 1 else None)
                elif k == 'X': add(b)
    except Exception as e: print('courses.json:', e)
    return en, ru
def load_extra(od):
    idx, bins = [dict() for _ in range(NS)], [bytearray() for _ in range(NS)]
    for n in range(NS):
        try: idx[n] = json.load(open(os.path.join(od, f's{n}.json'), encoding='utf8')); bins[n] = bytearray(open(os.path.join(od, f's{n}.bin'), 'rb').read())
        except Exception: pass
    return idx, bins
def delta(a):
    en, ru = collect(a.content)
    base = {'en': set(json.load(open(os.path.join(a.content, 'voice', 'base-en.json'), encoding='utf8'))), 'ru': set(json.load(open(os.path.join(a.content, 'voice', 'base-ru.json'), encoding='utf8')))}
    plan = {'af_heart': ('en', en), 'am_michael': ('en', en), 'ru': ('ru', ru)}
    changed = False
    for v, (lg, texts) in plan.items():
        od = os.path.join(a.content, 'voice', 'extra', v); idx, bins = load_extra(od)
        have = set(k for d in idx for k in d)
        need = sorted(t for t in texts if t not in base[lg] and t not in have)
        print(v, 'новых:', len(need), flush=True)
        if not need: continue
        a.voice = v; a.shard, a.of = 0, 1; tmp = os.path.join('clips-extra', v); gen_list(a, need, tmp)
        for i, t in enumerate(need):
            f = os.path.join(tmp, f'{i}.ogg')
            if not os.path.exists(f): continue
            d = open(f, 'rb').read(); n = h(t) % NS; idx[n][t] = [len(bins[n]), len(d)]; bins[n] += d
        os.makedirs(od, exist_ok=True)
        for n in range(NS):
            json.dump(idx[n], open(os.path.join(od, f's{n}.json'), 'w', encoding='utf8'), ensure_ascii=False, separators=(',', ':')); open(os.path.join(od, f's{n}.bin'), 'wb').write(bins[n])
        changed = True
    print('изменения:', changed)
def pack(a):
    for vd in sorted(glob.glob(os.path.join(a.clips, '*'))):
        v = os.path.basename(vd); texts = json.load(open(a.texts_ru if v == 'ru' else a.texts)); od = os.path.join(a.out, v); os.makedirs(od, exist_ok=True)
        idx = [dict() for _ in range(NS)]; bins = [bytearray() for _ in range(NS)]; miss = 0
        for i, t in enumerate(texts):
            f = os.path.join(vd, f'{i}.ogg')
            if not os.path.exists(f): miss += 1; continue
            d = open(f, 'rb').read(); n = h(t) % NS
            idx[n][t] = [len(bins[n]), len(d)]; bins[n] += d
        for n in range(NS):
            json.dump(idx[n], open(os.path.join(od, f's{n}.json'), 'w'), ensure_ascii=False, separators=(',', ':')); open(os.path.join(od, f's{n}.bin'), 'wb').write(bins[n])
        print(v, 'готово', len(texts) - miss, 'из', len(texts), 'МБ', round(sum(len(b) for b in bins) / 1e6, 1))
if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('cmd'); p.add_argument('--voice', default='af_heart'); p.add_argument('--shard', type=int, default=0); p.add_argument('--of', type=int, default=1)
    p.add_argument('--texts', default='texts.json'); p.add_argument('--out', default='out'); p.add_argument('--clips', default='clips'); p.add_argument('--model', default='kokoro-v1.0.onnx'); p.add_argument('--voices', default='voices-v1.0.bin'); p.add_argument('--texts-ru', dest='texts_ru', default='texts-ru.json'); p.add_argument('--piper', default='ru_RU-irina-medium.onnx'); p.add_argument('--content', default='.')
    a = p.parse_args(); {'gen': gen, 'pack': pack, 'delta': delta}[a.cmd](a)
