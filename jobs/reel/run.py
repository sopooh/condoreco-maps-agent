# Editor Reel: monta i Reel degli agenti Condoreco.
# Legge jobs/reel/recipes/*.json (scritte dalla funzione agents-reel), per ogni ricetta senza risultato:
# scarica le scene di Higgsfield, genera la voce narrante del Condor (Piper in italiano, oppure l'audio
# gia' pronto di ElevenLabs), monta scene + voce + suoni d'ambiente + sottotitoli + logo + chiusura,
# e scrive out/<id>/reel.mp4, cover.jpg e result.json.
import json, os, re, subprocess, sys, tempfile, traceback, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS = 1080, 1920, 30
TEAL = '0x0f8b8d'
FONT_BOLD = '/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf'
FONT_SEMI = '/usr/share/fonts/opentype/inter/Inter-SemiBold.otf'
VOICES = os.environ.get('PIPER_DIR', os.path.join(HERE, 'voices'))
UA = {'User-Agent': 'condoreco-reel-editor/1.0'}
# zona sicura dei Reel: in basso ci sono didascalia e pulsanti, i sottotitoli stanno sopra
SUB_MARGIN_V = 560


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} fallito: {p.stderr[-1500:]}")
    return p.stdout


def get(url, path):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r, open(path, 'wb') as f:
        f.write(r.read())
    return path


def duration(path):
    return float(run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path]).strip())


def has_audio(path):
    return bool(run(['ffprobe', '-v', 'error', '-select_streams', 'a', '-show_entries', 'stream=index', '-of', 'csv=p=0', path]).strip())


def tts_piper(text, voice, out):
    model = os.path.join(VOICES, f'{voice}.onnx')
    p = subprocess.run([sys.executable, '-m', 'piper', '-m', model, '-f', out, '--length-scale', '1.0', '--sentence-silence', '0.15'],
                       input=text, capture_output=True, text=True)
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError(f"Piper: {p.stderr[-800:]}")
    return out


def chunks(text, maxlen=34):
    # righe brevi da leggere al volo, al massimo due righe per sottotitolo
    # ogni frase inizia un sottotitolo nuovo, cosi' non si spezza a meta' tra due schermate
    out = []
    for sent in re.split(r'(?<=[.!?:])\s+', text.strip()):
        words, lines, cur = sent.split(), [], ''
        for w in words:
            if cur and len(cur) + 1 + len(w) > maxlen:
                lines.append(cur); cur = w
            else:
                cur = f'{cur} {w}'.strip()
        if cur:
            lines.append(cur)
        out += ['\\N'.join(lines[i:i + 2]) for i in range(0, len(lines), 2)]
    return out


def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f'{int(h)}:{int(m):02d}:{s:05.2f}'


