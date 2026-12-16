"""Publica apenas o EXE homologado do FIX72 no canal existente do VIZON VENDAS."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import time
import zipfile

import requests
import re


REPO = "vizonautomacao/vizon-vendas-desktop-releases"
API = "https://api.github.com/repos/" + REPO
UPLOAD = "https://uploads.github.com/repos/" + REPO + "/releases/434282035/assets"
PUBLIC = "https://github.com/" + REPO + "/releases/"
CHANNEL = PUBLIC + "latest/download/latest.json"
TAG = "v2.2.67"
RELEASE = 434282035
PRIOR_ASSET = 879703868
PRIOR_SHA = "119dc4f979406a8374ae2c1163d09bb561db63794fcae6708b2c632204326665"
EXE = "VIZON-VENDAS-Setup-2.2.74-Windows10-x86-x64.exe"
SIZE = None
SHA = None
ZIP_SHA = "44107ac49601528d0ca61c7527766bc566b51596eda47b272eedba9356c31868"
BACKUP = "latest-2.2.73-879703868.json"
STAGED = "latest-2.2.74.json"
MANIFEST = {
    "version": "2.2.74",
    "downloadUrl": PUBLIC + "download/" + TAG + "/" + EXE,
    "sha256": SHA,
    "fileName": EXE,
    "notes": "FIX72: Recebimento de vendas a prazo respeita a autorização configurada individualmente por loja.",
}
HEADERS = {"Cache-Control": "no-cache", "User-Agent": "VIZON-VENDAS/2.2.73"}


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
    ensure(manifest["version"] == "2.2.73" and manifest["sha256"].lower() == PRIOR_SHA,
           "O canal já não está na base 2.2.73 prevista.")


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
    global SIZE, SHA
    ensure(hash_file(archive) == ZIP_SHA, "O pacote de homologação diverge do GitHub Actions.")
    with zipfile.ZipFile(archive) as package:
        ensure(package.namelist().count(EXE) == 1 and package.namelist().count("SHA256.txt") == 1,
               "O instalador esperado não está no pacote.")
        SIZE = package.getinfo(EXE).file_size
        ensure(SIZE == 99067066, "Tamanho divergente do EXE validado.")
        checksum = package.read("SHA256.txt").decode("utf-8-sig").split()
        ensure(len(checksum) == 2 and checksum[1] == EXE and re.fullmatch(r"[a-f0-9]{64}", checksum[0]), "Checksum de homologação divergente.")
        SHA = checksum[0]
        ensure(SHA == "5be669e99c05e276a0c61147e59e12a161489c5ef7c63aefff31af7fbe9a61bc", "Hash divergente do EXE validado.")
        MANIFEST["sha256"] = SHA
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
    ensure(release_assets()["latest.json"]["id"] == PRIOR_ASSET, "Falha ao restaurar a 2.2.73.")
    print("Manifesto 2.2.73 restaurado.", flush=True)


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
    print(f"CANAL 2.2.74 VERIFICADO. EXE={installer['id']} MANIFESTO={new['id']}", flush=True)
    release = api("GET", "/releases/" + str(RELEASE))
    body = "# VIZON VENDAS WPF 2.2.74 — FIX72\n\nCorreção isolada da autorização de recebimento a prazo, sobre a base 2.2.73. Publicação autorizada pelo responsável em 16/12/2026.\n\n[Baixar o instalador 2.2.74](" + MANIFEST["downloadUrl"] + ")\n\n---\n\n" + (release.get("body") or "")
    api("PATCH", "/releases/" + str(RELEASE),
        json={"name": "VIZON VENDAS 2.2.74 — FIX72 (canal existente)", "body":body})
    print("PUBLICACAO_CONFIRMADA=" + json.dumps({"version":"2.2.74","sha256":SHA,"size":SIZE,"installer_id":installer["id"],"manifest_id":new["id"],"manifest_sha256":hash_file(manifest_path)}),flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["preflight"]:
        check_base()
    else:
        publish(Path(sys.argv[1]))
