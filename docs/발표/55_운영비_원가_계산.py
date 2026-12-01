# 작업 55 운영비 슬라이드 — 단계별 연간 AI 원가 다시 계산 (미리, 11/26)
# 쓰는 법: python -X utf8 docs/발표/55_운영비_원가_계산.py [ai-calls.jsonl 경로]
#   경로를 빼면 C:/dev/VCC/functions/logs/ai-calls.jsonl. AI를 부르지 않는다(로그 집계·산수만).
# 설명·출처는 같은 폴더 55_운영비_원가_미리.md.
import collections
import datetime
import json
import sys

LOG = sys.argv[1] if len(sys.argv) > 1 else "C:/dev/VCC/functions/logs/ai-calls.jsonl"

# ── 가정 (문서 2절) ─────────────────────────────────────────────
KRW = 1400                 # 원/$
Q_USD = 0.0324             # 질문 1건 Claude 원가, 88 재측정 A안(11/27, 커밋 a832597, #413), 캐시 적중 19%
CACHE_HIT = 19             # 위 측정의 캐시 적중률(%)
Q_HCX = 0.01               # 질문 1건 HCX 호출 수(A안: 고르기 대신 폴백 줄 「변환」만 가끔)
Q_PER_JUNIOR = 10          # 후배 1인당 연 질문 수(미리 결정)
IV_PER_SENIOR = (1, 2)     # 선배 1인당 연 인터뷰 수(하한, 상한)
STAGES = [                 # 신청서 「초기 운영 계획」: (이름, 후배 하한·상한, 선배 하한·상한)
    ("도입기(1학기)", (50, 100), (10, 20)),
    ("성숙기(2~3학기)", (1000, 1500), (40, 60)),
    ("확장기(2년차)", (4000, 5000), (100, 150)),
]

# ── 단가 $/1M 토큰 (claude-api 스킬, 2026-11-03 기준) ─────────────
# 입력, 출력, 캐시 쓰기(5분 = 입력 × 1.25), 캐시 읽기
PRICE = {"sonnet": (2.0, 10.0, 2.5, 0.10), "opus": (4.0, 20.0, 5.0, 0.20)}

# ── 인터뷰 1회 호출 수 ──────────────────────────────────────────
IV_TASKS = ("충분판정", "꼬리질문", "요약", "1인칭", "일치검사")   # functions/ai.py PROVIDER 작업명
IV_NEAR = 60   # 요약·일치검사는 1인칭 호출과 이 초 안에 있는 것만 인터뷰로 센다(평가·단독 시험 호출 제외)
IV_DAYS = ("2026-11-22", "2026-11-24")   # 요약=Sonnet·일치검사=Opus로 바뀐 뒤(11/22~), 이 PC 로컬 실행
# 상한: 교환·파견 6칸을 다 묻고, 칸마다 꼬리질문은 절반, 요약 문장 3개를 모두 일치검사
IV_HIGH = {"충분판정": 6, "꼬리질문": 3, "요약": 6, "1인칭": 1, "일치검사": 18}


def family(model):
    return "hcx" if "HCX" in model else ("opus" if "opus" in model else "sonnet")


HCX_WON = (0.00125, 0.005)   # HCX-005 원/토큰(입력, 출력), NCP Billing 실측(11/27, 문서 7절). 크레딧 차감, 부가세 별도


def hcx_won(tok):
    return tok["in"] * HCX_WON[0] + tok["out"] * HCX_WON[1]


def usd(tok, fam):
    if fam == "hcx":
        return 0.0   # 크레딧 차감 — Claude 원가에 더하지 않고 hcx_won으로 따로 계산
    pi, po, pw, pr = PRICE[fam]
    return (tok["in"] * pi + tok["out"] * po + tok.get("cw", 0) * pw + tok.get("cr", 0) * pr) / 1e6


rows_log = [json.loads(x) for x in open(LOG, encoding="utf-8")]
at = lambda d: datetime.datetime.fromisoformat(d["at"])
ends = [at(d) for d in rows_log if d["작업"] == "1인칭" and d["ok"] and IV_DAYS[0] <= d["at"][:10] <= IV_DAYS[1]]
if not ends:
    sys.exit(f"{IV_DAYS[0]}~{IV_DAYS[1]}에 성공한 1인칭 호출이 없어 인터뷰 수를 셀 수 없습니다. 로그 경로와 IV_DAYS를 확인하세요: {LOG}")
iv = collections.defaultdict(collections.Counter)
full = collections.Counter()
pick = collections.Counter()   # 고르기(참고)
conv = collections.Counter()   # 폴백 줄 변환(질문 1건 HCX 단가)
skipped = collections.Counter()
for d in rows_log:
    day = d["at"][:10]
    if d["작업"] in IV_TASKS and IV_DAYS[0] <= day <= IV_DAYS[1] and d["ok"]:
        if d["작업"] in ("요약", "일치검사") and min(abs((at(d) - e).total_seconds()) for e in ends) > IV_NEAR:
            skipped[d["작업"]] += 1
            continue
        c = iv[d["작업"]]
        c["n"] += 1
        c["in"] += d["입력토큰"] or 0
        c["out"] += d["출력토큰"] or 0
        iv[d["작업"]]["fam"] = ("sonnet", "opus", "hcx").index(family(d["모델"]))
    if d["작업"] in ("고르기", "변환") and IV_DAYS[0] <= day <= IV_DAYS[1] and d["ok"] and family(d["모델"]) == "hcx":
        c = pick if d["작업"] == "고르기" else conv
        c["n"] += 1
        c["in"] += d["입력토큰"] or 0
        c["out"] += d["출력토큰"] or 0
    if d["작업"] == "답쓰기-전문" and day == "2026-11-26" and d["ok"]:
        full["n"] += 1
        full["tok"] += (d["입력토큰"] or 0) + (d.get("캐시쓰기토큰") or 0) + (d.get("캐시읽기토큰") or 0)

