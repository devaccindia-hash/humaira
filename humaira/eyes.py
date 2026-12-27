"""Face tracking — so she can look at you AND move with you.

Publishes, several times a second, via ui_state:
  * gaze   — where your face is (normalized -1..1), so her irises follow you;
  * face   — your head pose (yaw / pitch / roll in degrees, lean), and your
             expressions (smile, brows up / down, eye blinks, jaw open, pucker,
             surprise) as 0..1 values, so her head and face can mirror yours.

Engines, best first:
  mediapipe FaceLandmarker (assets/models/face_landmarker.task): 478-point face
      mesh + 52 blendshapes + head transform — full expression mirroring;
  YuNet (assets/models/face_detection_yunet_2023mar.onnx, OpenCV ≥ 4.8/5):
      face box + 5 landmarks — position, rough head turn/tilt and smile only;
  Haar cascade (old OpenCV): position only.
Without opencv or a camera the avatar follows the mouse cursor instead. The
camera is only open while the window is; set avatar.eye_tracking: cursor to
never use it.
"""

from __future__ import annotations

import math
import threading
import time

from .config import PROJECT_ROOT

YUNET_MODEL = PROJECT_ROOT / "assets" / "models" / "face_detection_yunet_2023mar.onnx"
MESH_MODEL = PROJECT_ROOT / "assets" / "models" / "face_landmarker.task"

_thread: threading.Thread | None = None
_stop = threading.Event()
available = False   # True once the camera delivered a first frame


def start(settings) -> bool:
    """Start face tracking if possible. Returns True if the thread started."""
    global _thread
    mode = (settings.get("avatar.eye_tracking") or "auto").lower()
    if mode in ("cursor", "none", "off"):
        return False
    try:
        import cv2  # noqa: F401
    except Exception:
        if mode == "webcam":
            print("[eyes] opencv not installed — falling back to cursor tracking "
                  "(pip install opencv-python-headless)")
        return False
    if _thread is not None and _thread.is_alive():
        return True
    _stop.clear()
    _thread = threading.Thread(target=_safe_loop, args=(settings,), daemon=True, name="eyes")
    _thread.start()
    return True


def stop() -> None:
    _stop.set()


# ------------------------------------------------------------------ engines --

class _Mesh:
    """mediapipe FaceLandmarker: pose + blendshapes."""

    name = "face mesh"

    def __init__(self):
        import mediapipe as mp
        from mediapipe.tasks import python as mpt
        from mediapipe.tasks.python import vision

        self.mp, self.vision = mp, vision
        opts = vision.FaceLandmarkerOptions(
            base_options=mpt.BaseOptions(model_asset_path=str(MESH_MODEL)),
            output_face_blendshapes=True, output_facial_transformation_matrixes=True,
            running_mode=vision.RunningMode.VIDEO, num_faces=1,
        )
        self.lm = vision.FaceLandmarker.create_from_options(opts)
        self.t0 = time.time()
        self.last_ts = -1

    def detect(self, frame_bgr, W, H):
        import cv2
        import numpy as np

        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        ts = max(self.last_ts + 1, int((time.time() - self.t0) * 1000))
        self.last_ts = ts
        res = self.lm.detect_for_video(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb), ts)
        if not res.face_landmarks:
            return None
        pts = res.face_landmarks[0]
        xs = [p.x for p in pts]
        ys = [p.y for p in pts]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        width = max(xs) - min(xs)
        face = {"nx": cx * 2 - 1, "ny": cy * 2 - 1, "size": width}
        if res.facial_transformation_matrixes:
            M = np.array(res.facial_transformation_matrixes[0])
            R = M[:3, :3]
            face["pitch"] = math.degrees(math.atan2(-R[2, 1], R[2, 2]))
            face["yaw"] = math.degrees(math.asin(max(-1.0, min(1.0, float(R[2, 0])))))
            face["roll"] = math.degrees(math.atan2(-R[1, 0], R[0, 0]))
            face["tz"] = float(M[2, 3])
        if res.face_blendshapes:
            bs = {b.category_name: float(b.score) for b in res.face_blendshapes[0]}
            g = bs.get
            face.update({
                "smile": (g("mouthSmileLeft", 0) + g("mouthSmileRight", 0)) / 2,
                "frown": (g("mouthFrownLeft", 0) + g("mouthFrownRight", 0)) / 2,
                "brow_up": (g("browInnerUp", 0) + g("browOuterUpLeft", 0) + g("browOuterUpRight", 0)) / 3,
                "brow_down": (g("browDownLeft", 0) + g("browDownRight", 0)) / 2,
                "blink_l": g("eyeBlinkLeft", 0), "blink_r": g("eyeBlinkRight", 0),
                "eye_wide": (g("eyeWideLeft", 0) + g("eyeWideRight", 0)) / 2,
                "jaw_open": g("jawOpen", 0), "pucker": g("mouthPucker", 0),
                "cheek_puff": g("cheekPuff", 0),
            })
        return face


