"""Local cartoon portraits and talking frames for the Indian seats.

For each seat key with a photo in photos/<key>.png (or .jpg), this makes four frames in
app/public/portraits/: <key>-base.png, <key>-open.png, <key>-mid.png and <key>-blink.png.

    python scripts/cartoonify.py              every seat below that has a photo
    python scripts/cartoonify.py kunal mittal only these seats

Everything runs on this machine with OpenCV and MediaPipe. The two MediaPipe models are
downloaded once into scripts/models/ (ignored by git).

Steps per seat:
  1. Read the photo and downscale it so the long side is at most 1600 px.
  2. Find the face with MediaPipe Face Landmarker (478 points). If it finds none (sunglasses
     can cause this), fall back to an OpenCV Haar face box: the base frame is still made, and
     the mouth and blink frames are skipped because there are no landmarks to place them.
  3. Crop a square around head and shoulders and resize it to 560 x 560.
  4. Cartoonify: bilateral filter passes, k-means colour quantise, dark edge lines, blend.
  5. Cut the person out with the MediaPipe selfie segmenter and put a soft circle in the
     seat's roster colour behind them, on a transparent background.
  6. From the same crop and landmarks: open (dark mouth about 35% of mouth width tall, lower
     lip and chin warped down), mid (half that), blink (eyes painted closed with skin colour
     sampled just above the eye and a thin lid line).
"""
import json
import sys
import urllib.request
from pathlib import Path

import cv2
import numpy as np

try:
    import mediapipe as mp
    from mediapipe.tasks.python import vision
    from mediapipe.tasks.python.core.base_options import BaseOptions
except ImportError:
    sys.exit("Needs mediapipe, opencv-python and numpy: pip install mediapipe opencv-python numpy")

ROOT = Path(__file__).resolve().parent.parent
PHOTOS = ROOT / "photos"
OUT = ROOT / "app" / "public" / "portraits"
ROSTER = ROOT / ".claude" / "skills" / "roast-room" / "roster.json"
MODELS = ROOT / "scripts" / "models"
MODEL_URLS = {
    "face_landmarker.task": "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
    "selfie_segmenter.tflite": "https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite",
}

SEATS = ["kamath", "vembu", "kunal", "murthy", "nayar", "mittal", "aman"]
MAX_SIDE = 1600
SIZE = 560
FACE_FRAC = 0.36      # face width (cheek to cheek) as a share of the frame, about the original seats' scale
FACE_CY = 0.42        # vertical centre of the face in the frame
OPEN_FRAC = 0.35      # open mouth height as a share of mouth width
K_COLOURS = 8

# MediaPipe Face Mesh indices
MOUTH_L, MOUTH_R = 61, 291
INNER_UP = [78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308]
INNER_LO = [78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308]
CHIN = 152
EYES = {
    "left": {"ring": [33, 246, 161, 160, 159, 158, 157, 173, 133, 155, 154, 153, 145, 144, 163, 7],
             "upper": [33, 246, 161, 160, 159, 158, 157, 173, 133],
             "lower": [33, 7, 163, 144, 145, 153, 154, 155, 133]},
    "right": {"ring": [263, 466, 388, 387, 386, 385, 384, 398, 362, 382, 381, 380, 374, 373, 390, 249],
              "upper": [263, 466, 388, 387, 386, 385, 384, 398, 362],
              "lower": [263, 249, 390, 373, 374, 380, 381, 382, 362]},
}


def model(name):
    p = MODELS / name
    if not p.exists():
        MODELS.mkdir(parents=True, exist_ok=True)
        print(f"  downloading {name}")
        urllib.request.urlretrieve(MODEL_URLS[name], p)
    return str(p)


def find_photo(key):
    for ext in (".png", ".jpg", ".jpeg"):
        p = PHOTOS / f"{key}{ext}"
        if p.exists():
            return p
    return None


