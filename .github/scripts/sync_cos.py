"""把一个版本的安装包复制到腾讯云 COS，国内用户从 CDN 下载。

由 .github/workflows/sync-cn.yml 调用，可重复执行：COS 上已有、大小相同的文件会跳过。

COS 上的结构（DOWNLOAD_BASE 是绑定在这个存储桶上的 CDN 域名，比如 https://dl.example.com）：

    releases/v0.4.38/HyperList-0.4.38-macOS-arm64.dmg   每个版本一份，不会再改，CDN 可以长期缓存
    releases/v0.4.38/Xinxiang-Setup-0.4.38-x64.exe
    latest/HyperList-macOS-arm64.dmg                    最新版本的固定地址，给下载页按钮用
    latest/Xinxiang-Setup-x64.exe
    latest.json                                         最新版本的说明，给自动更新用

只有这个版本就是 GitHub 上的最新版本（releases/latest）时，才会更新 latest/ 和 latest.json，
并刷新这几个地址的 CDN 缓存。补传旧版本不会影响最新版本的地址。

需要的环境变量：
    COS_SECRET_ID / COS_SECRET_KEY   只开放这个存储桶写入和 CDN 刷新权限的子账号密钥（放在仓库 Secrets）
    COS_BUCKET                        存储桶名，带 APPID，比如 hyperlist-1250000000
    COS_REGION                        地域，比如 ap-guangzhou
    DOWNLOAD_BASE                     CDN 下载域名，比如 https://dl.example.com
    TAG                               要同步的版本；留空就同步最新版本
    GITHUB_REPOSITORY / GH_TOKEN      由 Actions 提供
"""
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

API = "https://api.github.com"
TYPES = {".dmg": "application/x-apple-diskimage", ".exe": "application/vnd.microsoft.portable-executable",
         ".zip": "application/zip"}


def need(name):
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"缺少 {name}：请在仓库 Settings → Secrets and variables → Actions 里配置。")
    return value