class _YuNet:
    name = "yunet"

    def __init__(self, cv2, W, H):
        self.det = cv2.FaceDetectorYN.create(str(YUNET_MODEL), "", (W, H), 0.7, 0.3, 500)

    def detect(self, frame, W, H):
        _, faces = self.det.detect(frame)
        if faces is None or not len(faces):
            return None
        f = max(faces, key=lambda f: f[2] * f[3])
        x, y, w, h = (float(v) for v in f[:4])
        face = {"nx": ((x + w / 2) / W) * 2 - 1, "ny": ((y + h / 2) / H) * 2 - 1, "size": w / W}
        if len(f) >= 14:  # landmarks: right eye, left eye, nose, right mouth, left mouth
            rex, rey, lex, ley, nx, ny, rmx, rmy, lmx, lmy = (float(v) for v in f[4:14])
            eye_dx, eye_dy = lex - rex, ley - rey
            eye_dist = math.hypot(eye_dx, eye_dy) or 1.0
            ex, ey = (rex + lex) / 2, (rey + ley) / 2
            face["roll"] = -math.degrees(math.atan2(eye_dy, eye_dx))
            face["yaw"] = max(-40.0, min(40.0, -((nx - ex) / eye_dist) * 90.0))
            mouth_y = (rmy + lmy) / 2
            face["pitch"] = max(-30.0, min(30.0, (((ny - ey) / max(1.0, mouth_y - ey)) - 0.55) * -80.0))
            face["smile"] = max(0.0, min(1.0, (math.hypot(lmx - rmx, lmy - rmy) / eye_dist - 0.62) * 3.0))
        return face


class _Haar:
    name = "haar"

    def __init__(self, cv2):
        self.cv2 = cv2
        self.det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if self.det.empty():
            raise RuntimeError("no haar cascade")

    def detect(self, frame, W, H):
        gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
        faces = self.det.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=4, minSize=(36, 36))
        if not len(faces):
            return None
        x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
        return {"nx": ((x + w / 2) / W) * 2 - 1, "ny": ((y + h / 2) / H) * 2 - 1, "size": w / W}


def _make_engine(cv2, settings, W, H):
    want = (settings.get("avatar.tracker") or "auto").lower()
    if want in ("auto", "mesh") and MESH_MODEL.exists():
        try:
            return _Mesh()
        except Exception as e:
            print(f"[eyes] face mesh unavailable ({e}); trying a simpler tracker")
    if want in ("auto", "mesh", "yunet") and hasattr(cv2, "FaceDetectorYN") and YUNET_MODEL.exists():
        try:
            return _YuNet(cv2, W, H)
        except Exception as e:
            print(f"[eyes] YuNet unavailable ({e})")
    if hasattr(cv2, "CascadeClassifier") and hasattr(cv2, "data"):
        try:
            return _Haar(cv2)
        except Exception:
            pass
    return None


# --------------------------------------------------------------------- loop --

def _safe_loop(settings) -> None:
    try:
        _loop(settings)
    except Exception as e:
        print(f"[eyes] face tracking stopped ({e}); the avatar will follow your cursor.")
        try:
            from . import ui_state

            ui_state.set_gaze(None, None, "")
            ui_state.set_face(None)
        except Exception:
            pass


def _loop(settings) -> None:
    global available
    import cv2

    from . import ui_state

    try:  # hush OpenCV's console chatter (e.g. dnn backend notes)
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
    except Exception:
        pass
    mirror = bool(settings.get("avatar.mirror", True))
    cam_index = int(settings.get("avatar.camera_index", 0))
    W, H = 320, 240
    cap = None
    for backend in (getattr(cv2, "CAP_DSHOW", None), None):
        try:
            cap = cv2.VideoCapture(cam_index, backend) if backend is not None else cv2.VideoCapture(cam_index)
            if cap.isOpened():
                break
            cap.release()
            cap = None
        except Exception:
            cap = None
    if cap is None:
        print("[eyes] no webcam found — the avatar will follow your cursor instead.")
        return
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, W)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, H)
    engine = _make_engine(cv2, settings, W, H)
    if engine is None:
        print("[eyes] no face detector available in this OpenCV build — cursor tracking instead.")
        cap.release()
        return

    fps = float(settings.get("avatar.tracker_fps", 15))
    last_seen = 0.0
    smooth = [0.0, 0.0]
    announced = False
    try:
        while not _stop.is_set() and ui_state.is_running():
            t_frame = time.time()
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.2)
                continue
            if frame.shape[1] != W or frame.shape[0] != H:
                frame = cv2.resize(frame, (W, H))
            if not announced:
                print(f"[eyes] webcam tracking active ({engine.name}) — she looks at you"
                      + (" and moves with you." if engine.name == "face mesh" else "."))
                announced = True
                available = True
            try:
                face = engine.detect(frame, W, H)
            except Exception:
                face = None
            if face is not None:
                nx, ny = face["nx"], face["ny"]
                if mirror:
                    nx = -nx
                    if "yaw" in face:
                        face["yaw"] = -face["yaw"]
                    if "roll" in face:
                        face["roll"] = -face["roll"]
                smooth[0] = smooth[0] * 0.6 + nx * 0.4
                smooth[1] = smooth[1] * 0.6 + ny * 0.4
                ui_state.set_gaze(smooth[0] * 0.9, smooth[1] * 0.6, engine.name)
                face["t"] = time.time()
                ui_state.set_face(face)
                last_seen = time.time()
            elif time.time() - last_seen > 1.5:
                ui_state.set_gaze(None, None, engine.name)  # lost you — cursor takes over
                ui_state.set_face(None)
            rest = (1.0 / fps) - (time.time() - t_frame)
            if rest > 0:
                time.sleep(rest)
    finally:
        try:
            cap.release()
        except Exception:
            pass
