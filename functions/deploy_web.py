# deploy_web.py — 화면(HTML·JS·CSS·data JSON)을 NCP Object Storage에 올리기 (12/5, 작성: 미리)
#
# 왜: 네이버클라우드상은 「네이버클라우드 서버에 결과물을 업로드한 팀」에 준다. 서버 함수는 이미 NCP에 있고,
#     화면도 NCP에 올려 공개 주소를 NCP로 둔다. GitHub Pages(https://hufsiei.github.io/hufsinside/)는 백업으로 남긴다.
#
# 공개 주소(https): https://hufsinside.edge.naverncp.com/  (Global Edge 「hufsinside」 → 원본: 이 버킷, HTTP)
#   원본의 맨 위(/)는 403(index 문서 없음) — 콘솔이 외부 오리진에 …ncloudstorage.com을 받지 않아 원본을 정적 호스팅 주소로 둘 수 없었다(12/5).
#   원본 서버는 Host 헤더로 정적 호스팅을 가린다(Host가 hufsinside-web.s3-website…이면 / → index.html). 그 헤더를 보낼 수 있게 되면 맨 위도 열린다.
# [12/5] 짧은 주소 https://hufsinside.edge.naverncp.com/ : Edge 룰빌더의 URL Rewrite(/ → /index.html, 주소창은 / 그대로)로 연다.
#   버킷의 index.html은 저장소 루트 index.html(GitHub Pages용 — screens/login/으로 넘기는 페이지)이 아니라
#   screens/login/index.html에 <base href="/screens/login/">를 넣어 이 스크립트가 만든 것이다(root_index()).
#   <base> 덕분에 로그인 화면의 상대 경로(../../common/…, ../talk/, ../pwa.js, 인라인 모듈의 import)가 /screens/login/에서 연 것과 같게 풀린다.
#   로그인 뒤 이동은 /screens/talk/ 등 원래 주소로 간다. /screens/login/ 주소도 그대로 열린다.
#   NCP 「정적 웹 사이트 호스팅」 엔드포인트는 HTTP만 된다(https면 403, 12/5 NCP 가이드). https는 Global Edge가 맡는다.
#   호스팅 설정(index 문서 index.html, 오류 문서 error.html)은 --website로 넣는다(S3 PutBucketWebsite).
#   오류 문서를 루트 index.html로 두지 않는 까닭: 그 파일은 상대 주소 screens/login/으로 넘겨서 없는 주소(/screens/x)에서 열리면
#   /screens/screens/login/ … 으로 끝없이 돈다. 그래서 /screens/login/(절대 주소)로 가는 error.html을 이 스크립트가 만들어 올린다.
# 예비 주소(https, Edge 없이): https://hufsinside-web.kr.object.ncloudstorage.com/screens/login/ — 객체가 공개 읽기라 일반 객체 주소로도 열린다.
#   이 주소에서는 index 문서가 동작하지 않으므로, index.html이 있는 폴더마다 같은 내용을 「폴더/」 키로도 올린다
#   (예: screens/talk/index.html → screens/talk/ 도). 이 주소의 맨 위(/)는 403 — /screens/login/ 또는 /index.html로 들어간다.
#
# 실행(저장소 맨 위에서):
#   python -X utf8 functions/deploy_web.py --dry-run   무엇을 올릴지 보기만
#   python -X utf8 functions/deploy_web.py             바뀐 파일만 올리기(버킷의 ETag = 내 파일 MD5와 비교)
#   python -X utf8 functions/deploy_web.py --all       모두 다시 올리기
#   python -X utf8 functions/deploy_web.py --prune     저장소에서 사라진 파일을 버킷에서도 지우기
#   python -X utf8 functions/deploy_web.py --website   정적 웹 사이트 호스팅 설정 넣기(처음 한 번, 다시 해도 같음)
#   main을 받은 뒤(git pull) 올린다 — 올리는 것은 지금 폴더의 파일 그대로다.
#
# 올리는 것: index.html, error.html(만들어 올림), common/, screens/, assets/, data/*.json(맨 위만 — data/runtime 제외), screens/info/roadmap.md(getRoadmap이 읽음)
# 올리지 않는 것: functions/, tools/, docs/, .git, .env, *.py, 그 밖의 *.md(CLAUDE.md·README.md), data/*.csv
#
# 키: .env(본 저장소) → 환경변수 NCP_OS_ACCESS_KEY·NCP_OS_SECRET_KEY(paths.load_env). 값은 출력하지 않는다.
# 버킷: --bucket(기본 hufsinside-web). 서버 기록 버킷(NCP_OS_BUCKET=vcc-runtime)과 섞지 않는다 — NCP_OS_BUCKET은 읽지 않는다.
import argparse
import base64
import datetime
import hashlib
import hmac
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paths  # noqa: E402

