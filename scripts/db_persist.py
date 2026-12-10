"""حفظ قاعدة البيانات على فرع bot-data في الريبو واسترجاعها.

GitHub Actions بيبدأ كل جوب من غير أي ملفات، فقاعدة البيانات لازم تترفع مع كل
جوب وترجع في اللي بعده. الريبو عام، فالداتابيز بتتخزن مشفرة بمفتاح مشتق من
توكن البوت (TELEGRAM_BOT_TOKEN) — المفتاح نفسه مش موجود في الريبو.

الاستخدام:
    python scripts/db_persist.py restore   # قبل تشغيل البوت
    python scripts/db_persist.py save      # كل شوية وعند الخروج
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

DB = Path(os.getenv("BOT_DB_PATH", "data/bot.db"))
BRANCH = os.getenv("BOT_DB_BRANCH", "bot-data")
REPO = os.getenv("GITHUB_REPOSITORY", "").strip()
TOKEN = os.getenv("GH_TOKEN", "").strip()
WORK = Path(os.getenv("BOT_DB_WORK", "/tmp/bot-data-repo"))
ENC_REL = "data/bot.db.enc"
HASH_FILE = Path("/tmp/bot-db-last.sha")
LOCK_FILE = Path("/tmp/bot-db-persist.lock")
KEY_ENV = "BOT_DB_KEY"

GIT_ID = ["-c", "user.name=karim-ai-bot", "-c", "user.email=bot@users.noreply.github.com"]


def log(message: str) -> None:
    print(f"[db] {message}", flush=True)


def _key() -> str:
    secret = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not secret:
        raise SystemExit("TELEGRAM_BOT_TOKEN مش موجود، مش هينفع نشفر قاعدة البيانات")
    return hashlib.sha256(("karim-ai-bot-v2:" + secret).encode()).hexdigest()


def _repo_url() -> str:
    override = os.getenv("BOT_DB_REMOTE", "").strip()
    if override:  # للتجربة المحلية على ريبو وهمي
        return override
    if not REPO:
        raise SystemExit("GITHUB_REPOSITORY مش موجود")
    if TOKEN:
        return f"https://x-access-token:{TOKEN}@github.com/{REPO}.git"
    return f"https://github.com/{REPO}.git"


def _git(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *GIT_ID, *args],
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        check=check,
    )


def _openssl(decrypt: bool, src: Path, dst: Path) -> None:
    args = ["openssl", "enc"]
    if decrypt:
        args.append("-d")
    args += ["-aes-256-cbc", "-pbkdf2", "-salt", "-pass", f"env:{KEY_ENV}", "-in", str(src), "-out", str(dst)]
    env = {**os.environ, KEY_ENV: _key()}
    subprocess.run(args, check=True, capture_output=True, env=env)


def _snapshot(dst: Path) -> None:
    """نسخة متسقة من قاعدة البيانات وهي شغالة (sqlite backup)."""
    src = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = sqlite3.connect(str(dst))
    try:
        with out:
            src.backup(out)
    finally:
        src.close()
        out.close()


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_work() -> None:
    if (WORK / ".git").exists():
        _git(["remote", "set-url", "origin", _repo_url()], cwd=WORK, check=False)
        return
    if WORK.exists():
        shutil.rmtree(WORK)
    fetched = _git(["clone", "--depth", "1", "--branch", BRANCH, _repo_url(), str(WORK)], check=False)
    if fetched.returncode == 0:
        return
    WORK.mkdir(parents=True, exist_ok=True)
    _git(["init"], cwd=WORK)
    _git(["checkout", "--orphan", BRANCH], cwd=WORK, check=False)
    _git(["remote", "add", "origin", _repo_url()], cwd=WORK)


def restore() -> int:
    if not REPO and not os.getenv("BOT_DB_REMOTE"):
        log("مفيش GITHUB_REPOSITORY — هنبدأ بقاعدة بيانات فاضية")
        return 0
    _ensure_work()
    fetched = _git(["fetch", "--depth", "1", _repo_url(), BRANCH], cwd=WORK, check=False)
    if fetched.returncode != 0:
        log("مفيش نسخة محفوظة على الفرع، هنبدأ من الأول")
        return 0
    DB.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".enc", delete=False) as tmp:
        enc_path = Path(tmp.name)
        show = subprocess.run(
            ["git", *GIT_ID, "show", f"FETCH_HEAD:{ENC_REL}"],
            cwd=str(WORK),
            stdout=tmp,
            stderr=subprocess.PIPE,
        )
    if show.returncode != 0:
        enc_path.unlink(missing_ok=True)
        log("الفرع موجود من غير ملف قاعدة بيانات")
        return 0
    try:
        _openssl(True, enc_path, DB)
        HASH_FILE.write_text(_sha(DB), encoding="utf-8")
    except subprocess.CalledProcessError as exc:
        # نسخة تالفة مش هتوقف البوت: بنبدأ بقاعدة فاضية وبنسجل السبب
        DB.unlink(missing_ok=True)
        log(f"فك التشفير فشل، هنبدأ بقاعدة بيانات فاضية: {str(exc)[:200]}")
        return 0
    finally:
        enc_path.unlink(missing_ok=True)
    log(f"رجّعنا قاعدة البيانات ({DB.stat().st_size} بايت)")
    return 0


def save() -> int:
    if not DB.exists():
        log("مفيش قاعدة بيانات لسه")
        return 0
    LOCK_FILE.touch(exist_ok=True)
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("فيه عملية حفظ شغالة، هنستنى المرة الجاية")
            return 0

        with tempfile.TemporaryDirectory() as tmp:
            snap = Path(tmp) / "snap.db"
            enc = Path(tmp) / "snap.enc"
            _snapshot(snap)
            _openssl(False, snap, enc)
            # البصمة على المحتوى نفسه مش على الملف المشفر، لأن التشفير بيغير كل مرة
            digest = _sha(snap)
            if HASH_FILE.exists() and HASH_FILE.read_text(encoding="utf-8").strip() == digest:
                log("مفيش تغيير في قاعدة البيانات")
                return 0

            _ensure_work()
            target = WORK / ENC_REL
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(enc, target)
            _git(["add", "-f", ENC_REL], cwd=WORK)
            status = _git(["status", "--porcelain"], cwd=WORK)
            if not status.stdout.strip():
                HASH_FILE.write_text(digest, encoding="utf-8")
                log("مفيش تغيير يستاهل الرفع")
                return 0
            amended = _git(["commit", "--amend", "-m", "bot database (encrypted)"], cwd=WORK, check=False)
            if amended.returncode != 0:
                _git(["commit", "-m", "bot database (encrypted)"], cwd=WORK)
            pushed = _git(["push", "--force", "origin", f"HEAD:refs/heads/{BRANCH}"], cwd=WORK, check=False)
            if pushed.returncode != 0:
                log(f"الرفع فشل: {pushed.stderr.strip()[:300]}")
                return 1
            HASH_FILE.write_text(digest, encoding="utf-8")
            log(f"اترفعت نسخة ({DB.stat().st_size} بايت)")
            return 0


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else "save"
    if action == "restore":
        return restore()
    if action == "save":
        return save()
    print("استخدم: restore أو save")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
