# runtime_fns.py — 쓰기 저장소를 쓰는 서버 함수 (작업 51)
# 응답 모양은 docs/spec-v1.md 4장. 저장은 store.py만 거친다. AI 없음.
#
# 모든 함수 모양: 함수(me, payload) -> dict
#   me = 요청 헤더 X-Token을 sessions.resolve()로 바꾼 colreg_no (local_fn.py가 넣어 준다)
#
# 다른 작업에서 쓰라고 열어 둔 도우미:
#   add_question(me, text, ...)    — askBoo가 hold일 때 질문함에 넣기(작업 18)
#   save_my_note(me, ...)          — summarizeInterview가 내 경험노트를 저장할 때(작업 21)
#   senior_label(viewer, senior)   — recommendSeniors 카드 이름(작업 22). 쪽지창과 같은 값
# saveConsent → publish_lines: 동의 통과 문장을 noteLines에 쌓고, 후배 질문 답이면 질문 answered + 질문자 알림(작업 74).
# 노트 읽기(getNote·listNotes)와 askBoo 근거 풀은 notes.py.
# 내 경험노트(11/22): getInbox.myNotes 카드(share·filled/total·sharedLines)와 getMyNote(id) 상세는 _my_note_view 하나로 계산.
# 쪽지 규칙(11/18·11/20, spec 4장 sendMessage, 작업 85): 선배당 요청 1건 · 보낸 사람 수락 대기 3건 · 받는 선배 5건 ·
#   요청 취소(7일 재요청 금지) · 7일 자동 만료. status = waiting | accepted | declined | cancelled | expired | blocked
# 쪽지 신고·차단(11/23, reportThread): 신고는 threadReports.json에 남고, 차단하면 그 두 사람 사이 대화는 양쪽 다 더 못 보낸다.
#   상대에게 알리지 않는다. 차단 풀기는 P1.
# 선배 추천 열림(11/22, demand.py): 경험 나눔(답변 3 + 1문장 공유) 또는 수요 제공(궁금한 것 정리하기) 전에는
#   recommendSeniors·previewNickname·sendMessage(새 요청)가 {locked} / reason "잠김"으로 막는다. 받은 선배의 답장은 막지 않는다.
# recommendSeniors(작업 85): 점수는 score.py(원우), 목록 보관·더 보기·재계산은 여기(spec 4장 인원 규칙).
# [11/26 작업 38 D-1] 응답의 상대 학번(withId·studentId)은 peer_ref 불투명 값, 입력 to는 resolve_peer로 푼다.
import hashlib
import hmac
import json
import logging
import os
import random
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import demand
import limits
import notes
import score
import store
from ai import load_prompt
from msg_check import MESSAGES, check_message, check_public_text

log = logging.getLogger("vcc")
KST = timezone(timedelta(hours=9))
DATA = Path(__file__).resolve().parent.parent / "data"

WAIT_LIMIT = 3               # 보낸 사람의 수락 대기 요청 한도
RECEIVE_LIMIT = score.REQUEST_LIMIT   # 받는 선배의 수락 대기 요청 한도(5) — score.py의 requestsFull과 같은 값
EXPIRE_DAYS = 7              # 보낸 뒤 이 기간 안에 답이 없으면 expired
COOLDOWN_DAYS = 7            # 취소한 선배에게 다시 요청하지 못하는 기간
PAGE, MAX_SHOWN = 3, 9       # 닮은선배: 처음 3명, 더 보기마다 3명, 한 번에 보이는 목록 최대 9명
EXPIRED_ALERT = "선배가 아직 못 봤어요. 다른 선배에게 보내 볼까요?"
REQUEST_ALERT = "쪽지 요청이 왔어요"
BLOCKED_MESSAGE = "더 이어 갈 수 없는 대화예요"
REASON_MAX = 100             # 신고 사유 글자 수 상한(화면은 고르기 + 기타)

ADJECTIVES = ["용감한", "조용한", "느긋한", "다정한", "씩씩한", "궁금한", "반짝이는", "부지런한",
              "차분한", "명랑한", "수줍은", "든든한", "포근한", "재빠른", "꼼꼼한", "따뜻한"]
ANIMALS = ["수달", "고래", "다람쥐", "펭귄", "여우", "부엉이", "판다", "고슴도치",
           "해달", "토끼", "거북이", "사슴", "참새", "돌고래", "너구리", "알파카"]


def now():
    return datetime.now(KST).isoformat(timespec="seconds")


# ---------- 학생 정보 (원우의 data/students.json, 없으면 빈 값으로 동작) ----------
_students = None


def student(colreg_no):
    global _students
    if _students is None:
        try:
            rows = json.loads((DATA / "students.json").read_text(encoding="utf-8"))
            _students = {r.get("colreg_no"): r for r in rows if isinstance(r, dict)}
        except (OSError, ValueError):
            _students = {}
    return _students.get(colreg_no, {})


# ---------- 이름 규칙 (spec 0장) ----------
def senior_label(viewer, senior):
    """보는 사람 기준 '독일어과 선배 A'. 처음 만난 순서대로 A, B, C… 한 번 정하면 그대로."""
    with store.lock():
        table = store.load("nicknames", {})
        mine = table.setdefault(viewer, {})
        if senior not in mine:
            mine[senior] = _letter(len(mine))
            store.save("nicknames")
        dept = student(senior).get("crs_nm", "")
        return f"{dept} 선배 {mine[senior]}".strip()


# ---------- [11/26 작업 38 D-1] 상대 학번 대신 불투명 값 ----------
# getMessages.withId·recommendSeniors.studentId는 학번이 아니라 peer_ref(보는 사람, 상대) — 같은 두 사람이면 늘 같은 값이고,
# 보는 사람마다 다르다(남의 값으로는 다른 사람을 가리킬 수 없다). 화면이 sendMessage·previewNickname의 to로 돌려주면
# resolve_peer가 학번으로 푼다. 학번·엉터리 값은 풀리지 않는다(= 받는 사람 없음). 비밀은 VCC_PEER_SECRET(.env·NCP 파라미터).
PEER_SECRET_ENV = "VCC_PEER_SECRET"
_PEER_FALLBACK = "vcc-peer-ref-fallback"   # 파라미터가 없을 때만(경고). 값이 바뀌면 화면이 들고 있던 값은 새로 받으면 된다
_peer_maps = {}                            # (비밀, 보는 사람) -> {불투명 값: 학번}
_peer_warned = []


def _peer_secret():
    s = os.environ.get(PEER_SECRET_ENV, "").strip()
    if not s:
        if not _peer_warned:
            log.warning("%s 없음 — 고정 기본값으로 상대 값을 만든다", PEER_SECRET_ENV)
            _peer_warned.append(1)
        s = _PEER_FALLBACK
    return s


def peer_ref(viewer, peer):
    """보는 사람(viewer)에게 보여 줄 상대(peer)의 불투명 값 'p' + 16자리 hex."""
    mac = hmac.new(_peer_secret().encode(), f"{viewer}|{peer}".encode(), hashlib.sha256)
    return "p" + mac.hexdigest()[:16]


def resolve_peer(viewer, ref):
    """peer_ref의 반대. 이 사람에게 나간 값이 아니면 None."""
    if not isinstance(ref, str) or len(ref) != 17 or not ref.startswith("p"):
        return None
    key = (_peer_secret(), viewer)
    table = _peer_maps.setdefault(key, {})
    if ref not in table:
        student("")                                      # students.json 읽어 두기
        with store.lock():
            people = set(_students) | {x for t in _threads().values() for x in (t["asker"], t["senior"])}
        table.update({peer_ref(viewer, h): h for h in people if h})
    return table.get(ref)


