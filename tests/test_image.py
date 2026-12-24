"""What people install: the Docker images' packages, and the files a pip install brings. That an image starts is CI's to
check (.github/start_image.sh)."""
import re
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).parent.parent
MAKE_AGAIN = "make requirements.txt again: docker/requirements.in has the command"


def pinned(path: str) -> dict[str, str]:
    """{package: version} of a requirements.txt made by uv, each with its hashes."""
    text = (ROOT / path).read_text(encoding="utf-8")
    packages = {}
    for name, version, rest in re.findall(r"^([\w.-]+)==(\S+)(.*(?:\n    --hash=.*)*)", text, re.M):
        assert "--hash=sha256:" in rest, f"{path}: {name} has no hash; {MAKE_AGAIN}"
        packages[name] = version
    return packages


def test_the_image_installs_every_package_at_one_version():
    """The images install with --no-deps, so a package that isn't listed is missing, and one that is, is the one the
    tests ran with."""
    asked = dict(line.split("==") for line in (ROOT / "docker" / "requirements.in").read_text("utf-8").splitlines()
                 if re.match(r"[\w-]+==", line))
    app, whisper = pinned("docker/requirements.txt"), pinned("whisper_service/requirements.txt")
    assert len(app) > len(asked) > 15 and {name: app.get(name) for name in asked} == asked, MAKE_AGAIN
    assert {"starlette", "anyio", "scipy", "protobuf"} <= set(app)
    assert "opencv-python" not in app, f"desktop OpenCV needs X11 libraries the image hasn't; {MAKE_AGAIN}"
    assert {"fastapi", "uvicorn", "httpx", "starlette"} <= set(whisper)
    assert whisper.items() <= app.items(), "the whisper image's versions are docker/requirements.txt's"


def test_iphone_photos_are_read_by_a_libheif_with_its_security_fixes():
    """pillow-heif 1.9.0 is the first whose wheels carry libheif 1.23.7."""
    assert tuple(int(n) for n in pinned("docker/requirements.txt")["pillow-heif"].split(".")) >= (1, 9)
    assert '"pillow-heif>=1.9"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_both_images_are_built_on_the_same_base():
    """Named by its digest, so that Dependabot sees a newer one; all four lines are changed together."""
    bases = [line.split()[1] for path in ("Dockerfile", "whisper_service/Dockerfile")
             for line in (ROOT / path).read_text(encoding="utf-8").splitlines() if line.startswith("FROM ")]
    assert len(bases) == 4 and len(set(bases)) == 1
    assert re.fullmatch(r"python:3\.12-slim@sha256:[0-9a-f]{64}", bases[0])


def test_dependabot_reads_the_packages_with_the_images_python():
    """Without docker/.python-version it takes its own newest Python, and proposes nothing while a package has no
    build for that one."""
    image = re.search(r"^FROM python:([\d.]+)-slim", (ROOT / "Dockerfile").read_text(encoding="utf-8"), re.M)[1]
    assert (ROOT / "docker" / ".python-version").read_text(encoding="utf-8").strip() == image


def test_a_pip_install_brings_every_file_the_pages_ask_for():
    patterns = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "tool"]["setuptools"]["package-data"]["lineagebox"]
    package = ROOT / "lineagebox"

    def packed(path: str) -> bool:  # setuptools' * stays in one folder, unlike fnmatch's
        return any(path.count("/") == p.count("/") and fnmatch(path, p) for p in patterns)

    files = [p.relative_to(package).as_posix() for folder in ("web/static", "web/templates", "setup/static", "data")
             for p in (package / folder).rglob("*") if p.is_file()]
    assert len(files) > 50 and [f for f in files if not packed(f)] == []