def github(path):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "hyperlist-sync-cn"}
    if os.environ.get("GH_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(f"{API}{path}", headers=headers), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, target, size):
    for attempt in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "hyperlist-sync-cn"})
            digest = hashlib.sha256()
            with urllib.request.urlopen(request, timeout=120) as r, open(target, "wb") as out:
                while chunk := r.read(1 << 20):
                    out.write(chunk)
                    digest.update(chunk)
            if target.stat().st_size != size:
                raise OSError(f"下载到 {target.stat().st_size} 字节，应为 {size}")
            return digest.hexdigest()
        except OSError as exc:
            print(f"  下载失败（第 {attempt + 1} 次）：{exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    sys.exit(f"下载失败：{url}")


def stable_name(name):
    """HyperList-0.4.38-macOS-arm64.dmg → HyperList-macOS-arm64.dmg"""
    return re.sub(r"-v?\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.?\d*)?(?=[-.])", "", name, count=1)


def remote_size(client, bucket, key):
    from qcloud_cos.cos_exception import CosServiceError
    try:
        return int(client.head_object(Bucket=bucket, Key=key)["Content-Length"])
    except CosServiceError as exc:
        if exc.get_status_code() == 404:
            return None
        raise


def purge(urls):
    """刷新 CDN 缓存。子账号没给 CDN 权限时只提醒，不算失败（文件已经传好了）。"""
    try:
        from tencentcloud.cdn.v20180606 import cdn_client, models
        from tencentcloud.common import credential
        client = cdn_client.CdnClient(credential.Credential(need("COS_SECRET_ID"), need("COS_SECRET_KEY")), "")
        request = models.PurgeUrlsCacheRequest()
        request.Urls = urls
        task = client.PurgeUrlsCache(request).TaskId
        print(f"已提交 CDN 刷新（任务 {task}）：", *urls, sep="\n  ")
    except Exception as exc:   # noqa: BLE001
        print(f"::warning::CDN 刷新没成功（{type(exc).__name__}: {str(exc)[:200]}）。"
              "文件已上传；最新版本的固定地址要等 CDN 缓存过期，或到 CDN 控制台手动刷新：", *urls, sep="\n  ")


def main():
    from qcloud_cos import CosConfig, CosS3Client

    repo = need("GITHUB_REPOSITORY")
    bucket, region = need("COS_BUCKET"), need("COS_REGION")
    base = need("DOWNLOAD_BASE").rstrip("/")
    tag = os.environ.get("TAG", "").strip()
    client = CosS3Client(CosConfig(Region=region, SecretId=need("COS_SECRET_ID"), SecretKey=need("COS_SECRET_KEY"),
                                   Scheme="https"))

    latest = github(f"/repos/{repo}/releases/latest")
    release = github(f"/repos/{repo}/releases/tags/{tag}") if tag else latest
    tag = release["tag_name"]
    if release.get("draft"):   # 草稿发布后会自动触发一次同步
        print(f"{tag} 还是草稿，发布后会自动同步，这次先跳过。")
        return 0
    assets = release.get("assets") or []
    if not assets:
        sys.exit(f"{tag} 还没有安装包。")
    is_latest = tag == latest["tag_name"]
    print(f"同步 {tag}（{len(assets)} 个文件）{'，这是最新版本' if is_latest else ''}", flush=True)

    files = {}
    with tempfile.TemporaryDirectory() as tmp:
        for asset in assets:
            name, size = asset["name"], int(asset["size"])
            key = f"releases/{tag}/{name}"
            sha = (asset.get("digest") or "").removeprefix("sha256:")
            if remote_size(client, bucket, key) == size:
                print(f"· {name} 已在 COS 上，跳过", flush=True)
            else:
                print(f"↓ {name}（{size / 1048576:.1f} MB）", flush=True)
                local = Path(tmp) / name
                got = download(asset["browser_download_url"], local, size)
                if sha and got != sha:
                    sys.exit(f"{name} 的 SHA-256 和 GitHub 记录的不一致，停止上传。")
                sha = got
                print(f"↑ 上传到 cos://{bucket}/{key}", flush=True)
                client.upload_file(Bucket=bucket, Key=key, LocalFilePath=str(local), PartSize=20, MAXThread=8,
                                   ContentType=TYPES.get(local.suffix.lower(), "application/octet-stream"),
                                   ContentDisposition=f'attachment; filename="{name}"',
                                   CacheControl="public, max-age=31536000, immutable")
                local.unlink()
                if remote_size(client, bucket, key) != size:
                    sys.exit(f"{name} 上传后大小不对，请重跑。")
            files[name] = {"url": f"{base}/{key}", "size": size, "sha256": sha}

        if not is_latest:
            print("不是最新版本：不改 latest/ 和 latest.json。")
            return 0

        purge_urls = []
        for name, info in files.items():
            fixed = f"latest/{stable_name(name)}"
            client.copy_object(Bucket=bucket, Key=fixed, CopySource={"Bucket": bucket, "Region": region,
                                                                      "Key": f"releases/{tag}/{name}"},
                               CopyStatus="Replaced", ContentType=TYPES.get(Path(name).suffix.lower(), "application/octet-stream"),
                               ContentDisposition=f'attachment; filename="{name}"', CacheControl="public, max-age=600")
            info["latest_url"] = f"{base}/{fixed}"
            purge_urls.append(info["latest_url"])
            print(f"→ 固定地址 {info['latest_url']}", flush=True)

        def pick(test):
            return next((info for name, info in files.items() if test(name.lower())), None)

        manifest = {
            "version": tag.lstrip("v"),
            "tag": tag,
            "published_at": release.get("published_at"),
            "page": release.get("html_url"),
            "notes": str(release.get("body") or "")[:2000],
            "mac": pick(lambda n: n.endswith(".dmg")),
            "windows": pick(lambda n: "setup" in n and n.endswith(".exe")),
            "files": files,
        }
        client.put_object(Bucket=bucket, Key="latest.json", Body=json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"),
                          ContentType="application/json; charset=utf-8", CacheControl="no-cache, max-age=0")
        purge_urls.append(f"{base}/latest.json")
        print(f"→ {base}/latest.json", flush=True)
        purge(purge_urls)
    return 0


if __name__ == "__main__":
    sys.exit(main())