print("== 1. 인터뷰 작업별 1호출 평균 ==")
per_call, won_call = {}, {}
for t in IV_TASKS:
    c = iv[t]
    if not c["n"]:
        per_call[t] = won_call[t] = 0.0
        print(f"  {t:5} 기록 0건 — 아래 금액에서 0으로 셈(실제보다 작음)")
        continue
    fam = ("sonnet", "opus", "hcx")[c["fam"]]
    avg = {"in": c["in"] / c["n"], "out": c["out"] / c["n"]}
    per_call[t] = usd(avg, fam)
    won_call[t] = hcx_won(avg) if fam == "hcx" else 0.0
    cost = f"₩{won_call[t]:.2f}(크레딧)" if fam == "hcx" else f"${per_call[t]:.5f}"
    print(f"  {t:5} {fam:6} n={c['n']:3}  입력 {avg['in']:5.0f}  출력 {avg['out']:4.0f}  {cost}")
hcx_avg = {}
for t, c in (("고르기", pick), ("변환", conv)):
    if not c["n"]:
        hcx_avg[t] = 0.0
        print(f"  {t} hcx 기록 0건" + (" — 질문 HCX 크레딧을 0으로 셈(실제보다 작음)" if t == "변환" else ""))
        continue
    hcx_avg[t] = hcx_won({k: c[k] / c["n"] for k in ("in", "out")})
    print(f"  {t} hcx n={c['n']}  입력 {c['in'] / c['n']:.0f}  출력 {c['out'] / c['n']:.0f}  ₩{hcx_avg[t]:.2f}(크레딧)")
q_won = Q_HCX * hcx_avg["변환"]   # 질문 1건 HCX 크레딧(원)
print("  인터뷰 밖이라 뺀 호출: " + " · ".join(f"{k} {v}" for k, v in skipped.items()))

n_iv = iv["1인칭"]["n"]     # 1인칭은 인터뷰 끝에 한 번 → 인터뷰 수
IV_LOW = {t: iv[t]["n"] / n_iv for t in IV_TASKS}
iv_usd, iv_hcx, iv_won = {}, {}, {}
print(f"== 2. 인터뷰 1회 (로그 인터뷰 {n_iv}회) ==")
for name, cnt in (("하한", IV_LOW), ("상한", IV_HIGH)):
    iv_usd[name] = sum(per_call[t] * cnt[t] for t in IV_TASKS)
    iv_hcx[name] = cnt["충분판정"] + cnt["꼬리질문"]
    iv_won[name] = sum(won_call[t] * cnt[t] for t in IV_TASKS)
    print(f"  {name}: ${iv_usd[name]:.4f} = ₩{iv_usd[name] * KRW:.0f}, HCX {iv_hcx[name]:.2f}회 ₩{iv_won[name]:.2f}  "
          + " · ".join(f"{t} {cnt[t]:.2f}" for t in IV_TASKS))

print("== 3. 단계별 연간 ==")
rows = []
for name, (jl, jh), (sl, sh) in STAGES:
    ql, qh = jl * Q_PER_JUNIOR, jh * Q_PER_JUNIOR
    il, ih = sl * IV_PER_SENIOR[0], sh * IV_PER_SENIOR[1]
    lo = (ql * Q_USD + il * iv_usd["하한"]) * KRW
    hi = (qh * Q_USD + ih * iv_usd["상한"]) * KRW
    hl, hh = ql * Q_HCX + il * iv_hcx["하한"], qh * Q_HCX + ih * iv_hcx["상한"]
    wl, wh = ql * q_won + il * iv_won["하한"], qh * q_won + ih * iv_won["상한"]
    rows.append((name, ql, qh, il, ih, lo, hi))
    print(f"  {name}: 질문 {ql:,}~{qh:,} · 인터뷰 {il}~{ih} · Claude ₩{lo:,.0f}~₩{hi:,.0f} · HCX {hl:,.0f}~{hh:,.0f}회 ₩{wl:,.0f}~₩{wh:,.0f}")

print("== 4. 민감도 (확장기) ==")
_, ql, qh, il, ih, lo, hi = rows[-1]
ivl, ivh = il * iv_usd["하한"] * KRW, ih * iv_usd["상한"] * KRW
print(f"  질문 2배: ₩{2 * ql * Q_USD * KRW + ivl:,.0f}~₩{2 * qh * Q_USD * KRW + ivh:,.0f}")
if full["n"]:
    T = full["tok"] / full["n"]                       # 답쓰기-전문 1건 입력(캐시 포함) 토큰
    d1 = T * 0.01 * (PRICE["sonnet"][2] - PRICE["sonnet"][3]) / 1e6   # 적중 1%p당 절감 $
    q50 = Q_USD - d1 * (50 - CACHE_HIT)
    print(f"  캐시 적중 {CACHE_HIT}% → 50%: 답쓰기-전문 입력 {T:,.0f}토큰/건 기준 1%p당 -${d1:.5f} → 질문 ${q50:.4f}(₩{q50 * KRW:.0f}), "
          f"₩{ql * q50 * KRW + ivl:,.0f}~₩{qh * q50 * KRW + ivh:,.0f}")
else:
    print("  캐시 적중: 11/26 답쓰기-전문 기록 0건이라 계산하지 않음")
print(f"  단가 1.5배: ₩{lo * 1.5:,.0f}~₩{hi * 1.5:,.0f} · 단가 0.5배: ₩{lo * 0.5:,.0f}~₩{hi * 0.5:,.0f}")
