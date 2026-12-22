# -*- coding: utf-8 -*-
"""ضغط PDF (بيشتغل لوحده في عملية فرعية): python compress.py <in> <out> <balanced|strong>

بيصغّر الصور الملونة والرمادي الكبيرة بس، وبيسيب الماسكات والأبيض والأسود والصور اللي هتكبر.
بيطبع سطر JSON واحد. الأصل عمره ما بيتعدّل."""
import io
import json
import sys

LEVELS = {"balanced": (150, 75), "strong": (110, 60)}
MAX_PIXELS = 60_000_000        # صورة أكبر من كده بنسيبها (حماية من قنابل الصور)


def _signed(pdf):
    form = pdf.Root.get("/AcroForm")
    if form is None:
        return False
    if int(form.get("/SigFlags", 0)) & 1:
        return True
    return any(f.get("/FT") == "/Sig" and f.get("/V") is not None for f in form.get("/Fields", []))


def _images(pikepdf, page):
    """كل صور الصفحة (ومنها اللي جوه Form XObjects)."""
    seen, todo = set(), [page.obj.get("/Resources")]
    while todo:
        res = todo.pop()
        xobjects = res.get("/XObject") if res is not None else None
        if xobjects is None:
            continue
        for _name, obj in xobjects.items():
            key = obj.objgen
            if key in seen:
                continue
            seen.add(key)
            if obj.get("/Subtype") == "/Image":
                yield obj
            elif obj.get("/Subtype") == "/Form":
                todo.append(obj.get("/Resources"))


def _shrink(pikepdf, Image, obj, max_side, quality):
    if obj.get("/ImageMask", False) or "/SMask" in obj or "/Mask" in obj or "/Decode" in obj:
        return False
    w, h = int(obj.Width), int(obj.Height)
    if int(obj.get("/BitsPerComponent", 8)) != 8 or w * h > MAX_PIXELS or max(w, h) < 200:
        return False
    try:
        img = pikepdf.PdfImage(obj).as_pil_image()
    except Exception:          # noqa: صيغة مش مدعومة → تفضل زي ما هي
        return False
    if img.mode not in ("RGB", "L"):
        return False           # CMYK / Indexed / 1-bit: ماتتلمسش
    if max(w, h) > max_side:
        k = max_side / float(max(w, h))
        img = img.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality, optimize=True)
    data = buf.getvalue()
    if len(data) >= len(obj.read_raw_bytes()) * 0.9:
        return False
    obj.write(data, filter=pikepdf.Name.DCTDecode)
    obj.Width, obj.Height = img.size
    obj.ColorSpace = pikepdf.Name.DeviceRGB if img.mode == "RGB" else pikepdf.Name.DeviceGray
    obj.BitsPerComponent = 8
    if "/DecodeParms" in obj:
        del obj["/DecodeParms"]
    return True


def compress(src, dst, level="balanced"):
    import os
    import pikepdf
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    dpi, quality = LEVELS[level]
    try:
        pdf = pikepdf.open(src)
    except pikepdf.PasswordError:
        return {"ok": False, "error": "password"}
    except pikepdf.PdfError:
        return {"ok": False, "error": "broken"}
    with pdf:
        if pdf.is_encrypted:
            return {"ok": False, "error": "password"}
        if _signed(pdf):
            return {"ok": False, "error": "signed"}
        pages, changed, done = len(pdf.pages), 0, set()
        for page in pdf.pages:
            box = [float(x) for x in page.mediabox]
            side_in = max(abs(box[2] - box[0]), abs(box[3] - box[1])) / 72.0
            max_side = max(200, int(side_in * dpi))
            for obj in _images(pikepdf, page):
                if obj.objgen not in done:
                    done.add(obj.objgen)
                    changed += _shrink(pikepdf, Image, obj, max_side, quality)
        pdf.remove_unreferenced_resources()
        pdf.save(dst, compress_streams=True, object_stream_mode=pikepdf.ObjectStreamMode.generate)
    with pikepdf.open(dst) as out:
        if len(out.pages) != pages:
            return {"ok": False, "error": "pages"}
    a, z = os.path.getsize(src), os.path.getsize(dst)
    if z > a * 0.9:
        return {"ok": False, "error": "no_gain"}
    return {"ok": True, "before": a, "after": z, "pages": pages, "images": changed}


if __name__ == "__main__":
    try:
        result = compress(sys.argv[1], sys.argv[2], sys.argv[3])
    except MemoryError:
        result = {"ok": False, "error": "memory"}
    except Exception as e:     # noqa
        result = {"ok": False, "error": type(e).__name__}
    print(json.dumps(result), flush=True)