def write_ass(path, events):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,Inter ExtraBold,64,&H00FFFFFF,&H00FFFFFF,&H00151515,&H64000000,0,0,0,0,100,100,0,0,1,7,2,2,90,90,{SUB_MARGIN_V},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(path, 'w', encoding='utf-8') as f:
        f.write(head)
        for a, b, t in events:
            f.write(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Sub,,0,0,0,,{t}\n")


def build(recipe, work, outdir):
    scenes = recipe['scenes']
    voice = recipe.get('voice', 'it_IT-paola-medium')
    audio_urls = recipe.get('audio_urls') or []
    parts, events, t0 = [], [], 0.0
    lead = 0.35  # la voce parte poco dopo l'inizio della scena
    for i, sc in enumerate(scenes):
        clip = get(sc['clip_url'], os.path.join(work, f'clip{i}.mp4'))
        narr = os.path.join(work, f'narr{i}.wav')
        if i < len(audio_urls) and audio_urls[i]:
            raw = get(audio_urls[i], os.path.join(work, f'narr{i}.src'))
            run(['ffmpeg', '-y', '-v', 'error', '-i', raw, '-ar', '48000', '-ac', '1', narr])
        else:
            tts_piper(sc['text'], voice, narr)
        nd = duration(narr)
        cd = duration(clip)
        seg = max(nd + lead + 0.45, 2.5)
        if sc.get('seconds'):
            # durata fissa dell'inquadratura (Reel da 15 secondi): la voce si accelera un poco se non ci sta
            seg = float(sc['seconds'])
            if nd + lead + 0.15 > seg:
                k = min((nd + lead + 0.15) / seg, 1.35)
                fast = os.path.join(work, f'narr{i}f.wav')
                run(['ffmpeg', '-y', '-v', 'error', '-i', narr, '-filter:a', f'atempo={k:.3f}', fast])
                narr = fast
                nd = duration(narr)
        hold = max(seg - cd, 0) + 0.1
        amb = '[0:a]volume=0.22,apad[amb]' if has_audio(clip) else f'anullsrc=r=48000:cl=stereo,atrim=0:{seg}[amb]'
        fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},setsar=1,"
              f"tpad=stop_mode=clone:stop_duration={hold:.2f},trim=0:{seg:.2f},setpts=PTS-STARTPTS,format=yuv420p[v];"
              f"{amb};[1:a]adelay={int(lead*1000)}|{int(lead*1000)},apad[nar];"
              f"[amb][nar]amix=inputs=2:normalize=0:duration=longest,atrim=0:{seg:.2f},aresample=48000,asetpts=PTS-STARTPTS[a]")
        part = os.path.join(work, f'part{i}.mp4')
        run(['ffmpeg', '-y', '-v', 'error', '-i', clip, '-i', narr, '-filter_complex', fc, '-map', '[v]', '-map', '[a]',
             '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-c:a', 'aac', '-b:a', '160k', '-ac', '2', '-ar', '48000', part])
        parts.append(part)
        # sottotitoli: la frase della scena divisa in pezzi, tempi proporzionali alla lunghezza
        pieces = chunks(sc['text'])
        total = sum(len(p.replace('\\N', ' ')) for p in pieces) or 1
        a = t0 + lead
        for p in pieces:
            b = a + nd * len(p.replace('\\N', ' ')) / total
            events.append((a, b, p))
            a = b
        t0 += seg
    # chiusura: fondo teal, logo, invito a cercare il palazzo
    end = os.path.join(work, 'end.mp4')
    logo = os.path.join(HERE, 'assets', 'logo-white.png')
    l1, l2 = recipe.get('end_text', ['Cerca il tuo palazzo', 'condoreco.com'])
    fc = (f"color=c={TEAL}:s={W}x{H}:r={FPS}:d=2.6[bg];[1:v]scale=300:-1[lg];[bg][lg]overlay=(W-w)/2:560[b1];"
          f"[b1]drawtext=fontfile={FONT_BOLD}:text='{esc(l1)}':fontsize=76:fontcolor=white:x=(w-text_w)/2:y=960,"
          f"drawtext=fontfile={FONT_SEMI}:text='{esc(l2)}':fontsize=60:fontcolor=white:x=(w-text_w)/2:y=1070,format=yuv420p[v]")
    run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-i', logo, '-filter_complex', fc,
         '-map', '[v]', '-map', '0:a', '-t', '2.6', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18', '-c:a', 'aac', '-b:a', '160k', end])
    parts.append(end)
    lst = os.path.join(work, 'list.txt')
    with open(lst, 'w') as f:
        f.writelines(f"file '{p}'\n" for p in parts)
    joined = os.path.join(work, 'joined.mp4')
    run(['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', lst, '-c', 'copy', joined])
    # passata finale: logo in alto a sinistra sulle scene, sottotitoli, codifica per Instagram
    ass = os.path.join(work, 'subs.ass')
    write_ass(ass, events)
    fc = (f"[1:v]scale=96:-1[lg];[0:v][lg]overlay=60:150:enable='lt(t,{t0:.2f})'[v1];"
          f"[v1]drawtext=fontfile={FONT_BOLD}:text='condoreco':fontsize=46:fontcolor=white:shadowcolor=black@0.45:shadowx=2:shadowy=2:"
          f"x=172:y=150+(96-text_h)/2:enable='lt(t,{t0:.2f})'[v2];[v2]subtitles={ass}:fontsdir=/usr/share/fonts/opentype/inter[v]")
    reel = os.path.join(outdir, 'reel.mp4')
    run(['ffmpeg', '-y', '-v', 'error', '-i', joined, '-i', logo, '-filter_complex', fc, '-map', '[v]', '-map', '0:a',
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-profile:v', 'high', '-pix_fmt', 'yuv420p', '-r', str(FPS),
         '-c:a', 'aac', '-b:a', '128k', '-ar', '48000', '-movflags', '+faststart', reel])
    # copertina 9:16: la card della prima slide sopra la prima scena sfocata, altrimenti un fotogramma
    cover = os.path.join(outdir, 'cover.jpg')
    if recipe.get('cover_card_url'):
        card = get(recipe['cover_card_url'], os.path.join(work, 'card.jpg'))
        fc = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=30[bg];"
              f"[1:v]scale={W}:-1[c];[bg][c]overlay=0:(H-h)/2")
        run(['ffmpeg', '-y', '-v', 'error', '-ss', '1', '-i', parts[0], '-i', card, '-filter_complex', fc, '-frames:v', '1', '-q:v', '2', cover])
    else:
        run(['ffmpeg', '-y', '-v', 'error', '-ss', '1', '-i', reel, '-frames:v', '1', '-q:v', '2', cover])
    return round(duration(reel), 2)


def esc(s):
    return str(s).replace('\\', '\\\\').replace("'", "\u2019").replace(':', '\\:').replace('%', '\\%')


def main():
    rdir, odir = os.path.join(HERE, 'recipes'), os.path.join(HERE, 'out')
    for name in sorted(os.listdir(rdir)):
        if not name.endswith('.json'):
            continue
        rid = name[:-5]
        outdir = os.path.join(odir, rid)
        if os.path.exists(os.path.join(outdir, 'result.json')):
            continue
        os.makedirs(outdir, exist_ok=True)
        try:
            recipe = json.load(open(os.path.join(rdir, name), encoding='utf-8'))
            with tempfile.TemporaryDirectory() as work:
                d = build(recipe, work, outdir)
            res = {'ok': True, 'id': rid, 'duration': d}
        except Exception as e:
            traceback.print_exc()
            res = {'ok': False, 'id': rid, 'errors': [str(e)[-1200:]]}
        json.dump(res, open(os.path.join(outdir, 'result.json'), 'w'), ensure_ascii=False)
        print(json.dumps(res))


if __name__ == '__main__':
    main()