ROOT = paths.ROOT
BUCKET = "hufsinside-web"
ENDPOINT = "https://kr.object.ncloudstorage.com"
REGION = "kr-standard"
PUBLIC = "https://hufsinside.edge.naverncp.com"
FALLBACK = f"https://{BUCKET}.kr.object.ncloudstorage.com"
ERROR_HTML = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>외대人사이드</title>
</head>
<body>
<p>찾는 화면이 없어요. <a href="/screens/login/">외대人사이드 로그인 화면으로 이동</a></p>
</body>
</html>
""".encode("utf-8")
WEBSITE_XML = (b'<?xml version="1.0" encoding="UTF-8"?>'
               b'<WebsiteConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
               b'<IndexDocument><Suffix>index.html</Suffix></IndexDocument>'
               b'<ErrorDocument><Key>error.html</Key></ErrorDocument>'
               b'</WebsiteConfiguration>')

TYPES = {
    ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
    ".json": "application/json", ".webmanifest": "application/manifest+json", ".md": "text/markdown",
    ".svg": "image/svg+xml", ".png": "image/png", ".gif": "image/gif", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".ico": "image/x-icon", ".woff2": "font/woff2", ".txt": "text/plain", "": "text/plain",
}
TEXT = ("text/", "application/json", "application/manifest+json", "image/svg+xml")
DIRS = ("common", "screens", "assets")
EXTRA_MD = ("screens/info/roadmap.md",)
SKIP_EXT = (".py", ".pyc", ".md", ".jsonl", ".csv")
SKIP_PARTS = ("__pycache__", "runtime", "node_modules")
# 화면 시연 중 바뀐 화면이 바로 보이게 — 브라우저는 늘 ETag로 다시 확인한다
CACHE = "no-cache"


def content_type(path):
    t = TYPES.get(Path(path).suffix.lower())
    if t is None:
        return None
    return t + "; charset=utf-8" if t.startswith(TEXT) else t


def root_index():
    """버킷 맨 위 index.html — 로그인 화면 + <base href="/screens/login/">(위 설명)."""
    html = (ROOT / "screens" / "login" / "index.html").read_text(encoding="utf-8")
    head = re.search(r"<head[^>]*>", html, re.I)
    if not head:
        sys.exit("멈춤: screens/login/index.html에 <head>가 없습니다")
    base = '\n<base href="/screens/login/"><!-- deploy_web.py가 넣음: 짧은 주소(/)에서도 상대 경로가 로그인 화면 기준으로 풀리게 -->'
    return (html[: head.end()] + base + html[head.end():]).encode("utf-8")


def local_files():
    """(버킷 키, 파일 경로 또는 만든 bytes) 목록. index.html이 있는 폴더는 「폴더/」 키도 함께."""
    files = [("index.html", root_index())]
    for d in DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            rel = p.relative_to(ROOT).as_posix()
            if not p.is_file() or any(s in p.parts for s in SKIP_PARTS) or p.name.startswith("."):
                continue
            if p.suffix.lower() in SKIP_EXT and rel not in EXTRA_MD:
                continue
            files.append((rel, p))
    for p in sorted((ROOT / "data").glob("*.json")):   # 맨 위만(data/runtime/ 제외)
        files.append((p.relative_to(ROOT).as_posix(), p))
    out = []
    for key, p in files:
        out.append((key, p))
        if isinstance(p, Path) and p.name == "index.html" and key != "index.html":
            out.append((key[: -len("index.html")], p))   # screens/talk/ → screens/talk/index.html과 같은 내용
    out.append(("error.html", ERROR_HTML))
    return out


def _bytes(src):
    return src if isinstance(src, bytes) else src.read_bytes()


def _ctype(key):
    return content_type(key + "index.html" if key.endswith("/") else key)   # 「폴더/」 키는 index.html과 같은 text/html


# ---------- S3 호환 요청(SigV4, path-style) — store._s3와 같은 방식, Content-Type·ACL을 서명에 넣는다 ----------
def _keys():
    paths.load_env()
    a, s = os.environ.get("NCP_OS_ACCESS_KEY", "").strip(), os.environ.get("NCP_OS_SECRET_KEY", "").strip()
    if not a or not s:
        sys.exit("멈춤: NCP_OS_ACCESS_KEY·NCP_OS_SECRET_KEY가 없습니다(.env 확인 — 값은 표시하지 않음)")
    return a, s


def _hmac(key, msg):
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def s3(creds, method, bucket, key="", body=b"", query=None, extra=None):
    host = urllib.parse.urlsplit(ENDPOINT).netloc
    path = "/" + bucket + "/" + urllib.parse.quote(key, safe="/-_.~")
    qs = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}"
                  for k, v in sorted((query or {}).items()))
    now = datetime.datetime.now(datetime.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body).hexdigest()
    headers = {"host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": amz_date}
    headers.update({k.lower(): str(v).strip() for k, v in (extra or {}).items()})
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, path, qs, "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
    scope = f"{day}/{REGION}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _hmac(("AWS4" + creds[1]).encode("utf-8"), day)
    for part in (REGION, "s3", "aws4_request"):
        k = _hmac(k, part)
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["Authorization"] = f"AWS4-HMAC-SHA256 Credential={creds[0]}/{scope}, SignedHeaders={signed}, Signature={sig}"
    del headers["host"]
    url = ENDPOINT + path + ("?" + qs if qs else "")
    for attempt in range(3):
        req = urllib.request.Request(url, data=body if method == "PUT" else None, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt < 2:
                time.sleep(0.5 * (attempt + 1))
                continue
            # 오류 XML 앞부분만(서명·키는 담기지 않는다)
            raise RuntimeError(f"{method} {key or '/'} {e.code}: {e.read()[:200].decode('utf-8', 'replace')}")
        except urllib.error.URLError as e:
            if attempt < 2:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise RuntimeError(f"연결 실패: {e.reason}")


def remote_etags(creds, bucket):
    """버킷의 {키: ETag(MD5)}. ListObjectsV2를 1000개씩."""
    out, token = {}, None
    while True:
        q = {"list-type": "2", "max-keys": "1000"}
        if token:
            q["continuation-token"] = token
        _, body = s3(creds, "GET", bucket, "", query=q)
        text = body.decode("utf-8", "replace")
        for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>(.*?)</Key>", c, re.S).group(1)
            etag = re.search(r"<ETag>(.*?)</ETag>", c, re.S).group(1).replace("&quot;", "").strip('"')
            out[_xml_unescape(key)] = etag
        token = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text, re.S)
        if "<IsTruncated>true</IsTruncated>" not in text or not token:
            return out
        token = _xml_unescape(token.group(1))


def _xml_unescape(s):
    return s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")


def main():
    ap = argparse.ArgumentParser(description="화면 정적 파일을 NCP Object Storage에 올리기")
    ap.add_argument("--bucket", default=BUCKET)
    ap.add_argument("--dry-run", action="store_true", help="올릴 목록만 보기(키가 있으면 버킷과 비교, 없으면 전체 목록)")
    ap.add_argument("--all", action="store_true", help="바뀌지 않은 파일도 다시 올리기")
    ap.add_argument("--prune", action="store_true", help="저장소에 없는 키를 버킷에서 지우기")
    ap.add_argument("--website", action="store_true", help="정적 웹 사이트 호스팅 설정 넣기(index.html · error.html)")
    a = ap.parse_args()

    if a.website and not a.dry_run:
        creds = _keys()
        md5 = base64.b64encode(hashlib.md5(WEBSITE_XML).digest()).decode()
        s3(creds, "PUT", a.bucket, "", WEBSITE_XML, query={"website": ""},
           extra={"content-type": "application/xml", "content-md5": md5})
        _, body = s3(creds, "GET", a.bucket, "", query={"website": ""})
        print("정적 웹 사이트 호스팅 설정됨: " + ", ".join(re.findall(r"<(?:Suffix|Key)>(.*?)</", body.decode("utf-8", "replace"))))

    items = local_files()
    unknown = [k for k, _ in items if _ctype(k) is None]
    if unknown:
        sys.exit("멈춤: Content-Type을 모르는 파일(TYPES에 추가): " + ", ".join(unknown[:10]))

    paths.load_env()
    have_keys = bool(os.environ.get("NCP_OS_ACCESS_KEY") and os.environ.get("NCP_OS_SECRET_KEY"))
    creds = _keys() if (have_keys or not a.dry_run) else None
    remote = remote_etags(creds, a.bucket) if creds else {}

    todo = []
    for key, p in items:
        data = _bytes(p)
        if a.all or remote.get(key) != hashlib.md5(data).hexdigest():
            todo.append((key, p, data))
    local_keys = {k for k, _ in items}
    stale = sorted(k for k in remote if k not in local_keys)

    print(f"버킷 {a.bucket}: 파일 {len(items)}개 중 올릴 것 {len(todo)}개" + ("" if creds else " (키 없음 — 버킷과 비교하지 않음)"))
    for key, p, data in todo:
        print(f"  {'(보기) ' if a.dry_run else ''}{key}  [{_ctype(key)}, {len(data):,}B]")
    if stale:
        print(f"버킷에만 있는 키 {len(stale)}개" + (" — 지웁니다" if a.prune and not a.dry_run else " (--prune으로 지움)") + ": "
              + ", ".join(stale[:20]) + (" …" if len(stale) > 20 else ""))
    if a.dry_run:
        return

    for i, (key, p, data) in enumerate(todo, 1):
        s3(creds, "PUT", a.bucket, key, data, extra={
            "content-type": _ctype(key), "cache-control": CACHE, "x-amz-acl": "public-read",
            "content-md5": base64.b64encode(hashlib.md5(data).digest()).decode()})
        if i % 20 == 0:
            print(f"  … {i}/{len(todo)}")
    if a.prune:
        for key in stale:
            s3(creds, "DELETE", a.bucket, key)
    print(f"완료: {len(todo)}개 올림" + (f", {len(stale)}개 지움" if a.prune and stale else ""))
    print(f"공개 주소: {PUBLIC}/  (예전 {PUBLIC}/screens/login/ · 예비 {FALLBACK}/screens/login/)")


if __name__ == "__main__":
    main()