def _letter(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _new_animal_name(senior):
    """같은 선배가 받은 다른 대화와 겹치지 않는 '형용사 + 동물'."""
    used = {t["askerNickname"] for t in store.load("messages", {}).values() if t["senior"] == senior}
    used |= {v for (s, _), v in _pending_names().items() if s == senior}
    choices = [f"{a} {b}" for a in ADJECTIVES for b in ANIMALS if f"{a} {b}" not in used]
    return random.choice(choices)


def _pending_names():
    raw = store.load("pendingNicknames", {})     # "선배|보낸사람" -> 미리 정한 이름
    return {tuple(k.split("|")): v for k, v in raw.items()}


def _find_thread(asker, senior):
    for tid, t in _threads().items():
        if t["asker"] == asker and t["senior"] == senior:
            return tid, t
    return None, None


def _threads():
    """messages.json. 11/20 이전 기록의 status "requested"는 "waiting"으로 읽는다."""
    threads = store.load("messages", {})
    for t in threads.values():
        if t.get("status") == "requested":
            t["status"] = "waiting"
        t.setdefault("requestedAt", t.get("createdAt"))
    return threads


def _days_since(iso):
    try:
        return (datetime.fromisoformat(now()) - datetime.fromisoformat(iso)).total_seconds() / 86400
    except (TypeError, ValueError):
        return 0


def _retry_at(t):
    """취소한 요청을 다시 보낼 수 있는 시각(ISO KST, 취소 + 7일). 이미 보낼 수 있거나 취소가 아니면 None (11/24)."""
    if t.get("status") != "cancelled" or _days_since(t.get("cancelledAt")) >= COOLDOWN_DAYS:
        return None
    try:
        at = datetime.fromisoformat(t["cancelledAt"]) + timedelta(days=COOLDOWN_DAYS)
    except (KeyError, TypeError, ValueError):
        return None
    return at.astimezone(KST).isoformat(timespec="seconds")


def _expire_old():
    """보낸 뒤 7일 동안 답이 없는 요청을 expired로(스케줄러 없이 호출할 때 판정, spec 4장)."""
    changed = False
    for tid, t in _threads().items():
        if t["status"] == "waiting" and _days_since(t["requestedAt"]) >= EXPIRE_DAYS:
            t.update(status="expired", expiredAt=now())
            _drop_request_alert(t["senior"], tid)
            _alert(t["asker"], EXPIRED_ALERT, threadId=tid)
            changed = True
    if changed:
        store.save("messages")


def _waiting(asker=None, senior=None):
    return sum(1 for t in _threads().values() if t["status"] == "waiting"
               and (asker is None or t["asker"] == asker) and (senior is None or t["senior"] == senior))


def _limit_error(me, to):
    if _waiting(asker=me) >= WAIT_LIMIT:
        return {"ok": False, "reason": "한도",
                "message": "답을 기다리는 쪽지가 3건이에요. 기다리는 요청을 취소하거나 선배가 답하면 더 보낼 수 있어요."}
    if _waiting(senior=to) >= RECEIVE_LIMIT:
        return {"ok": False, "reason": "선배한도",
                "message": "지금은 이 선배에게 요청이 많아요. 질문함에 남기면 선배 인터뷰 때 함께 물어볼게요."}
    return None


def _drop_request_alert(senior, tid):
    """취소·만료된 요청은 선배 화면에서 조용히 사라진다(알림도 지운다)."""
    alerts = store.load("alerts", {})
    mine = alerts.get(senior, [])
    kept = [a for a in mine if not (a.get("threadId") == tid and a.get("text") == REQUEST_ALERT)]
    if len(kept) != len(mine):
        alerts[senior] = kept
        store.save("alerts")


def _alert(to, text, **extra):
    alerts = store.load("alerts", {})
    alerts.setdefault(to, []).append({"text": text, "at": now(), **extra})
    store.save("alerts")


# ---------- 쪽지 ----------
_slander_cache = {}
SLANDER_CACHE_SEC = 300


def _call_ai(*args, **kw):
    """callAI 한 곳(시험이 바꿔 끼운다). ai.py는 쓸 때 불러온다."""
    from ai import callAI
    return callAI(*args, **kw)


def _slander_by_ai(me, text):
    """비방 판정(HCX, callAI("쪽지검사")). 비방이면 True. 한도 초과·호출 실패·형식 오류는 False(통과) —
    쪽지가 AI 장애로 막히지 않게 하고, 기록만 남긴다. 로그인 없는 호출(me 없음)은 한도를 셀 수 없어 부르지 않는다.
    한도(limits.py 분당 10·일 100)는 AI를 실제로 부를 때만 센다. 쪽지 원문 마스킹은 callAI 입구(mask.py)."""
    if not me:
        return False
    # 화면이 보내기 전 checkMessage를 부르고 이어서 sendMessage를 부른다 — 같은 글은 5분 안에 다시 부르지 않는다
    key, t0 = (me, text), time.time()
    hit = _slander_cache.get(key)
    if hit and t0 - hit[0] < SLANDER_CACHE_SEC:
        return hit[1]
    if limits.check(me):
        log.warning("쪽지검사 건너뜀: 호출 한도")
        return False
    system, shots = load_prompt("쪽지검사")
    out = _call_ai("쪽지검사", shots + [{"role": "user", "content": f"쪽지: {text}\n출력:"}], system)
    j = out.get("json") if out.get("ok") else None
    if not isinstance(j, dict) or not isinstance(j.get("ok"), bool):
        log.warning("쪽지검사 통과로 봄: %s", out.get("error") or "형식 오류")
        return False
    if len(_slander_cache) > 500:
        _slander_cache.clear()
    _slander_cache[key] = (t0, j["ok"] is False)
    return j["ok"] is False


def checkMessage(me, p):
    """학번·연락처·금지어는 코드 규칙(msg_check.py, 작업 27)이 막는다. 메일은 허용.
    이 규칙을 통과한 쪽지에만 비방 AI 판정(callAI("쪽지검사"), HCX)이 이어진다."""
    text = p.get("text", "")
    r = check_message(text)
    if r["ok"] and _slander_by_ai(me, text):
        return {"ok": False, "reason": "비방", "message": MESSAGES["비방"]}
    return r


def previewNickname(me, p):
    to = resolve_peer(me, p.get("to"))       # 화면은 recommendSeniors.studentId(불투명 값)를 보낸다
    if not to:
        return {"error": "받는 선배가 없어요"}
    return _preview_nickname(me, to)


def _preview_nickname(me, to):
    with store.lock():
        _, t = _find_thread(me, to)
        if t:
            return {"myNickname": t["askerNickname"]}
        lk = demand.locked(me)
        if lk:
            return lk
        raw = store.load("pendingNicknames", {})
        key = f"{to}|{me}"
        if key not in raw:
            raw[key] = _new_animal_name(to)
            store.save("pendingNicknames")
        return {"myNickname": raw[key]}


def _request_program(me, to, note_id):
    """[11/27] 쪽지 요청의 기준 프로그램. 보낸 사람이 note_id로 받은 추천 목록에 그 선배가 있을 때만, 아니면 None."""
    if not isinstance(note_id, str) or not note_id:
        return None
    program = _program_of(note_id)
    saved = store.load("shownSeniors", {}).get(me, {}).get(notes.note_id(program))
    return program if saved and to in saved.get("ids", []) else None


def sendMessage(me, p):
    # to = studentId·withId(불투명 값). 학번·남에게 나간 값·엉터리 값은 풀리지 않아 「받는 사람 없음」
    to, text = resolve_peer(me, p.get("to")), (p.get("text") or "").strip()
    if not to or not text:
        return {"error": "받는 사람과 내용을 확인해 주세요"}
    if to == me:
        return {"error": "나에게는 쪽지를 보낼 수 없어요"}
    check = checkMessage(me, {"text": text})
    if not check["ok"]:
        return {"ok": False, **check}

    with store.lock():
        threads = _threads()
        _expire_old()
        # 받은 선배가 답하는 경우가 먼저(취소·만료된 요청은 선배 쪽에서 없는 대화), 아니면 내가 보낸 대화
        tid, t = _find_thread(to, me)
        if t and t["status"] in ("cancelled", "expired"):
            tid, t = None, None
        if t:
            if t["status"] == "waiting":
                return {"ok": False, "reason": "상태", "message": "쪽지 요청을 먼저 수락해 주세요"}
            if t["status"] == "declined":
                return {"ok": False, "reason": "상태", "message": "받지 않은 요청이에요"}
        else:
            tid, t = _find_thread(me, to)
        if t and t["status"] == "blocked":               # 누가 차단했든 그 두 사람 사이는 막힌다(11/23)
            return {"ok": False, "reason": "차단", "message": BLOCKED_MESSAGE}

        opening = t is None or t["status"] in ("cancelled", "expired")   # 새 요청·다시 요청
        if opening:
            if not recommendable(to):                    # [11/23] 추천받기를 끈 선배에게는 새 요청을 보내지 않는다
                return {"ok": False, "reason": "추천 제외", "message": OPT_OUT_MESSAGE}
        if t is None:                                   # 첫 메시지 = 쪽지 요청
            lk = demand.locked(me)
            if lk:
                return {"ok": False, "reason": "잠김", "message": lk["message"], "recommend": lk["recommend"]}
            err = _limit_error(me, to)
            if err:
                return err
            nickname = _preview_nickname(me, to)["myNickname"]
            store.load("pendingNicknames", {}).pop(f"{to}|{me}", None)
            store.save("pendingNicknames")
            tid = store.next_id("T")
            t = threads[tid] = {"asker": me, "senior": to, "askerNickname": nickname, "status": "waiting",
                                "createdAt": now(), "requestedAt": now(), "messages": [], "lastRead": {}}
            _alert(to, REQUEST_ALERT, threadId=tid)
        elif t["status"] == "declined":
            return {"ok": False, "reason": "상태", "message": "선배가 이 요청을 받지 않았어요"}
        elif t["status"] in ("cancelled", "expired"):    # 같은 선배에게 다시 요청 = 같은 대화를 다시 연다
            if t["status"] == "cancelled" and _days_since(t.get("cancelledAt")) < COOLDOWN_DAYS:
                out = {"ok": False, "reason": "취소",
                       "message": "요청을 취소한 선배에게는 7일 뒤에 다시 보낼 수 있어요."}
                retry = _retry_at(t)
                if retry:
                    out["retryAt"] = retry
                return out
            lk = demand.locked(me)
            if lk:
                return {"ok": False, "reason": "잠김", "message": lk["message"], "recommend": lk["recommend"]}
            err = _limit_error(me, to)
            if err:
                return err
            t.update(status="waiting", requestedAt=now())
            _alert(to, REQUEST_ALERT, threadId=tid)
        # waiting(내가 보낸 요청에 덧붙이기)·accepted는 그대로 이어 쓴다 — 선배 한 명당 요청 1건
        if opening:                                     # [11/27] 기준 프로그램. 못 정하면 전 값 유지(새 대화는 없음)
            program = _request_program(me, to, p.get("noteId"))
            if program:
                t["program"] = program

        at = now()
        t["messages"].append({"from": me, "text": text, "at": at})
        t["lastRead"][me] = at
        store.save("messages")
        out = {"ok": True, "threadId": tid, "at": at}
        if t["asker"] == me:
            out["myNickname"] = t["askerNickname"]
        return out


def getMessages(me, p):
    """내 대화 목록. [11/23] 목록만 볼 때(닮은선배 버튼 상태·내 쪽지 목록)는 읽음으로 바꾸지 않는다.
    payload {read: threadId}면 그 대화만 읽음으로 바꾼다(대화창을 열 때). unread는 읽음 처리 전 수."""
    read = p.get("read")
    with store.lock():
        out, changed = [], False
        threads = _threads()
        _expire_old()                                    # 만료가 생겼으면 저기서 저장한다
        for tid, t in sorted(threads.items(), key=lambda kv: kv[1]["requestedAt"], reverse=True):
            if me not in (t["asker"], t["senior"]):
                continue
            role = "asker" if t["asker"] == me else "senior"
            if role == "senior" and t["status"] in ("cancelled", "expired"):
                continue                                 # 선배 목록에서는 조용히 사라진다
            other = t["senior"] if role == "asker" else t["asker"]
            last = t["lastRead"].get(me, "")
            item = {
                "threadId": tid, "role": role, "withId": peer_ref(me, other),   # 학번 아님(작업 38 D-1)
                "nickname": senior_label(me, other) if role == "asker" else t["askerNickname"],
                "status": t["status"], "requestedAt": t["requestedAt"],
                "program": t.get("program"),             # [11/27] 요청의 기준 프로그램(옛 대화는 None)
                "accepted": t["status"] == "accepted",   # 옛 필드(화면 호환). 새 화면은 status를 쓴다
                "unread": sum(1 for m in t["messages"] if m["from"] != me and m["at"] > last),
                "messages": [{"from": "me" if m["from"] == me else "them", "text": m["text"], "at": m["at"]}
                             for m in t["messages"]],
            }
            if role == "asker":
                item["myNickname"] = t["askerNickname"]
            else:
                item["askerInfo"] = _asker_info(t["asker"])
            if t["status"] == "declined":
                item["declined"] = True
            retry = _retry_at(t) if role == "asker" else None
            if retry:                                    # [11/24] 취소한 요청: 다시 보낼 수 있는 시각
                item["retryAt"] = retry
            if t["status"] == "blocked":
                item["blockedByMe"] = t.get("blockedBy") == me
            if read and tid == read:
                t["lastRead"][me] = now()
                changed = True
            out.append(item)
        if changed:   # [11/25] 읽음 표시가 생겼을 때만 저장. 목록만 보는 호출(몇 초마다)은 쓰지 않는다 — 컨테이너가 여럿일 때
            store.save("messages")   # 늦게 끝난 읽기 요청이 다른 요청의 답장을 덮어쓰지 않게(작업 58, store.py 맨 위)
        return {"threads": out, "waitingCount": _waiting(asker=me), "waitingLimit": WAIT_LIMIT}


def _asker_info(asker):
    """선배에게 보여 줄 보낸 사람 정보: 학년 + 관심(「교환학생·독일」, 최대 2) + 시기(수요 인터뷰에서 고른 것).
    학과·상황 답변 원문은 넣지 않는다(11/22, demand.py)."""
    info = {"학년": student(asker).get("regst_grad"), "관심": demand.interest_labels(asker)}
    when = demand.latest_when(asker)
    if when:
        info["시기"] = when
    return info


def respondRequest(me, p):
    """선배의 수락·거절 {threadId, accept} 또는 보낸 사람의 요청 취소 {threadId, cancel: true}."""
    tid = p.get("threadId")
    with store.lock():
        _expire_old()
        t = _threads().get(tid)
        if p.get("cancel"):
            if not t or t["asker"] != me:
                return {"error": "볼 수 없는 기록이에요"}
            if t["status"] != "waiting":
                return {"ok": False, "reason": "상태", "status": t["status"]}
            t.update(status="cancelled", cancelledAt=now())
            store.save("messages")
            _drop_request_alert(t["senior"], tid)        # 선배에게 알리지 않는다
            return {"ok": True, "status": "cancelled", "retryAt": _retry_at(t)}
        if not t or t["senior"] != me or t["status"] in ("cancelled", "expired"):
            return {"error": "볼 수 없는 기록이에요"}
        if t["status"] != "waiting":
            return {"ok": False, "reason": "상태", "status": t["status"]}
        accept = bool(p.get("accept"))
        t["status"] = "accepted" if accept else "declined"
        store.save("messages")
        label = senior_label(t["asker"], me)
        _alert(t["asker"], f"쪽지 요청이 수락됐어요 · {label}" if accept else f"이번 쪽지 요청은 연결되지 않았어요 · {label}",
               threadId=tid)
        return {"ok": True, "status": t["status"], "accepted": accept}


def reportThread(me, p):
    """쪽지 대화 신고·차단 {threadId, reason?, block?} (11/23, 작업 28 ⋮ 메뉴).
    reason이 있으면 신고 기록(threadReports.json), block이면 status blocked — 양쪽 모두 더 보낼 수 없다.
    상대에게 알리지 않는다. 대화의 asker·senior만 부를 수 있다(선배 목록에서 사라진 취소·만료 요청은 선배가 못 부름)."""
    tid = p.get("threadId")
    reason = str(p.get("reason") or "").strip()[:REASON_MAX]
    block = bool(p.get("block"))
    if not reason and not block:
        return {"error": "신고 사유를 골라 주세요"}
    with store.lock():
        _expire_old()
        t = _threads().get(tid)
        if not t or me not in (t["asker"], t["senior"]) or                 (me == t["senior"] and t["status"] in ("cancelled", "expired")):
            return {"error": "볼 수 없는 기록이에요"}
        if reason:
            store.load("threadReports", []).append({
                "threadId": tid, "by": me, "role": "asker" if t["asker"] == me else "senior",
                "reason": reason, "block": block, "at": now()})
            store.save("threadReports")
        if block and t["status"] != "blocked":
            if t["status"] == "waiting":
                _drop_request_alert(t["senior"], tid)
            t.update(status="blocked", blockedBy=me, blockedAt=now(), statusBeforeBlock=t["status"])
            store.save("messages")
        return {"ok": True, "reported": bool(reason), "blocked": t["status"] == "blocked", "status": t["status"]}


# ---------- 닮은선배 (spec 4장 recommendSeniors, 작업 85) ----------
def _program_of(note_id):
    """noteId → 프로그램 이름. notes.json이 생기기 전 방식(noteId = 프로그램 이름)도 받는다."""
    n = notes.NOTES.get(note_id)
    if n and n.get("program"):
        return n["program"]
    for program in notes.PROGRAMS:                  # 아직 노트가 없는 프로그램의 id(note_id 해시 규칙)
        if notes.note_id(program) == note_id:
            return program
    return note_id


def note_version(nid):
    return store.load("noteVersions", {}).get(nid, 0)


# ---------- [11/23] 닮은선배 추천받기 끄기 ----------
# 경험자는 기본으로 추천 후보다. 선배가 끄면 recommendSeniors 후보와 새 쪽지 요청에서 빠진다.
# 이미 수락한 대화는 그대로 이어진다. 귀국보고서·후기 문장은 해봤노트 근거로 계속 쓰인다(학교 제출 자료, 쪽지와는 다른 동의).
OPT_OUT_MESSAGE = "이 선배는 지금 쪽지 요청을 받지 않아요."


def recommendable(who):
    return who not in store.load("recommendOptOut", {})


def setRecommendable(me, p):
    on = p.get("on")
    if not isinstance(on, bool):
        return {"error": "켜기·끄기를 골라 주세요"}
    with store.lock():
        off = store.load("recommendOptOut", {})
        if on:
            off.pop(me, None)
        else:
            off.setdefault(me, {"at": now()})
        store.save("recommendOptOut")
    return {"ok": True, "recommendable": on}


def recommendSeniors(me, p):
    """처음 3명, more면 3명씩 더해 최대 9명. 목록은 shownSeniors.json에 노트 버전과 함께 보관하고
    노트 버전이 바뀌었을 때(saveConsent)만 다시 계산한다. 학기·프로필 변경 재계산은 P1(아직 없음)."""
    note_id = p.get("noteId")
    if not note_id:
        return {"error": "노트를 골라 주세요"}
    lk = demand.locked(me)          # 경험 나눔·수요 제공 전에는 잠김(11/22)
    if lk:
        return lk
    program = _program_of(note_id)
    nid = notes.note_id(program)
    with store.lock():
        _expire_old()
        waiting, retry = {}, {}
        for t in _threads().values():
            if t["status"] == "waiting":
                waiting[t["senior"]] = waiting.get(t["senior"], 0) + 1
            elif t["asker"] == me and _retry_at(t):        # [11/24] 내가 취소한 선배: 다시 보낼 수 있는 시각
                retry[t["senior"]] = _retry_at(t)
        ranked = [r for r in score.rank_seniors(me, program, waiting=waiting)
                  if recommendable(r["studentId"])]          # [11/23] 추천받기를 끈 선배는 후보에서 뺀다
        by_id = {r["studentId"]: r for r in ranked}
        cap = min(MAX_SHOWN, len(ranked))

        shown = store.load("shownSeniors", {})
        saved = shown.setdefault(me, {}).get(nid)
        version = note_version(nid)
        new_count = 0
        if saved is None:
            ids = [r["studentId"] for r in ranked[:PAGE]]
        elif saved.get("version") != version:            # 새 경험이 공유됨 → 같은 크기로 다시 계산
            size = max(PAGE, len(saved["ids"]))
            ids = [r["studentId"] for r in ranked[:size]]
            new_count = len(set(ids) - set(saved["ids"]))
        else:                                            # 저장된 목록 그대로(사라진 후보만 뺀다)
            ids = [h for h in saved["ids"] if h in by_id]
        if p.get("more"):
            rest = [r["studentId"] for r in ranked if r["studentId"] not in ids]
            ids += rest[:max(0, min(PAGE, cap - len(ids)))]
        ids = ids[:MAX_SHOWN]
        if saved is None or saved.get("ids") != ids or saved.get("version") != version:
            shown[me][nid] = {"ids": ids, "version": version, "at": now()}
            store.save("shownSeniors")   # [11/25] 목록이 그대로면 저장하지 않는다(읽기 요청이 다른 기록을 덮어쓰지 않게)

        seniors = [{"studentId": peer_ref(me, h), "nickname": senior_label(me, h), "score": by_id[h]["score"],
                    "requestsFull": by_id[h]["requestsFull"], "reasons": by_id[h]["reasons"],
                    **({"retryAt": retry[h]} if h in retry else {})} for h in ids]
        return {"seniors": seniors, "shown": len(seniors), "hasMore": len(ids) < cap, "newCount": new_count}


# ---------- 질문함·내 경험노트·동의·신고 ----------
def add_question(me, text, program=None, section=None, status="hold", note_id=None, candidates=None):
    """askBoo(작업 18)가 부른다. 모양은 사용 로그 질문 행과 같게(PRD 6-3) → 콘솔 집계에 합산.
    candidates: [작업 35 A1 후속, Q-109] 업체 유형으로만 잡힌 보류 질문의 후보 {"label", "programs"} —
    행에 「후보유형」「후보프로그램명」으로 남기고, 프로그램이 없는 동안 그 업체 선배 모두가 들려주기에서 받는다(question_for)."""
    with store.lock():
        qid = store.next_id("Q")
        s = student(me)
        row = {
            "id": qid, "at": now(), "colreg_no": me, "crs_nm": s.get("crs_nm"), "regst_grad": s.get("regst_grad"),
            "프로그램명": program, "칸": section, "status": status, "질문": text, "noteId": note_id,
            "운영부서코드": None,   # 작업 66에서 programs.json으로 채움
        }
        if candidates and not program and candidates.get("programs"):
            row.update({"후보유형": candidates.get("label"), "후보프로그램명": list(candidates["programs"])})
        store.load("questions", []).append(row)
        store.save("questions")
        return qid


def question_for(q, program):
    """[Q-109] 이 질문함 행이 그 프로그램 선배에게 가는 질문인가: 프로그램명이 같거나, 프로그램명이 없고 후보 업체에 들었으면.
    들려주기 후배 질문(interview.junior_questions)·답 연결(_question_row·publish_lines)이 같은 기준을 쓴다."""
    if not q or not program:
        return False
    if q.get("프로그램명"):
        return q["프로그램명"] == program
    return program in (q.get("후보프로그램명") or [])


def find_my_note(me, program):
    """[v2 작업 90] 같은 사람·같은 프로그램의 내 경험노트 (myNoteId, 기록 사본). 없으면 (None, None)."""
    with store.lock():
        for k, v in store.load("myNotes", {}).items():
            if v["owner"] == me and v["program"] == program:
                return k, json.loads(json.dumps(v))
    return None, None


def _merge_sections(old, new, order):
    """[v2 이어 쓰기] 기존 칸 문장 뒤에 새 문장을 붙인다. 칸 순서는 노트 틀(order) → 그 밖의 칸은 나온 순서.
    기존 문장(edited·aiText·identifying 등)은 그대로 둔다."""
    lines, names = {}, []
    for sec in (old or {}).get("sections", []) + (new or {}).get("sections", []):
        if sec["name"] not in lines:
            names.append(sec["name"])
            lines[sec["name"]] = []
        lines[sec["name"]] += sec.get("lines", [])
    names.sort(key=lambda n: order.index(n) if n in order else len(order))   # 안정 정렬
    return {"sections": [{"name": n, "lines": lines[n]} for n in names]}


def _drop_repeats(old_mine, old_pub, mine, pub):
    """[작업 125] 이어 쓰기에서 같은 칸에 이미 있는 문장은 새로 붙이지 않는다(11/28 실서버: 팁 칸에 같은 글 두 번).
    같음은 공개 문장 글로 본다(띄어쓰기 차이는 무시, 선배가 고친 문장은 처음 AI 문장 aiText도). 내 경험노트와 공개 초안은
    칸 안 순번으로 짝이라 함께 뺀다. 새 mine·pub을 그 자리에서 줄인다(summarizeInterview의 new 표시가 이 값을 센다).
    뺀 문장이 후배 질문의 답이었고 기존 문장에 질문이 없으면 questionId만 기존 문장으로 옮긴다(lineId·글은 그대로)."""
    def lines_of(note, name):
        return next((s.get("lines", []) for s in (note or {}).get("sections", []) if s["name"] == name), [])

    def key(text):
        return " ".join(str(text or "").split())

    for sec in pub.get("sections", []):
        name = sec["name"]
        mine_sec = next((s for s in mine.get("sections", []) if s["name"] == name), {"lines": []})
        old_m, seen = lines_of(old_mine, name), {}
        for i, ln in enumerate(lines_of(old_pub, name)):
            pair = (ln, old_m[i] if i < len(old_m) else None)
            for k in ("text", "aiText"):
                if ln.get(k):
                    seen.setdefault(key(ln[k]), pair)
        kept_pub, kept_mine = [], []
        for ln, m in zip(sec.get("lines", []), mine_sec["lines"]):
            same = seen.get(key(ln.get("text")))
            if same is None:
                seen[key(ln.get("text"))] = (ln, m)
                kept_pub.append(ln)
                kept_mine.append(m)
                continue
            if ln.get("answersQuestionId") and not same[0].get("answersQuestionId"):
                for target in same:
                    if target is not None:
                        target.update({k: ln[k] for k in ("answersQuestionId", "asked") if ln.get(k)})
        sec["lines"], mine_sec["lines"] = kept_pub, kept_mine
    for note in (mine, pub):
        note["sections"] = [s for s in note.get("sections", []) if s.get("lines")]


def save_my_note(me, program, draft_id, my_note, public_draft, answered=0, asked=None, append=False,
                 asked_depth=None):
    """summarizeInterview(작업 21)가 부른다. 같은 사람·같은 프로그램이면 같은 myNoteId를 갱신.
    answered = 이번 인터뷰의 유효 답변 수(demand.count_interview_answers) — 이어 쓰면 큰 값을 남긴다(추천 열림).
    [v2 작업 90] asked = 이번 인터뷰에서 물은 질문 글. [작업 108] asked_depth = 물은 깊이 질문 번호(interview.DEPTH_QUESTIONS)
    — interviewNext가 깊이 질문을 다시 묻지 않게 이 번호로 대조한다(문구가 바뀌어도 그대로).
    append=True면 기존 myNote·publicDraft를 지우지 않고 칸 뒤에 덧붙이고(asked·askedDepth도 합침), 아니면 통째로 바꾼다.
    덧붙일 때 같은 칸의 같은 문장은 뺀다(_drop_repeats — 받은 my_note·public_draft도 붙인 것만 남는다).
    돌려주는 값: myNoteId. 합친 결과는 find_my_note로 읽는다."""
    with store.lock():
        notes = store.load("myNotes", {})
        mid = next((k for k, v in notes.items() if v["owner"] == me and v["program"] == program), None)
        mid = mid or store.next_id("M")
        old = notes.get(mid, {})
        asked, asked_depth = list(asked or []), list(asked_depth or [])
        if append and old:
            order = notes_frame(program)
            _drop_repeats(old.get("myNote"), old.get("publicDraft"), my_note, public_draft)
            my_note = _merge_sections(old.get("myNote"), my_note, order)
            public_draft = _merge_sections(old.get("publicDraft"), public_draft, order)
            asked = list(dict.fromkeys(list(old.get("asked") or []) + asked))
            asked_depth = list(dict.fromkeys(list(old.get("askedDepth") or []) + asked_depth))
        notes[mid] = {"owner": me, "program": program, "draftId": draft_id, "myNote": my_note,
                      "publicDraft": public_draft, "share": old.get("share", "private"), "updatedAt": now(),
                      "answered": max(int(old.get("answered", 0)), int(answered)), "asked": asked,
                      "askedDepth": asked_depth}
        store.save("myNotes")
        return mid


def notes_frame(program):
    """그 프로그램의 노트 틀 칸(「후배 질문」 빼고)."""
    return notes.frame_sections(notes._kind(program))


MAX_EDIT_CHARS = 300   # [11/23] 선배가 고친 공개 문장 한 줄의 글자 수 상한(화면 consent.js와 같음)


def saveConsent(me, p):
    if not p.get("consent"):
        return {"error": "공개 동의가 필요해요"}
    draft_id = p.get("draftId")
    edits = p.get("edits") or {}
    removed = set(edits.get("removed") or [])
    # 선배가 고친 문장은 해봤노트에 실리기 전에 다시 검사한다(msg_check.check_public_text, 작업 27).
    # 걸린 문장만 공개에서 빼고(removed에 더함) 나머지는 그대로 저장한다. 내 경험노트에는 남는다.
    changed, rejected = [], []
    for ch in edits.get("changed") or []:
        text = str(ch.get("text") or "").strip()
        if not text:          # 빈 문장은 고침으로 보지 않는다(공개하지 않으려면 removed — 화면은 스위치를 끈다)
            continue
        if len(text) > MAX_EDIT_CHARS:
            removed.add(ch.get("lineId"))
            rejected.append({"lineId": ch.get("lineId"), "reason": "길이",
                             "message": f"문장이 너무 길어요. {MAX_EDIT_CHARS}자 안으로 적어 주세요."})
            continue
        r = check_public_text(text)
        if r["ok"]:
            changed.append({"lineId": ch.get("lineId"), "text": text,
                            "identifying": r["identifying"], "official": r["official"]})
        else:
            removed.add(ch.get("lineId"))
            rejected.append({"lineId": ch.get("lineId"), "reason": r["reasons"][0], "message": r["message"]})
    ready_before = demand.recommend_status(me)["ready"]
    with store.lock():
        mid, note = next(((k, v) for k, v in store.load("myNotes", {}).items()
                          if v["owner"] == me and v["draftId"] == draft_id), (None, None))
        if note is None:   # 남의 초안이거나 없는 초안(spec 2-1)
            return {"error": "볼 수 없는 기록이에요"}
        new_text = {c["lineId"]: c for c in changed}
        # [11/23] 고친 문장은 공개 초안에도 남긴다 → 「공유 범위 바꾸기」로 다시 열어도 고친 문장이 보이고,
        # 다시 공유해도 AI 원래 문장으로 돌아가지 않는다. 내 경험노트 문장(myNote)은 그대로 둔다(따로 고침).
        for sec in note.get("publicDraft", {}).get("sections", []):
            for ln in sec.get("lines", []):
                c = new_text.get(ln.get("lineId"))
                if c and c["text"] != ln.get("text"):
                    ln.setdefault("aiText", ln.get("text", ""))   # 처음 AI가 만든 문장(되돌리기·검토용)
                    ln.update(text=c["text"], edited=True, identifying=c["identifying"])
                    ln.pop("match", None)     # 선배가 직접 쓴 문장 — 원문 일치 검사 대상이 아니다
        passing = []
        for sec in note.get("publicDraft", {}).get("sections", []):
            for ln in sec.get("lines", []):
                if ln.get("lineId") in removed:
                    continue
                c = new_text.get(ln.get("lineId"))
                passing.append({"section": sec.get("name"), "draftLineId": ln.get("lineId"),
                                "text": c["text"] if c else ln.get("text", ""),
                                "official": c["official"] if c else bool(ln.get("official")),
                                **{k: ln[k] for k in ("answersQuestionId", "asked") if ln.get(k)}})
        added = len(passing)
        store.load("consents", {})[draft_id] = {"owner": me, "at": now(), "removed": sorted(removed),
                                                "changed": changed, "rejected": rejected, "added": added}
        store.save("consents")
        nid, answered = publish_lines(me, note["program"], mid, passing)
        note["share"] = "partial" if removed else "shared"
        note["noteId"] = nid
        store.save("myNotes")
        _alert(me, "해봤노트에 내 이야기가 반영됐어요", noteId=nid)   # 바로 반영되므로 완료 알림(디자인 규칙 7-②, 11/22)
        out = {"ok": True, "noteId": nid, "added": added, "answered": answered}
        st = demand.recommend_status(me)          # [11/22] 이번 공유로 선배 추천이 열렸으면 unlocked
        out["recommend"], out["unlocked"] = st, st["ready"] and not ready_before
        if rejected:
            out["rejected"] = rejected     # 화면은 걸린 문장마다 message를 보여 준다
        return out


def publish_lines(me, program, my_note_id, passing):
    """동의 통과 문장을 runtime/noteLines.json에 쌓는다(작업 26·74, spec 4장 saveConsent).
    같은 내 경험노트로 다시 동의하면 그 노트의 문장을 이번 범위로 바꾼다(sourceId는 문장마다 유지).
    answersQuestionId가 붙은 문장이 통과했을 때만 그 질문을 answered로 바꾸고 질문자에게 알린다.
    칸 이름이 「후배 질문」이라는 이유만으로는 알리지 않는다. 돌려주는 값: (noteId, 이번에 알린 질문 id 목록)
    [v2 작업 89] 「후배 질문」 칸은 없다. 문장은 질문의 칸에 쌓인다(11/23 이전 초안이 「후배 질문」 칸으로 오면 질문 행의 칸,
    없으면 notes.fallback_section). 삭제됐거나 믿을 수 없는 질문에 답한 문장은 칸 문장으로만 싣는다(answered·알림·asked 없음)."""
    nid = notes.note_id(program)
    semester = notes.experience_semester(me, program)
    with store.lock():
        questions = {q.get("id"): q for q in store.load("questions", [])}

        def real_question(qid):
            # 같은 프로그램·남이 한·질문함(hold/answered) 질문만. 화면이 보낸 questionId를 그대로 믿지 않는다.
            q = questions.get(qid)
            return question_for(q, program) and q.get("colreg_no") != me \
                and q.get("status") in ("hold", "answered")

        rows = store.load("noteLines", [])
        prev = [r for r in rows if r.get("myNoteId") == my_note_id]
        prev_sid = {r.get("draftLineId"): r["sourceId"] for r in prev}
        prev_q = {r.get("answersQuestionId") for r in prev if r.get("answersQuestionId")}
        at = now()
        fresh = []
        for ln in passing:
            qid = ln.get("answersQuestionId")
            section = ln["section"]
            if section == notes.QUESTION_SECTION:   # 옛 초안 → 질문의 칸
                section = notes.section_for_question(program, questions.get(qid)) or notes.fallback_section(program)
            row = {"noteId": nid, "program": program, "section": section, "text": ln["text"],
                   "sourceId": prev_sid.get(ln["draftLineId"]) or store.next_id("I"), "semester": semester,
                   "official": ln["official"], "owner": me, "myNoteId": my_note_id, "draftLineId": ln["draftLineId"], "at": at}
            if qid and real_question(qid):
                row["answersQuestionId"] = qid
                if ln.get("asked"):
                    row["asked"] = ln["asked"]
            fresh.append(row)
        rows[:] = [r for r in rows if r.get("myNoteId") != my_note_id] + fresh
        store.save("noteLines")
        versions = store.load("noteVersions", {})       # 노트 버전 +1 → recommendSeniors가 목록을 다시 계산
        versions[nid] = versions.get(nid, 0) + 1
        store.save("noteVersions")

        answered = []
        for qid in dict.fromkeys(r["answersQuestionId"] for r in fresh if r.get("answersQuestionId")):
            q = questions[qid]
            if q["status"] == "hold":
                q.update(status="answered", noteId=nid, answeredAt=at)   # [Q-109] 후보 업체 질문도 프로그램명은 비워 둔다(다른 후보 선배 답도 연결)
            if qid not in prev_q:   # 같은 선배가 다시 동의해도 알림은 한 번. 다른 선배가 답하면 또 알린다(A가 쌓임)
                _alert(q["colreg_no"], f"내 질문에 선배가 답했어요 · {program} 해봤노트", questionId=qid, noteId=nid)
                answered.append(qid)
        store.save("questions")
        return nid, answered


def reportStatement(me, p):
    """문장 신고 {lineId, reason} → 그 문장을 바로 숨긴다(spec 4장). [11/25 작업 33] 사유는 꼭 받는다.
    lineId는 원문 문장(「L-…」)이나 해봤노트 요약 문장(「S-…」, getNote summary[].lineId).
    기록(reported.json)에는 사유·시각과 함께 그 문장의 글·noteId·칸을 남긴다(찾을 수 있을 때)."""
    line_id = str(p.get("lineId") or "").strip()
    if not line_id:
        return {"error": "신고할 문장이 없어요"}
    reason = str(p.get("reason") or "").strip()[:REASON_MAX]
    if not reason:
        return {"error": "신고 사유를 적어 주세요"}
    found = notes.find_line(line_id)
    if line_id.startswith("S-") and not found:
        return {"error": "신고할 문장을 찾지 못했어요"}
    with store.lock():
        store.load("reported", {})[line_id] = {"by": me, "reason": reason, "at": now(), "status": "숨김 중",
                                               **(found or {})}
        store.save("reported")
    return {"ok": True, "hidden": True}


# ---------- 내 경험노트 [11/22, 작업 23 민지 요청] ----------
# 카드(getInbox.myNotes)와 상세(getMyNote)가 같은 계산을 쓴다.
# 공유 상태는 share(private | partial | shared) 셋뿐 — saveConsent가 바로 반영하므로 「반영 중」은 없다(11/22 미리 결정).
def _card_type(program):
    """[11/26 작업 117] 화면에 내려주는 type = 해봤노트 카드(notes.json)의 값(교환|파견|인턴|비교과).
    사전 생성 노트가 없는 프로그램은 notes._kind. 노트 틀 칸은 _kind로 고른다(교환·파견 틀은 같다)."""
    return (notes.NOTES.get(notes.note_id(program)) or {}).get("type") or notes._kind(program)


def _my_note_view(mid, v, detail=False):
    program = v["program"]
    kind = notes._kind(program)
    frame = notes.frame_sections(kind)   # [v2] 「후배 질문」 칸 빼고 → total
    hidden = set(store.load("reported", {}))
    shared_ids = {r.get("draftLineId") for r in store.load("noteLines", [])
                  if r.get("myNoteId") == mid and "L-" + r.get("sourceId", "") not in hidden}
    mine = {s["name"]: s.get("lines", []) for s in (v.get("myNote") or {}).get("sections", [])}
    pub = {s["name"]: s.get("lines", []) for s in (v.get("publicDraft") or {}).get("sections", [])}
    names = frame + [n for n in mine if n not in frame]          # 틀에 없는 칸(틀이 바뀐 경우)은 뒤에
    view = {"id": mid, "program": program, "type": _card_type(program), "noteId": notes.note_id(program),
            "share": v.get("share", "private"),
            "filled": sum(1 for n in frame if mine.get(n)), "total": len(frame),
            "sharedLines": len(shared_ids & {ln.get("lineId") for ls in pub.values() for ln in ls}),
            # [11/23] 선배가 고친 문장 수(내 경험노트 updateMyNote + 공개 문장 saveConsent changed).
            # 다시 「AI 요약」을 하면 summarizeInterview가 두 초안을 새 AI 문장으로 바꾸므로 화면이 먼저 경고한다
            "editedLines": sum(1 for ls in [*mine.values(), *pub.values()] for ln in ls if ln.get("edited")),
            "updatedAt": v.get("updatedAt")}
    if not detail:
        return view
    sections = []
    for name in names:
        lines = []
        for i, ln in enumerate(mine.get(name, [])):
            p_ln = (pub.get(name) or [])[i] if i < len(pub.get(name) or []) else {}   # 요약 때 같은 순서로 만들어짐
            row = {"text": ln.get("text", ""), "publicText": p_ln.get("text"), "lineId": p_ln.get("lineId"),
                   "shared": p_ln.get("lineId") in shared_ids}
            if ln.get("edited"):          # [11/23] 내가 고친 내 경험노트 문장(updateMyNote)
                row["edited"] = True
            for k in ("asked", "answersQuestionId"):
                if ln.get(k):
                    row[k] = ln[k]
            lines.append(row)
        sections.append({"name": name, "lines": lines})
    return {**view, "draftId": v.get("draftId"), "sections": sections, "publicDraft": v.get("publicDraft")}


def updateMyNote(me, p):
    """[11/23] 내 경험노트 문장 고치기. payload {id, changed:[{section, index, text}]} — index는 getMyNote 그 칸 lines의 순서.
    내 경험노트는 본인만 보므로 공개 문장 검사(check_public_text)는 하지 않는다. 해봤노트 공개 문장(publicDraft·noteLines)은
    바꾸지 않는다 — 두 노트는 따로 고친다(해봤노트 문장은 공개 동의 시트의 「문장 고치기」, saveConsent changed)."""
    mid = (p.get("id") or "").strip()
    changed = p.get("changed")
    if not isinstance(changed, list) or not changed:
        return {"error": "고칠 문장을 골라 주세요"}
    with store.lock():
        v = store.load("myNotes", {}).get(mid)
        if not v or v.get("owner") != me:
            return {"error": "볼 수 없는 기록이에요"}
        lines_of = {s.get("name"): s.get("lines", []) for s in (v.get("myNote") or {}).get("sections", [])}
        plan = []
        for ch in changed:
            ch = ch if isinstance(ch, dict) else {}
            lines = lines_of.get(ch.get("section"))
            i = ch.get("index")
            if lines is None or not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(lines):
                return {"error": "고칠 문장을 찾지 못했어요"}
            text = str(ch.get("text") or "").strip()
            if not text:
                return {"error": "문장을 적어 주세요", "section": ch.get("section"), "index": i}
            if len(text) > MAX_EDIT_CHARS:
                return {"error": f"{MAX_EDIT_CHARS}자 안으로 적어 주세요", "section": ch.get("section"), "index": i}
            plan.append((lines[i], text))
        for ln, text in plan:              # 모두 맞을 때만 바꾼다(하나라도 틀리면 아무것도 안 바꿈)
            if text != ln.get("text"):
                ln.setdefault("aiText", ln.get("text", ""))   # 처음 AI가 만든 문장
                ln.update(text=text, edited=True)
        v["updatedAt"] = now()
        store.save("myNotes")
        return {"ok": True, **_my_note_view(mid, v, detail=True)}


def getMyNote(me, p):
    """내 경험노트 상세(디자인 규칙 8절). 본인 것만. publicDraft·draftId는 공개 동의 시트를 다시 열 때 쓴다."""
    mid = (p.get("id") or "").strip()
    with store.lock():
        v = store.load("myNotes", {}).get(mid)
        if not v or v.get("owner") != me:
            return {"error": "볼 수 없는 기록이에요"}
        return _my_note_view(mid, v, detail=True)


def _question_context(q):
    """[11/26 작업 117] 질문 카드용 program·type·section·noteId(없으면 None). type은 _card_type.
    프로그램 목록에 없는 이름은 type을 정하지 않는다."""
    program = q.get("프로그램명") or None
    section = q.get("칸")
    known = program in notes.PROGRAMS
    cands = [p for p in (q.get("후보프로그램명") or []) if p in notes.PROGRAMS] if not program else []
    return {"program": program, "type": _card_type(program) if known else None,
            "section": section if section and section != notes.QUESTION_SECTION else None,
            # [11/27] 저장된 노트가 먼저, 없으면 프로그램의 노트(닮은선배 기준 노트)
            "noteId": q.get("noteId") or (notes.note_id(program) if known else None),
            # [Q-109] 프로그램 없이 후보 업체 선배들에게 가는 질문(유형으로만 잡힌 보류). 없으면 null
            "candidates": {"label": q.get("후보유형") or "", "programs": cands} if cands else None}


def getInbox(me, p):
    with store.lock():
        my_notes = [_my_note_view(k, v) for k, v in store.load("myNotes", {}).items() if v["owner"] == me]
        my_notes.sort(key=lambda n: n.get("updatedAt") or "", reverse=True)   # 최근에 요약한 것이 위
        questions = [{"questionId": q["id"], "text": q["질문"], "askedAt": q["at"],
                      # spec 4장 getInbox [11/19]: hold(미답변) | answered. 규정 질문은 official 그대로
                      "status": q["status"] if q["status"] in ("answered", "official") else "hold",
                      **_question_context(q),
                      **({"answeredAt": q["answeredAt"]} if q.get("answeredAt") else {})}
                     for q in store.load("questions", []) if q["colreg_no"] == me
                     and q.get("status") != "deleted"]   # [v2 작업 91] 지운 질문은 목록에 없다(행은 통계용으로 남음)
        questions.sort(key=lambda q: (q["status"] != "answered", q["askedAt"]))   # 답변 도착이 맨 위
        alerts = sorted(store.load("alerts", {}).get(me, []), key=lambda a: a["at"], reverse=True)
    return {"myNotes": my_notes, "questions": questions, "scraps": notes.inbox_scraps(me), "alerts": alerts}


# ---------- 인터뷰 중간 저장 [v2 작업 79, spec 4장 saveInterviewDraft·getInterviewDraft] ----------
# 들려주기 미완성 초안(answers = interviewNext payload와 같은 모양). 사람·프로그램별 하나, runtime/interviewDrafts.json.
# 마스킹 전 원문이라 본인만 읽고, 7일 지나면 없는 것으로 본다(읽거나 쓸 때 지난 초안을 모두 지움 — 스케줄러 없음,
# 0장 보관기간). summarizeInterview가 끝나면 interview.py가 drop_interview_draft로 지운다. AI 없음.
DRAFT_DAYS = 7
MAX_DRAFT_ANSWERS = 30     # interview.MAX_TRANSCRIPT와 같은 상한
MAX_DRAFT_CHARS = 1000     # 답 하나(interview.MAX_ANSWER와 같음)
DRAFT_KEYS = ("section", "question", "answer", "questionId", "asked", "junior", "skipped",
              "reaction", "kind", "heardSection")   # 뒤 셋은 대화형 들려주기(작업 111) 화면이 붙인다
# reaction = 검증 한도 120자(tell_chat.MAX_REACTION) + 뒤에 코드가 붙이는 질문함 안내(" " + HELD_TEXT)
MAX_DRAFT_REACTION = 144
MAX_DRAFT_LABEL = 20       # kind·heardSection(말 종류·칸 이름)


def _draft_key(me, program):
    return f"{me}|{program}"


def _purge_drafts(drafts):
    """7일 지난 초안을 지운다. 지운 게 있으면 True. store.lock() 안에서 부른다."""
    old = [k for k, v in drafts.items() if _days_since(v.get("savedAt")) >= DRAFT_DAYS or not v.get("savedAt")]
    for k in old:
        del drafts[k]
    return bool(old)


def _clean_draft_answers(items):
    out = []
    for a in items if isinstance(items, list) else []:
        if not isinstance(a, dict):
            continue
        a = {k: a[k] for k in DRAFT_KEYS if k in a}
        for k in ("section", "question", "answer", "questionId", "asked"):
            if k in a:
                a[k] = str(a[k])[:MAX_DRAFT_CHARS]
        for k, cap in (("reaction", MAX_DRAFT_REACTION), ("kind", MAX_DRAFT_LABEL), ("heardSection", MAX_DRAFT_LABEL)):
            if k in a:
                a[k] = str(a[k])[:cap]
        out.append(a)
    return out[:MAX_DRAFT_ANSWERS]


def saveInterviewDraft(me, p):
    program = (p.get("program") or "").strip()
    if not program:
        return {"error": "들려줄 경험을 먼저 골라 주세요"}
    answers = _clean_draft_answers(p.get("answers"))
    with store.lock():
        drafts = store.load("interviewDrafts", {})
        _purge_drafts(drafts)
        if not answers:   # 빈 초안은 남기지 않는다(처음부터 다시)
            drafts.pop(_draft_key(me, program), None)
            store.save("interviewDrafts")
            return {"ok": True, "savedAt": None, "expiresAt": None}
        at = now()
        drafts[_draft_key(me, program)] = {"owner": me, "program": program, "answers": answers, "savedAt": at}
        store.save("interviewDrafts")
    expires = (datetime.fromisoformat(at) + timedelta(days=DRAFT_DAYS)).isoformat(timespec="seconds")
    return {"ok": True, "savedAt": at, "expiresAt": expires}


def getInterviewDraft(me, p):
    program = (p.get("program") or "").strip()
    with store.lock():
        drafts = store.load("interviewDrafts", {})
        if _purge_drafts(drafts):
            store.save("interviewDrafts")
        d = drafts.get(_draft_key(me, program)) if program else None
    if not d or d.get("owner") != me:
        return {"answers": []}
    return {"answers": json.loads(json.dumps(d["answers"])), "savedAt": d["savedAt"]}


def drop_interview_draft(me, program):
    """summarizeInterview가 끝나면 그 초안을 지운다(요약하면 삭제)."""
    with store.lock():
        drafts = store.load("interviewDrafts", {})
        if drafts.pop(_draft_key(me, program), None) is not None:
            store.save("interviewDrafts")


# ---------- 내 질문 지우기·고치기 [v2 작업 91, spec 4장 deleteQuestion·updateQuestion] ----------
# 본인 질문이고 hold일 때만. 지우기는 소프트 삭제(status "deleted" — 콘솔 통계에만 남고 interviewNext·getInbox·
# 콘솔 제안의 미답변에서는 빠진다). 선배가 답하는 도중 지워지면 publish_lines가 칸 문장으로만 싣는다(알림 없음).
# 고치기는 check_public_text(선배 화면에 그대로 나감) + 300자. 프로그램·칸은 바꾸지 않는다. AI 없음.
MAX_QUESTION_CHARS = 300
QUESTION_LOCKED = {"answered": "선배가 답한 질문은 {verb} 수 없어요", "official": "공식 안내 질문은 {verb} 수 없어요"}


def _my_hold_question(me, qid, verb):
    """(질문 행, None) 또는 (None, 오류 응답). store.lock() 안에서 부른다."""
    q = next((x for x in store.load("questions", []) if x.get("id") == qid), None) if qid else None
    if not q or q.get("colreg_no") != me or q.get("status") == "deleted":
        return None, {"error": "볼 수 없는 기록이에요"}
    if q.get("status") in QUESTION_LOCKED:
        return None, {"error": QUESTION_LOCKED[q["status"]].format(verb=verb)}
    if q.get("status") != "hold":
        return None, {"error": "볼 수 없는 기록이에요"}
    return q, None


def deleteQuestion(me, p):
    with store.lock():
        q, err = _my_hold_question(me, (p.get("questionId") or "").strip(), "지울")
        if err:
            return err
        q.update(status="deleted", deletedAt=now())
        store.save("questions")
        return {"ok": True, "questionId": q["id"], "status": "deleted"}


def updateQuestion(me, p):
    text = " ".join(str(p.get("text") or "").split())   # 앞뒤 공백·줄바꿈 정리
    if not text:
        return {"error": "질문을 적어 주세요"}
    if len(text) > MAX_QUESTION_CHARS:
        return {"error": f"질문은 {MAX_QUESTION_CHARS}자까지 쓸 수 있어요"}
    chk = check_public_text(text)
    if not chk["ok"]:
        reason = chk["reasons"][0]
        msg = "질문에 연락처·메일·링크를 넣을 수 없어요" if reason == "연락처" else chk["message"]
        return {"error": msg, "reason": reason}
    with store.lock():
        q, err = _my_hold_question(me, (p.get("questionId") or "").strip(), "고칠")
        if err:
            return err
        q.update(질문=text, editedAt=now())
        store.save("questions")
        return {"ok": True, "questionId": q["id"], "text": text, "editedAt": q["editedAt"]}


ROUTES = {
    "checkMessage": checkMessage,
    "previewNickname": previewNickname,
    "sendMessage": sendMessage,
    "getMessages": getMessages,
    "respondRequest": respondRequest,
    "reportThread": reportThread,           # [11/23] 쪽지 신고·차단 (AI 없음)
    "recommendSeniors": recommendSeniors,   # AI 없음 → 호출 한도와 무관(작업 85)
    "setRecommendable": setRecommendable,   # [11/23] 닮은선배 추천받기 켜기·끄기 (AI 없음)
    "saveConsent": saveConsent,
    "getMyNote": getMyNote,   # [11/22] 내 경험노트 상세
    "updateMyNote": updateMyNote,   # [11/23] 내 경험노트 문장 고치기 (AI 없음)
    "reportStatement": reportStatement,
    "getInbox": getInbox,
    "deleteQuestion": deleteQuestion,   # [v2 작업 91]
    "updateQuestion": updateQuestion,
    "saveInterviewDraft": saveInterviewDraft,   # [v2 작업 79]
    "getInterviewDraft": getInterviewDraft,
    **demand.ROUTES,     # [11/22] demandNext·saveDemand (궁금한 것 정리하기, AI 없음)
    **notes.ROUTES,      # getNote·listNotes (AI 없음, 작업 26·74)
}
