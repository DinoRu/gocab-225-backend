"""Vidéos des statuts et du fil : contrôle, compression pour le mobile et image fixe.

Toute vidéo est ré-encodée en MP4 H.264 / AAC, 720 px de large au plus : lisible sur tous les
téléphones (les iPhone filment en HEVC, que beaucoup d'Android ne lisent pas), légère, et sans
métadonnées (lieu de tournage…). ffmpeg vient du paquet `imageio-ffmpeg` (rien à installer).
"""
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.core.exceptions import AppException, BusinessRuleError

MAX_VIDEO_BYTES = 200 * 1024 * 1024
MAX_SECONDS = 30
_TOLERANCE = 1.0          # une vidéo « de 30 s » fait souvent 30,4 s
_TIMEOUT = 240


class VideoToolError(AppException):
    status_code = 503
    detail = "Traitement des vidéos indisponible sur le serveur (ffmpeg manquant)."


@dataclass(slots=True)
class ProcessedVideo:
    data: bytes
    poster: bytes          # image JPEG pleine taille
    duration_ms: int


def _ffmpeg() -> str:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError) as exc:
        raise VideoToolError() from exc


def _run(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [_ffmpeg(), "-hide_banner", "-nostdin", "-y", "-protocol_whitelist", "file", *args],
            capture_output=True, text=True, errors="replace", timeout=_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise BusinessRuleError("Vidéo trop longue à traiter : envoyez une version plus légère.") from exc


def _duration(path: Path) -> float | None:
    """Durée en secondes ; None si le fichier n'est pas une vidéo lisible."""
    info = _run("-i", str(path)).stderr
    m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if not m or "Video:" not in info:
        return None
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def process_video(source: Path, max_seconds: int = MAX_SECONDS) -> ProcessedVideo:
    seconds = _duration(source)
    if not seconds:
        raise BusinessRuleError("Vidéo illisible. Envoyez un fichier MP4 ou MOV.")
    if seconds > max_seconds + _TOLERANCE:
        raise BusinessRuleError(
            f"Vidéo trop longue ({round(seconds)} s) : {max_seconds} secondes maximum. Coupez-la avant de l'envoyer."
        )
    with tempfile.TemporaryDirectory() as tmp:
        out, poster = Path(tmp) / "out.mp4", Path(tmp) / "poster.jpg"
        res = _run(
            "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?", "-map_metadata", "-1",
            # 720 x 1280 au plus, sans agrandir ; dimensions paires exigées par H.264.
            "-vf", "scale=w='min(720,iw)':h='min(1280,ih)':force_original_aspect_ratio=decrease"
                   ":force_divisible_by=2,fps=30,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-maxrate", "1400k", "-bufsize", "2800k",
            "-profile:v", "main", "-c:a", "aac", "-b:a", "96k", "-ac", "2",
            "-movflags", "+faststart", str(out),
        )
        if res.returncode != 0 or not out.exists():
            raise BusinessRuleError("Cette vidéo n'a pas pu être convertie. Essayez un autre fichier MP4 ou MOV.")
        # Image fixe prise un peu après le début : la toute première est souvent noire.
        _run("-ss", f"{min(0.6, seconds / 3):.2f}", "-i", str(out), "-frames:v", "1", "-q:v", "3", str(poster))
        if not poster.exists():
            raise BusinessRuleError("Cette vidéo ne contient pas d'image exploitable.")
        final = _duration(out) or seconds
        return ProcessedVideo(data=out.read_bytes(), poster=poster.read_bytes(), duration_ms=round(final * 1000))
