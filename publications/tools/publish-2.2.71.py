"""Publica apenas o EXE homologado do FIX69 no canal existente do VIZON VENDAS."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
import zipfile

import requests


REPO = "vizonautomacao/vizon-vendas-desktop-releases"
API = "https://api.github.com/repos/" + REPO
UPLOAD = "https://uploads.github.com/repos/" + REPO + "/releases/434282035/assets"
PUBLIC = "https://github.com/" + REPO + "/releases/"
CHANNEL = PUBLIC + "latest/download/latest.json"
TAG = "v2.2.67"
RELEASE = 434282035
PRIOR_ASSET = 729790736
PRIOR_SHA = "6f9743da8824d4a32221440b817715cb479a0a74bdcc8fb37bbb2195edda1548"
EXE = "VIZON-VENDAS-Setup-2.2.71-Windows10-x86-x64.exe"
SIZE = 99056612
SHA = "58fd74b88f865e8f1088ef474e889c7ff14c1c25be4e39a7433803a739e6bd9b"
ZIP_SHA = "44eb3a71321b2be59b5804cb6001a6d0e2514e19873b6c294b4a70b79dd36b3d"
BACKUP = "latest-2.2.70-729790736.json"
STAGED = "latest-2.2.71.json"
MANIFEST = {
    "version": "2.2.71",
    "downloadUrl": PUBLIC + "download/" + TAG + "/" + EXE,
    "sha256": SHA,
    "fileName": EXE,
    "notes": "FIX69: reduz as consultas de sessão do PDV ocioso.",
}
HEADERS = {"Cache-Control": "no-cache", "User-Agent": "VIZON-VENDAS/2.2.70"}


def ensure(condition, message):
    if not condition:
        raise RuntimeError(message)


def public_json(url):
    response = requests.get(url, headers=HEADERS, timeout=(8, 20))
    response.raise_for_status()
    return response.json()


def verify_public_exe(url):
    digest = hashlib.sha256()
    size = 0
    with requests.get(url, headers=HEADERS, stream=True, timeout=(10, 60)) as response:
        response.raise_for_status()
        for block in response.iter_content(1024 * 1024):
            digest.update(block)
            size += len(block)
    ensure((size, digest.hexdigest()) == (SIZE, SHA), "Download público do EXE divergente.")
    print(f"EXE público conferido: {size} bytes, SHA-256 {SHA}", flush=True)


def verify_old(manifest):
    ensure(manifest["version"] == "2.2.70" and manifest["sha256"].lower() == PRIOR_SHA,
           "O canal já não está na base 2.2.70 prevista.")


def api(method, path, **kwargs):
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"],
               "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
               "Cache-Control": "no-cache"}
    response = requests.request(method, API + path, headers=headers, timeout=(10, 40), **kwargs)
    response.raise_for_status()
    return response.json()


def release_assets():
    release = api("GET", "/releases/latest")
    ensure(release["id"] == RELEASE and release["tag_name"] == TAG
           and not release["draft"] and not release["prerelease"], "A release ativa mudou.")
    return {a["name"]: a for a in release["assets"]}


def check_base():
    asset = release_assets()["latest.json"]
    ensure(asset["id"] == PRIOR_ASSET, "O manifesto ativo mudou.")
    verify_old(public_json(CHANNEL))


def hash_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def unpack(archive, destination):
    ensure(hash_file(archive) == ZIP_SHA, "O pacote de homologação diverge do GitHub Actions.")
    with zipfile.ZipFile(archive) as package:
        ensure(package.namelist().count(EXE) == 1 and package.getinfo(EXE).file_size == SIZE,
               "O instalador esperado não está no pacote.")
        checksum = package.read("SHA256.txt").decode("utf-8-sig").split()
        ensure(checksum == [SHA, EXE], "Checksum de homologação divergente.")
        with package.open(EXE) as source, destination.open("wb") as target:
            shutil.copyfileobj(source, target)
    ensure(hash_file(destination) == SHA, "Hash local do EXE divergente.")


def upload(path, media_type, digest):
    name = path.name
    existing = release_assets().get(name)
    if not existing:
        headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Content-Type": media_type}
        with path.open("rb") as content:
            response = requests.post(UPLOAD, headers=headers, params={"name": name}, data=content,
                                     timeout=(15, 160), allow_redirects=False)
        if response.status_code == 201:
            existing = response.json()
        elif response.status_code == 422:
            existing = release_assets().get(name)
        else:
            response.raise_for_status()
    ensure(existing and existing["state"] == "uploaded" and existing["size"] == path.stat().st_size
           and existing["digest"] == "sha256:" + digest, "Asset de mesmo nome divergente: " + name)
    return existing


def rename(asset_id, name):
    return api("PATCH", "/releases/assets/" + str(asset_id), json={"name": name})


def restore_prior(new_id):
    assets = release_assets()
    current = assets.get("latest.json", {}).get("id")
    if current == PRIOR_ASSET:
        return
    ensure(current in (None, new_id) and assets.get(BACKUP, {}).get("id") == PRIOR_ASSET,
           "O canal foi alterado por outra publicação.")
    if current == new_id:
        rename(new_id, STAGED)
    rename(PRIOR_ASSET, "latest.json")
    ensure(release_assets()["latest.json"]["id"] == PRIOR_ASSET, "Falha ao restaurar a 2.2.70.")
    print("Manifesto 2.2.70 restaurado.", flush=True)


def publish(archive):
    check_base()
    exe_path = archive.parent / EXE
    unpack(archive, exe_path)
    installer = upload(exe_path, "application/octet-stream", SHA)
    ensure(installer["browser_download_url"] == MANIFEST["downloadUrl"], "URL do EXE divergente.")
    verify_public_exe(MANIFEST["downloadUrl"])
    manifest_path = archive.parent / STAGED
    manifest_path.write_text(json.dumps(MANIFEST, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    new = upload(manifest_path, "application/json", hash_file(manifest_path))
    ensure(public_json(new["browser_download_url"]) == MANIFEST, "Manifesto preparado divergente.")
    check_base()
    try:
        rename(PRIOR_ASSET, BACKUP)
        rename(new["id"], "latest.json")
        for _ in range(42):
            try:
                if public_json(CHANNEL) == MANIFEST:
                    break
            except (requests.RequestException, ValueError):
                pass
            time.sleep(8)
        else:
            raise RuntimeError("A URL usada pelos PDVs não confirmou a nova versão.")
        verify_public_exe(public_json(CHANNEL)["downloadUrl"])
        ensure(release_assets()["latest.json"]["id"] == new["id"], "O canal mudou durante a verificação.")
    except Exception:
        restore_prior(new["id"])
        raise
    print(f"CANAL 2.2.71 VERIFICADO. EXE={installer['id']} MANIFESTO={new['id']}", flush=True)
    api("PATCH", "/releases/" + str(RELEASE),
        json={"name": "VIZON VENDAS 2.2.71 — FIX69 (canal existente)"})


if __name__ == "__main__":
    if sys.argv[1:] == ["preflight"]:
        check_base()
    else:
        publish(Path(sys.argv[1]))
