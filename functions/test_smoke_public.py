# test_smoke_public.py — smoke_public.py의 상대 값 검사 (작업 38 2차 G-2, Q-154)
# 실행: cd functions && python -X utf8 test_smoke_public.py
# 서버를 부르지 않는다(가짜 응답만). 대조하려고 불러오는 서버 모듈이 .env를 환경변수로 읽지만 값은 쓰지도 출력하지도 않는다.
import logging
import os
import sys

import smoke_public as sp

fails = []


def expect(name, cond):
    print(("ok   " if cond else "FAIL ") + name)
    if not cond:
        fails.append(name)


def checked(peer_refs, ids):
    sp.rows.clear()
    sp.check_peer_refs(peer_refs, ids)
    return [(who, state, note) for fn, who, state, ms, note in sp.rows if fn == sp.PEER_CHECK]


IDS = ["H0143", "H0469", "H0241", "H0745"]

# 1 고정 기본값 공식이 서버 코드와 같다 — 환경변수가 없을 때의 runtime_fns.peer_ref와 대조
import runtime_fns   # noqa: E402

saved = os.environ.pop(runtime_fns.PEER_SECRET_ENV, None)
logging.disable(logging.WARNING)   # 「VCC_PEER_SECRET 없음」 경고는 이 시험이 일부러 만든 것
try:
    expect("기본값 글자가 서버 코드와 같다", sp.PEER_FALLBACK == runtime_fns._PEER_FALLBACK)
    expect("기본값으로 만든 값이 서버 peer_ref와 같다",
           all(sp.fallback_ref(v, p) == runtime_fns.peer_ref(v, p) for v in IDS for p in IDS if v != p))
    os.environ[runtime_fns.PEER_SECRET_ENV] = "시험용-비밀-값-0123456789"
    real = runtime_fns.peer_ref("H0143", "H0469")
    expect("비밀 값이 있으면 기본값으로 만든 값과 다르다", real != sp.fallback_ref("H0143", "H0469"))
finally:
    logging.disable(logging.NOTSET)
    if saved is None:
        os.environ.pop(runtime_fns.PEER_SECRET_ENV, None)
    else:
        os.environ[runtime_fns.PEER_SECRET_ENV] = saved

# 2 판정
expect("비밀 값으로 만든 값 → 통과", checked({"H0143": [real]}, IDS) == [("H0143", "통과", "")])
out = checked({"H0143": [real, sp.fallback_ref("H0143", "H0241")]}, IDS)
expect("기본값으로 만든 값이 섞임 → 실패", len(out) == 1 and out[0][1] == "실패" and "VCC_PEER_SECRET" in out[0][2])
expect("실패 문구에 값이 없다", real not in out[0][2] and sp.fallback_ref("H0143", "H0241") not in out[0][2])
out = checked({"H0469": ["H0143"]}, IDS)
expect("학번이 그대로 나감 → 실패", out[0][1] == "실패" and "모양" in out[0][2] and "H0143" not in out[0][2])
expect("값이 아님(None) → 실패", checked({"H0469": [None]}, IDS)[0][1] == "실패")
# 남의 값: H0469가 보는 값은 H0143 기준 기본값 표에 없다 — 보는 사람 기준으로만 대조한다
expect("다른 사람 기준 기본값은 안 걸림", checked({"H0143": [sp.fallback_ref("H0469", "H0241")]}, IDS)[0][1] == "통과")
expect("볼 값이 없음 → 건너뜀 한 줄", [s for _, s, _ in checked({"H0143": [], "H0469": []}, IDS)] == ["건너뜀"])
expect("계정마다 한 줄", [w for w, _, _ in checked({"H0143": [real], "H0469": [], "H0241": [real]}, IDS)] == ["H0143", "H0241"])
expect("학생 목록을 못 읽음 → 실패", checked({"H0143": [real]}, [])[0][1] == "실패")

# 3 응답에서 값 꺼내기 — 모양이 달라도 죽지 않는다
expect("threads에서 withId", sp._values({"threads": [{"withId": "a"}, {"x": 1}, "글자"]}, "threads", "withId") == ["a", None])
expect("잠김·오류 응답 → 빈 목록", sp._values({"locked": True}, "seniors", "studentId") == []
       and sp._values({"error": "x"}, "threads", "withId") == [] and sp._values([], "threads", "withId") == [])

# 4 실제 학생 목록을 읽는다(H로 시작하는 학번만, 직원 제외)
ids = sp.student_ids()
expect("students.json 학번 1,000개", len(ids) == 1000 and all(i.startswith("H") for i in ids))

# 5 run() 전체 흐름 — 가짜 서버(post)로 로그인부터 로그아웃까지. 상대 값 줄이 표에 들어가고 실패면 종료코드 1이 되는 줄인지
def fake_server(make_ref):
    def post(base, name, payload=None, token=None):
        uid = token[2:] if token else None
        if name == "_diag":
            return {"error": "아직 서버에 없는 함수예요: _diag"}, 1
        if name == "login":
            return {"ok": True, "user": {"colreg_no": payload["id"], "token": "t-" + payload["id"]}}, 1
        if name == "getMe":
            return {"colreg_no": uid}, 1
        if name == "listNotes":
            return {"notes": [{"id": "N-1"}]}, 1
        if name == "getNote":
            return {"id": "N-1"}, 1
        if name == "getMessages":
            other = "H0469" if uid == "H0143" else "H0143"
            return {"threads": [{"threadId": "T-1", "withId": make_ref(uid, other)}] if uid in ("H0143", "H0469") else []}, 1
        if name == "recommendSeniors":
            return {"seniors": [{"studentId": make_ref(uid, "H0241")}]}, 1
        if name == "getAdminOverview" and uid and uid.startswith("H"):
            return {"error": "권한이 없어요"}, 1
        if name == "getDepartments":
            return {"departments": [{"code": "D01"}]}, 1
        return {"ok": True}, 1
    return post


def run_with(make_ref):
    sp.rows.clear()
    old_post, old_pw = sp.post, sp.passwords
    sp.post, sp.passwords = fake_server(make_ref), lambda: {"*": "x", "staff01": "x", "staff02": "x"}
    try:
        sp.run("http://가짜", False)
    finally:
        sp.post, sp.passwords = old_post, old_pw
    return list(sp.rows)


def secret_ref(viewer, peer):
    return "p" + sp.hashlib.sha256(f"다른-비밀|{viewer}|{peer}".encode()).hexdigest()[:16]


good = run_with(secret_ref)
peer = [r for r in good if r[0] == sp.PEER_CHECK]
expect("run: 비밀 값 서버 → 상대 값 줄 통과(대화 있는 계정 2개), 실패 0",
       [(r[1], r[2]) for r in peer] == [("H0143", "통과"), ("H0469", "통과")] and not [r for r in good if r[2] == "실패"])
bad = run_with(sp.fallback_ref)
peer = [r for r in bad if r[0] == sp.PEER_CHECK]
expect("run: 기본값 서버 → 상대 값 줄 실패, 다른 줄은 그대로 통과",
       [(r[1], r[2]) for r in peer] == [("H0143", "실패"), ("H0469", "실패")]
       and [r[0] for r in bad if r[2] == "실패"] == [sp.PEER_CHECK, sp.PEER_CHECK])
expect("run: 로그아웃은 상대 값 검사 뒤에도 계정 5개 모두", sum(1 for r in bad if r[0] == "logout" and r[2] == "통과") == 5)

sp.rows.clear()
print()
if fails:
    print(f"틀림 {len(fails)}건")
    sys.exit(1)
print("모두 통과")
