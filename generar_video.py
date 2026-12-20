"""Un día como hoy: genera un Short con voz y subtítulos y lo sube a YouTube.
Uso: python generar_video.py            (genera y sube)
     python generar_video.py --sin-subir (solo genera, para probar)
"""
import os, sys, json, random, asyncio, datetime, zoneinfo, subprocess
import requests, edge_tts

OUT = "salida"
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "UnDiaComoHoyBot/1.0 (canal educativo)"}
VOZ = "es-AR-TomasNeural"


def hoy():
    return datetime.datetime.now(zoneinfo.ZoneInfo("America/Argentina/Buenos_Aires"))


def elegir_hecho(f):
    url = f"https://api.wikimedia.org/feed/v1/wikipedia/es/onthisday/events/{f.month:02d}/{f.day:02d}"
    eventos = requests.get(url, headers=UA, timeout=30).json()["events"]
    con_foto = [e for e in eventos if any(p.get("originalimage") or p.get("thumbnail") for p in e.get("pages", []))]
    return random.choice(con_foto or eventos)


def bajar_imagen(ev):
    for p in ev.get("pages", []):
        u = (p.get("originalimage") or p.get("thumbnail") or {}).get("source")
        if u and u.lower().endswith((".jpg", ".jpeg", ".png")):
            r = requests.get(u, headers=UA, timeout=60)
            if r.ok:
                ruta = f"{OUT}/img" + os.path.splitext(u)[1]
                with open(ruta, "wb") as f:
                    f.write(r.content)
                return ruta
    return None


def hacer_guion(f, ev):
    contexto = " ".join(p.get("extract", "") for p in ev.get("pages", []))[:1500]
    prompt = f"""Sos guionista de YouTube Shorts en español rioplatense neutro. Canal: "Un día como hoy".
Fecha: {f.day}/{f.month}. Hecho: En {ev['year']}: {ev['text']}
Contexto de Wikipedia: {contexto}

Escribí un guion de 85 a 100 palabras (unos 35 segundos hablados):
1. Gancho de una frase que genere curiosidad (sin spoilear todo).
2. El hecho contado como una historia.
3. Un dato sorpresa o consecuencia.
4. Cierre exacto: "Seguime para el dato de mañana."
REGLAS: usá SOLO datos del hecho y el contexto, no inventes nada. Sin emojis ni acotaciones, solo texto para leer en voz alta.
Respondé en JSON: {{"titulo": "máx 80 caracteres, llamativo", "guion": "...", "descripcion": "1 o 2 frases"}}"""
    r = requests.post(
        "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
        params={"key": os.environ["GEMINI_API_KEY"]},
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json"}},
        timeout=90,
    )
    r.raise_for_status()
    return json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])


async def hacer_voz(texto, mp3):
    com = edge_tts.Communicate(texto, VOZ, rate="+8%", boundary="WordBoundary")
    eventos = []
    with open(mp3, "wb") as f:
        async for c in com.stream():
            if c["type"] == "audio":
                f.write(c["data"])
            elif c["type"] in ("WordBoundary", "SentenceBoundary"):
                eventos.append(c)
    return eventos


def tiempo(x):
    ms = int(x * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def hacer_srt(eventos, ruta):
    bloques = []
    for e in eventos:
        ini, dur = e["offset"] / 1e7, e["duration"] / 1e7
        pal = e["text"].split()
        if not pal:
            continue
        d, k = dur / len(pal), 0
        for i in range(0, len(pal), 3):
            g = pal[i:i + 3]
            bloques.append((ini + k * d, ini + (k + len(g)) * d, " ".join(g)))
            k += len(g)
    with open(ruta, "w", encoding="utf-8") as f:
        for i, (a, b, x) in enumerate(bloques, 1):
            f.write(f"{i}\n{tiempo(a)} --> {tiempo(b)}\n{x}\n\n")


def hacer_video(img, mp3, srt, salida):
    dur = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", mp3])) + 0.5
    entrada = ["-loop", "1", "-i", img] if img else ["-f", "lavfi", "-i", "color=c=0x1a1a2e:s=1080x1920"]
    estilo = "FontName=DejaVu Sans,Bold=1,FontSize=11,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=45"
    filtro = ("[0:v]split[a][b];"
              "[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=40:5[bg];"
              "[b]scale=1000:1000:force_original_aspect_ratio=decrease[fg];"
              "[bg][fg]overlay=(W-w)/2:(H-h)/2-150,format=yuv420p,"
              f"subtitles={srt}:force_style='{estilo}'[v]")
    subprocess.run(["ffmpeg", "-y", *entrada, "-i", mp3, "-filter_complex", filtro,
                    "-map", "[v]", "-map", "1:a", "-t", str(dur), "-r", "30",
                    "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", salida], check=True)


def subir(ruta, datos):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    cred = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                       client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                       token_uri="https://oauth2.googleapis.com/token")
    yt = build("youtube", "v3", credentials=cred)
    cuerpo = {
        "snippet": {"title": datos["titulo"][:95],
                    "description": datos["descripcion"] + "\n\n#Shorts #UnDiaComoHoy #DatoCurioso",
                    "categoryId": "27", "defaultLanguage": "es"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
    }
    r = yt.videos().insert(part="snippet,status", body=cuerpo,
                           media_body=MediaFileUpload(ruta, mimetype="video/mp4", resumable=True)).execute()
    print("Subido:", "https://youtube.com/shorts/" + r["id"])


if __name__ == "__main__":
    f = hoy()
    ev = elegir_hecho(f)
    print("Hecho:", ev["year"], ev["text"])
    datos = hacer_guion(f, ev)
    print("Título:", datos["titulo"])
    eventos = asyncio.run(hacer_voz(datos["guion"], f"{OUT}/voz.mp3"))
    hacer_srt(eventos, f"{OUT}/subs.srt")
    hacer_video(bajar_imagen(ev), f"{OUT}/voz.mp3", f"{OUT}/subs.srt", f"{OUT}/video.mp4")
    with open(f"{OUT}/texto.txt", "w", encoding="utf-8") as t:
        t.write(f"{datos['titulo']}\n\n{datos['descripcion']}\n\n#Shorts #UnDiaComoHoy #DatoCurioso\n")
    if "--sin-subir" not in sys.argv:
        subir(f"{OUT}/video.mp4", datos)