def load_photo(p):
    im = cv2.imread(str(p), cv2.IMREAD_COLOR)
    if im is None:
        return None
    s = MAX_SIDE / max(im.shape[:2])
    if s < 1:
        im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return im


def seat_colour(key):
    seats = json.loads(ROSTER.read_text(encoding="utf-8"))["seats"]
    hexc = next((s["color"] for s in seats if s["key"] == key), "#888888").lstrip("#")
    r, g, b = (int(hexc[i:i + 2], 16) for i in (0, 2, 4))
    return np.array([b, g, r], np.float32)


# ---------- face finding ----------

def landmarks(landmarker, im):
    rgb = cv2.cvtColor(im, cv2.COLOR_BGR2RGB)
    res = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not res.face_landmarks:
        return None
    h, w = im.shape[:2]
    return np.array([[p.x * w, p.y * h] for p in res.face_landmarks[0]], np.float32)


def haar_box(im):
    gray = cv2.equalizeHist(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
    best = None
    for name in ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml", "haarcascade_profileface.xml"):
        cc = cv2.CascadeClassifier(cv2.data.haarcascades + name)
        for flip in (False, True):
            g = cv2.flip(gray, 1) if flip else gray
            faces = cc.detectMultiScale(g, 1.1, 5, minSize=(40, 40))
            for (x, y, w, h) in faces:
                if flip:
                    x = g.shape[1] - x - w
                if best is None or w * h > best[2] * best[3]:
                    best = (x, y, w, h)
        if best is not None:
            return best
    return None


# ---------- crop ----------

def crop_square(im, cx, cy, face_w):
    """Square crop with the face at a fixed scale and place. Returns crop, valid mask, transform."""
    side = face_w / FACE_FRAC
    x0 = cx - side / 2
    y0 = cy - FACE_CY * side
    s = SIZE / side
    M = np.array([[s, 0, -x0 * s], [0, s, -y0 * s]], np.float32)
    crop = cv2.warpAffine(im, M, (SIZE, SIZE), flags=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)
    valid = cv2.warpAffine(np.full(im.shape[:2], 255, np.uint8), M, (SIZE, SIZE),
                           flags=cv2.INTER_LINEAR, borderValue=0)
    return crop, valid, M


def to_crop(pts, M):
    return pts @ M[:, :2].T + M[:, 2]


# ---------- cartoon ----------

def cartoon(bgr):
    smooth = bgr.copy()
    for _ in range(5):
        smooth = cv2.bilateralFilter(smooth, 9, 40, 7)
    lab = cv2.cvtColor(smooth, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float32)
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, lbl, ctr = cv2.kmeans(lab, K_COLOURS, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    quant = cv2.cvtColor(ctr[lbl.flatten()].reshape(bgr.shape).astype(np.uint8), cv2.COLOR_LAB2BGR)
    quant = cv2.medianBlur(quant, 5)

    gray = cv2.medianBlur(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), 7)
    edges = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 9, 6)
    ink = 1 - cv2.GaussianBlur(edges, (3, 3), 0).astype(np.float32) / 255  # 1 where a line is
    # drop isolated speckle so only real contours draw
    ink = cv2.morphologyEx((ink > 0.5).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)).astype(np.float32)
    ink = cv2.GaussianBlur(ink, (3, 3), 0)

    base = 0.75 * quant.astype(np.float32) + 0.25 * smooth.astype(np.float32)
    line = np.array([40, 32, 30], np.float32)
    out = base * (1 - 0.85 * ink[..., None]) + line * (0.85 * ink[..., None])
    return np.clip(out, 0, 255).astype(np.uint8)


