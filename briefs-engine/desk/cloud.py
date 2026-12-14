"""Private storage for the briefs: Cloudflare R2 (S3-compatible), or a local
folder for testing and office-PC use.

Layout in the bucket:
    positions/latest            the evening's positions sheet (CSV or Excel), uploaded on finingale.com/briefs
    positions/meta.json         who/when/size of the last upload (written by the website)
    state/desk.sqlite           everything collected during the day
    state/EQUITY_L.csv          NSE company list cache
    reports/index.json          list of report dates, newest first
    reports/<date>/...          one PDF (+ HTML, text) per account, a zip, manifest.json
    status.json                 last collection, last report run, source health, sheet warnings
"""
from __future__ import annotations

import json
import mimetypes
import os
import re


class LocalStorage:
    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _p(self, key):
        p = os.path.normpath(os.path.join(self.root, key))
        if not p.startswith(os.path.normpath(self.root)):
            raise ValueError("bad key")
        return p

    def get(self, key: str) -> bytes | None:
        p = self._p(key)
        return open(p, "rb").read() if os.path.exists(p) else None

    def put(self, key: str, data: bytes, content_type: str | None = None) -> None:
        p = self._p(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)

    def list(self, prefix: str) -> list[str]:
        base = self._p(prefix) if prefix else self.root
        out = []
        for d, _, files in os.walk(os.path.dirname(base) if not os.path.isdir(base) else base):
            for f in files:
                k = os.path.relpath(os.path.join(d, f), self.root).replace(os.sep, "/")
                if k.startswith(prefix):
                    out.append(k)
        return sorted(out)

    def delete(self, key: str) -> None:
        p = self._p(key)
        if os.path.exists(p):
            os.remove(p)


class R2Storage:
    def __init__(self, account_id: str, key_id: str, secret: str, bucket: str):
        import boto3
        from botocore.config import Config
        self.bucket = bucket
        self.s3 = boto3.client("s3", endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
                               aws_access_key_id=key_id, aws_secret_access_key=secret, region_name="auto",
                               config=Config(retries={"max_attempts": 5, "mode": "standard"}))

    def get(self, key):
        try:
            return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except self.s3.exceptions.NoSuchKey:
            return None
        except Exception as e:
            if "NoSuchKey" in str(e) or "404" in str(e):
                return None
            raise

    def put(self, key, data, content_type=None):
        ct = content_type or mimetypes.guess_type(key)[0] or "application/octet-stream"
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=ct)

    def list(self, prefix):
        out, token = [], None
        while True:
            kw = {"Bucket": self.bucket, "Prefix": prefix}
            if token:
                kw["ContinuationToken"] = token
            r = self.s3.list_objects_v2(**kw)
            out += [o["Key"] for o in r.get("Contents", [])]
            if not r.get("IsTruncated"):
                return sorted(out)
            token = r["NextContinuationToken"]

    def delete(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=key)


R2_KEYS = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")


class MissingStorageSecrets(RuntimeError):
    """A GitHub job ran without the R2 secrets, so nothing could be saved."""


def storage_from_env():
    """R2 when its four settings are present (GitHub secrets), otherwise a local folder.

    On GitHub the local folder would vanish when the job ends, so a missing
    secret stops the job instead of letting it report a success that saved nothing."""
    e = {k: v.strip() for k, v in os.environ.items()}   # stray spaces or line breaks from copying
    if all(e.get(k) for k in R2_KEYS):
        acct = e["R2_ACCOUNT_ID"]
        if not re.fullmatch(r"[0-9a-f]{32}", acct):
            # Shape only, never the value: an Account ID is 32 characters of 0-9 and a-f.
            print(f"R2_ACCOUNT_ID does not look like an Account ID ({len(acct)} characters; "
                  "expected 32 of 0-9 and a-f). Re-enter it with nothing else in the box.")
        return R2Storage(acct, e["R2_ACCESS_KEY_ID"], e["R2_SECRET_ACCESS_KEY"], e["R2_BUCKET"])
    if e.get("GITHUB_ACTIONS") == "true":
        missing = [k for k in R2_KEYS if not e.get(k)]
        print("Missing repository secrets: " + ", ".join(missing))   # names only, never values
        raise MissingStorageSecrets(", ".join(missing))
    return LocalStorage(e.get("FININGALE_STORAGE_DIR", os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "storage")))


def get_json(st, key, default=None):
    raw = st.get(key)
    try:
        return json.loads(raw) if raw else default
    except ValueError:
        return default


def put_json(st, key, obj):
    st.put(key, json.dumps(obj, indent=1, ensure_ascii=False).encode("utf-8"), "application/json")
