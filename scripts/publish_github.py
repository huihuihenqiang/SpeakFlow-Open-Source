#!/usr/bin/env python3
"""Publish a verified SpeakFlow source export as a new GitHub repository."""

import argparse
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
from tempfile import TemporaryDirectory


SOURCE = Path(__file__).resolve().parents[1]
MANIFEST = ".speakflow-public.json"


def read_export():
    try:
        manifest = json.loads((SOURCE / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise SystemExit("请在解压的 SpeakFlow 公开源码包中运行此脚本。") from exc
    files = manifest["files"]
    if manifest["format"] != 1 or not {"README.md", "compose.yaml", "scripts/publish_github.py"} <= files.keys():
        raise SystemExit("公开包清单不完整，请重新下载。")
    for filename, expected in files.items():
        path = PurePosixPath(filename)
        source = SOURCE.joinpath(*path.parts)
        if (path.is_absolute() or ".." in path.parts or ".git" in path.parts
                or not source.resolve().is_relative_to(SOURCE) or source.is_symlink()
                or not source.is_file() or sha256(source.read_bytes()).hexdigest() != expected):
            raise SystemExit(f"公开包内容与发布清单不一致：{filename}")
    return files


def run(*command, cwd=None, env=None, capture=False):
    result = subprocess.run(
        command, check=True, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout if capture else None


def publish(args, files):
    try:
        account = json.loads(run("gh", "api", "--hostname", "github.com", "user", capture=True))
    except (FileNotFoundError, subprocess.CalledProcessError) as exc:
        raise SystemExit("请安装 GitHub CLI 并先执行 gh auth login。") from exc
    login, account_id = account["login"], account["id"]
    repository = args.repository if "/" in args.repository else f"{login}/{args.repository}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}", repository):
        raise SystemExit("请输入有效的 GitHub 仓库名，例如 USERNAME/speakflow。")
    with TemporaryDirectory(prefix="speakflow-github-") as directory:
        root = Path(directory)
        for name in files:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((SOURCE / name).read_bytes())
        if args.license:
            template = run("gh", "api", "--hostname", "github.com", f"licenses/{args.license}",
                           "--jq", ".body", capture=True)
            license_text = template.replace("[year]", str(date.today().year)).replace("[fullname]", login)
            (root / "LICENSE").write_text(license_text, encoding="utf-8")
        # Publish only this snapshot and use the GitHub-provided no-reply identity.
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("GIT_", "GH_HOST"))}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        run("git", "init", "--initial-branch=main", "--template=", cwd=root, env=env)
        run("git", "add", "--all", cwd=root, env=env)
        run("git", "-c", f"user.name={login}", "-c", f"user.email={account_id}+{login}@users.noreply.github.com",
            "commit", "-m", "Initial public SpeakFlow release", cwd=root, env=env)
        run("git", "config", "credential.https://github.com.helper", "!gh auth git-credential", cwd=root, env=env)
        run("gh", "repo", "create", repository, "--source", ".", "--remote", "origin", "--push",
            "--public" if args.public else "--private", cwd=root, env=env)
    print(f"https://github.com/{repository}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", nargs="?", help="new GitHub repository name or OWNER/NAME")
    parser.add_argument("--public", action="store_true", help="publish as public, with the selected license")
    parser.add_argument("--license", choices=("mit",), help="select MIT for the project's own code")
    parser.add_argument("--check", action="store_true", help="verify the export without signing in or uploading")
    args = parser.parse_args()
    files = read_export()
    if args.check:
        print(f"已核对公开源码快照，共 {len(files)} 个文件。")
        return
    if not args.repository:
        parser.error("provide a new GitHub repository name")
    if args.public and not args.license:
        parser.error("choose --license mit to publish this repository as open source")
    publish(args, files)


if __name__ == "__main__":
    main()