def person_mask(segmenter, bgr, valid):
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = segmenter.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    m = res.confidence_masks[-1].numpy_view().astype(np.float32)
    m = cv2.resize(m, (SIZE, SIZE))
    m = np.clip((m - 0.35) / 0.3, 0, 1)
    # keep only the person whose face is at the centre (drops people standing behind)
    n, lbl = cv2.connectedComponents((m > 0.5).astype(np.uint8))
    seed = lbl[int(FACE_CY * SIZE), SIZE // 2]
    if seed:
        keep = cv2.dilate((lbl == seed).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(np.float32)
        m *= keep
    # bust prior: above the shoulders, only the head column belongs to this person
    # (crowd photos put other heads right beside the face)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    fw = FACE_FRAC * SIZE
    y_sh = FACE_CY * SIZE + 0.25 * fw
    half = 0.95 * fw + np.clip(yy - y_sh, 0, None) * 3.0
    prior = np.clip((half - np.abs(xx - SIZE / 2)) / 12, 0, 1)
    m *= prior
    m = cv2.GaussianBlur(m, (0, 0), 1.5)
    # fade out where the photo ends instead of a hard cut
    v = cv2.GaussianBlur(cv2.erode(valid, np.ones((9, 9), np.uint8)).astype(np.float32) / 255, (0, 0), 6)
    return m * v


def compose(cart, mask, colour):
    """Transparent frame, soft seat-colour circle, person on top."""
    yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    r = np.hypot(xx - SIZE / 2, yy - SIZE * 0.52)
    R = SIZE * 0.44
    disc = np.clip((R - r) / 18 + 0.5, 0, 1)                 # soft edge
    shade = 1 - 0.18 * np.clip(r / R, 0, 1) ** 2            # a little lighter in the middle
    disc_rgb = colour[None, None, :] * shade[..., None]
    a_p = mask[..., None]
    a_d = disc[..., None] * 0.9
    alpha = a_p + a_d * (1 - a_p)
    rgb = (cart.astype(np.float32) * a_p + disc_rgb * a_d * (1 - a_p)) / np.maximum(alpha, 1e-4)
    out = np.dstack([np.clip(rgb, 0, 255), np.clip(alpha[..., 0] * 255, 0, 255)]).astype(np.uint8)
    return out


# ---------- frames ----------

def mouth_gap(L):
    """Mouth width and how far apart the inner lips already are in the photo."""
    w = float(np.linalg.norm(L[MOUTH_R] - L[MOUTH_L]))
    return w, max(float(L[14, 1] - L[13, 1]), 0.0)


def mouth_frame(cart, mask, L, total):
    """Open the mouth to `total` px between the inner lips: warp the lower lip and chin down by
    whatever the photo's own gap does not already cover, and fill the opening with a dark mouth."""
    w, gap = mouth_gap(L)
    h = max(total - gap, 0.0)
    cx = float((L[MOUTH_L, 0] + L[MOUTH_R, 0]) / 2)
    y_up = float(L[13, 1])
    y_lo = float(L[14, 1])
    y_chin = float(L[CHIN, 1])

    yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    # horizontal falloff: full under the mouth, fading across the jaw
    wx = np.exp(-((xx - cx) / (0.95 * w)) ** 4)
    # vertical: 0 above the lip line, rising to 1 by the lower lip, held through the chin, then fading
    ramp = np.clip((yy - y_up) / max(y_lo - y_up + 0.25 * h, 2), 0, 1)
    ramp = ramp * ramp * (3 - 2 * ramp)
    tail = np.exp(-np.clip(yy - y_chin, 0, None) ** 2 / (2 * (0.45 * w) ** 2))
    dy = h * wx * ramp * tail
    map_x = xx
    map_y = yy - dy
    warped = cv2.remap(cart, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    wmask = cv2.remap(mask, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    # mouth hole: original upper inner lip, lower inner lip moved down with the warp
    up = L[INNER_UP].copy()
    lo = L[INNER_LO].copy()
    lo_dy = h * np.exp(-((lo[:, 0] - cx) / (0.95 * w)) ** 4)
    lo[:, 1] += lo_dy
    # make the shape a rounded oval even if the photo mouth was closed
    poly = np.vstack([up, lo[::-1]]).astype(np.float32)
    hole = np.zeros((SIZE, SIZE), np.uint8)
    cv2.fillPoly(hole, [np.round(poly).astype(np.int32)], 255)
    ell_c = (int(round(cx)), int(round(y_up + total / 2)))
    ell_ax = (max(int(0.30 * w), 2), max(int(total / 2), 1))
    cv2.ellipse(hole, ell_c, ell_ax, 0, 0, 360, 255, -1)
    hole_f = cv2.GaussianBlur(hole.astype(np.float32) / 255, (0, 0), max(0.8, 0.03 * w))

    # dark mouth with a warmer tongue toward the bottom
    inside = np.zeros_like(warped, np.float32)
    inside[:] = (34, 22, 38)
    tongue = np.exp(-(((xx - ell_c[0]) / (0.25 * w)) ** 2 + ((yy - (ell_c[1] + 0.35 * ell_ax[1])) / (0.35 * ell_ax[1] + 1)) ** 2))
    inside = inside * (1 - 0.6 * tongue[..., None]) + np.array([70, 70, 150], np.float32) * (0.6 * tongue[..., None])
    # a thin dark rim so it reads as an inked shape
    rim = cv2.GaussianBlur(cv2.morphologyEx(hole, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)).astype(np.float32) / 255, (3, 3), 0)
    out = warped.astype(np.float32) * (1 - hole_f[..., None]) + inside * hole_f[..., None]
    out = out * (1 - 0.6 * rim[..., None]) + np.array([30, 22, 26], np.float32) * (0.6 * rim[..., None])
    return np.clip(out, 0, 255).astype(np.uint8), np.maximum(wmask, hole_f * (mask > 0.5))


def eyes_hidden(photo_crop, L):
    """True when both eye areas are very dark and flat, as behind sunglasses."""
    gray = cv2.cvtColor(photo_crop, cv2.COLOR_BGR2GRAY)
    dark = 0
    for eye in EYES.values():
        m = np.zeros(gray.shape, np.uint8)
        cv2.fillPoly(m, [np.round(L[eye["ring"]]).astype(np.int32)], 255)
        px = gray[m > 0]
        if len(px) and px.mean() < 55 and px.std() < 25:
            dark += 1
    return dark == 2


def blink_frame(cart, L):
    out = cart.astype(np.float32)
    for eye in EYES.values():
        ring = L[eye["ring"]]
        up = L[eye["upper"]]
        lo = L[eye["lower"]]
        ew = float(np.linalg.norm(L[eye["upper"][0]] - L[eye["upper"][-1]]))
        eh = max(float(lo[:, 1].mean() - up[:, 1].mean()), 1.0)
        # area to cover: the eye ring, grown a little
        cover = np.zeros((SIZE, SIZE), np.uint8)
        cv2.fillPoly(cover, [np.round(ring).astype(np.int32)], 255)
        grow = max(3, int(0.18 * ew))
        cover = cv2.dilate(cover, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (grow, grow)))
        cover_f = cv2.GaussianBlur(cover.astype(np.float32) / 255, (0, 0), max(1.0, 0.06 * ew))

        # skin colour from a thin band just above the upper lid (below the brow)
        band = np.zeros((SIZE, SIZE), np.uint8)
        off = 0.22 * ew
        top = up.copy(); top[:, 1] -= off
        bot = up.copy(); bot[:, 1] -= off * 0.45
        cv2.fillPoly(band, [np.round(np.vstack([top, bot[::-1]])).astype(np.int32)], 255)
        band &= ~cover
        px = cart[band > 0]
        skin = np.median(px, axis=0).astype(np.float32) if len(px) else cart[cover > 0].mean(axis=0)
        # a slightly darker lid toward the lash line
        yy = np.arange(SIZE, dtype=np.float32)[:, None, None]
        y_mid = float((up[:, 1].mean() + lo[:, 1].mean()) / 2)
        shade = 1 - 0.12 * np.clip((yy - (y_mid - eh)) / (2 * eh), 0, 1)
        fill = skin[None, None, :] * shade
        out = out * (1 - cover_f[..., None]) + fill * cover_f[..., None]

        # the closed lid line: a gentle downward curve between the corners, near the lower lid
        lid = (0.35 * up + 0.65 * lo)
        lid[0], lid[-1] = up[0], up[-1]
        line = np.zeros((SIZE, SIZE), np.uint8)
        cv2.polylines(line, [np.round(lid).astype(np.int32)], False, 255, max(1, int(round(0.06 * ew))), cv2.LINE_AA)
        line_f = cv2.GaussianBlur(line.astype(np.float32) / 255, (3, 3), 0)
        out = out * (1 - 0.85 * line_f[..., None]) + np.array([38, 30, 32], np.float32) * (0.85 * line_f[..., None])
    return np.clip(out, 0, 255).astype(np.uint8)


# ---------- main ----------

def main(keys):
    lm_opts = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=model("face_landmarker.task")),
                                           num_faces=1, min_face_detection_confidence=0.3,
                                           min_face_presence_confidence=0.3)
    seg_opts = vision.ImageSegmenterOptions(base_options=BaseOptions(model_asset_path=model("selfie_segmenter.tflite")),
                                            output_confidence_masks=True)
    OUT.mkdir(parents=True, exist_ok=True)
    made = []
    with vision.FaceLandmarker.create_from_options(lm_opts) as landmarker, \
            vision.ImageSegmenter.create_from_options(seg_opts) as segmenter:
        for key in keys:
            photo = find_photo(key)
            if photo is None:
                print(f"{key}: no photo in photos/, skipped")
                continue
            im = load_photo(photo)
            if im is None:
                print(f"{key}: could not read {photo.name}, skipped")
                continue

            L = landmarks(landmarker, im)
            if L is not None:
                x0, y0 = L.min(axis=0)
                x1, y1 = L.max(axis=0)
                cx, cy, fw = (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0
            else:
                box = haar_box(im)
                if box is None:
                    print(f"WARNING {key}: no face found by MediaPipe or OpenCV, skipped")
                    continue
                x, y, w, h = box
                cx, cy, fw = x + w / 2, y + h * 0.55, w * 0.95
                print(f"WARNING {key}: MediaPipe found no face landmarks; base frame from an OpenCV face box, "
                      f"open/mid/blink skipped (the room falls back to the base frame)")

            crop, valid, M = crop_square(im, cx, cy, fw)
            cart = cartoon(crop)
            mask = person_mask(segmenter, crop, valid)
            colour = seat_colour(key)

            frames = {"base": compose(cart, mask, colour)}
            if L is not None:
                Lc = to_crop(L, M)
                w, gap = mouth_gap(Lc)
                # a smiling photo already has some opening; still move the jaw a little for each shape
                open_t = max(OPEN_FRAC * w, gap + 0.12 * w)
                mid_t = max(open_t / 2, gap + 0.06 * w)
                for shape, total in (("open", open_t), ("mid", mid_t)):
                    c2, m2 = mouth_frame(cart, mask, Lc, total)
                    frames[shape] = compose(c2, m2, colour)
                if eyes_hidden(crop, Lc):
                    print(f"WARNING {key}: eyes look hidden (dark glasses); blink frame skipped")
                else:
                    frames["blink"] = compose(blink_frame(cart, Lc), mask, colour)

            for shape, img in frames.items():
                p = OUT / f"{key}-{shape}.png"
                cv2.imwrite(str(p), img)
                made.append(p)
            print(f"{key}: {', '.join(frames)}")
    print(f"\n{len(made)} frames written to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    args = [a.lower() for a in sys.argv[1:]]
    bad = [a for a in args if a not in SEATS]
    if bad:
        sys.exit(f"Unknown seat(s): {', '.join(bad)}. Choose from: {', '.join(SEATS)}")
    main(args or SEATS)
