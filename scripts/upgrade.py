"""In-place upgrade for the standard standalone Linux Docker deployment."""
import json
import argparse
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]


def prepare_image(version, current_id, current_ref=None):
    if version is None:
        if not (ROOT / "Dockerfile").is_file():
            raise SystemExit("请指定 Docker Hub 版本号，例如 1.3.3")
        sys.path.insert(0, str(ROOT))
        from fxwatch import __version__
        version = __version__
        image = "chirophy/fxwatch:" + version
        subprocess.run(["docker", "build", "-t", image, str(ROOT)], check=True)
    else:
        if version not in ("latest", "stable") and not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise SystemExit("请指定 latest、stable 或明确版本号，例如 1.3.3")
        image = "chirophy/fxwatch:" + version
        subprocess.run(["docker", "pull", image], check=True)
    image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    actual = docker("run", "--rm", "--network", "none", "--entrypoint", "python",
                    image_id, "-c", "import fxwatch; print(fxwatch.__version__)")
    if version in ("latest", "stable"):
        version = actual
    if actual != version or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", actual):
        raise RuntimeError("镜像内版本与指定版本不符，原服务未改动")
    if image_id == current_id and current_ref == image:
        print("已运行相同镜像 v" + version + "，无需重启。")
        return None, version
    return image_id, version


def docker(*args):
    return subprocess.check_output(["docker", *args], encoding="utf8").strip()


def inspect(name):
    return json.loads(docker("container", "inspect", name))[0]


def check(old):
    h, c = old["HostConfig"], old["Config"]
    mounts = old["Mounts"]
    if (not old["State"]["Running"] or h["AutoRemove"]
            or (c.get("Labels") or {}).get("com.docker.compose.project")
            or h["NetworkMode"] not in ("bridge", "default")
            or set(old["NetworkSettings"]["Networks"]) != {"bridge"}
            or h["RestartPolicy"]["Name"] != "unless-stopped"
            or h["PortBindings"] != {"8099/tcp": [{"HostIp": "", "HostPort": "8099"}]}
            or len(mounts) != 1 or mounts[0].get("Name") != "fxwatch-data"
            or mounts[0]["Destination"] != "/data" or not mounts[0]["RW"]
            or h.get("ReadonlyRootfs") or h.get("SecurityOpt") or h.get("CapDrop")
            or h.get("Memory") or h.get("NanoCpus") or h.get("Dns") or h.get("ExtraHosts")):
        raise RuntimeError("部署设置与标准单容器不一致，已停止。请保留原部署配置手动升级。")


def backup(old_id, folder):
    dest = folder / "data"
    docker("cp", old_id + ":/data", str(dest))
    db = dest / "fxwatch.sqlite3"
    if not db.stat().st_size or not (dest / "config.toml").stat().st_size:
        raise RuntimeError("备份文件为空")
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        if conn.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("数据库备份校验失败")
        return conn.execute("SELECT id, fetched_at FROM observations ORDER BY id DESC LIMIT 1").fetchone()


VERIFY = """
import json, sqlite3, sys, urllib.request
url = 'http://127.0.0.1:8099/'
assert json.load(urllib.request.urlopen(url+'api/summary',timeout=5))['version']==sys.argv[1]
assert ('v'+sys.argv[1]).encode() in urllib.request.urlopen(url,timeout=5).read()
row = json.loads(sys.argv[2])
if row:
    db = sqlite3.connect('file:/data/fxwatch.sqlite3?mode=ro', uri=True)
    assert db.execute('SELECT 1 FROM observations WHERE id=? AND fetched_at=?',row).fetchone()
"""


def switch(old_id, new_id, folder, version):
    saved = "fxwatch-old-" + folder.name
    try:
        docker("stop", "-t", "90", old_id)
        last = backup(old_id, folder)
        docker("rename", old_id, saved)
        docker("rename", new_id, "fxwatch")
        docker("start", new_id)
        for _ in range(60):
            state = inspect(new_id)["State"]
            if not state["Running"] or state.get("Restarting"):
                raise RuntimeError("新容器退出或重启")
            if state.get("Health", {}).get("Status") == "healthy":
                docker("exec", new_id, "python", "-E", "-c", VERIFY, version, json.dumps(last))
                print("升级成功 v" + version, "旧容器已停止并保留", saved)
                return
            time.sleep(3)
        raise RuntimeError("新容器健康检查超时")
    except (Exception, KeyboardInterrupt):
        print("升级失败，尝试恢复旧容器", old_id, "新容器", new_id, flush=True)
        docker("update", "--restart=no", new_id)
        docker("stop", "-t", "90", new_id)
        docker("rename", new_id, "fxwatch-failed-" + folder.name)
        if inspect(old_id)["Name"] != "/fxwatch":
            docker("rename", old_id, "fxwatch")
        docker("start", old_id)
        print("已重新启动旧容器，请核对看板。")
        raise


def main(target=None):
    old = inspect("fxwatch")
    check(old)
    old_id = old["Id"]
    base = json.loads(docker("image", "inspect", old["Image"]))[0]["Config"]
    for key in ("User", "Cmd", "Entrypoint", "WorkingDir"):
        if old["Config"].get(key) != base.get(key):
            raise RuntimeError("自定义启动配置，请手动升级")
    env = [s for s in old["Config"]["Env"] if s not in base["Env"]]
    if any("\n" in s or "\r" in s or "=" not in s for s in env):
        raise RuntimeError("无法安全复制环境变量")
    docker("exec", old_id, "python", "-E", "-c",
           "import os; from fxwatch.config import load; "
           "assert os.environ['FXWATCH_CONFIG']=='/data/config.toml'; "
           "assert str(load('/data/config.toml')['database'])=='/data/fxwatch.sqlite3'")
    image, version = prepare_image(target, old["Image"], old["Config"]["Image"])
    if image is None:
        return
    ref = "chirophy/fxwatch:" + (target or version)
    labels = []
    for key, value in (old["Config"].get("Labels") or {}).items():
        if key.startswith("com.centurylinklabs.watchtower."):
            labels.extend(["--label", key + "=" + value])
    folder = Path(tempfile.mkdtemp(prefix=time.strftime("fxwatch-backup-%Y%m%d-%H%M%S-"),
                                   dir=str(Path.home())))
    print("备份目录", folder, "原容器", old_id, flush=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf8") as f:
        f.write("\n".join(env))
        f.flush()
        new_id = docker("create", "--pull=never", "--name", "fxwatch-upgrading",
                        "--restart", "unless-stopped", "--stop-timeout", "90",
                        "--network", "bridge", "-p", "8099:8099", "--env-file", f.name,
                        "--mount", "type=volume,source=fxwatch-data,target=/data,volume-nocopy",
                        *labels, ref)
    if inspect(new_id)["Image"] != image:
        docker("rm", new_id)
        raise RuntimeError("镜像标签在切换前发生变化，请重试。旧服务未改动。")
    switch(old_id, new_id, folder, version)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从 Docker Hub 升级 FX Watch，复用现有数据卷")
    parser.add_argument("version", nargs="?", help="latest、stable 或明确版本号，省略时从项目源码构建")
    args = parser.parse_args()
    import fcntl
    with (Path.home() / ".fxwatch-upgrade.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main(args.version)
