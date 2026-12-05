# VCC

외대人사이드 본선 저장소. 함수·응답 명세는 [docs/spec-v1.md](docs/spec-v1.md)를 따릅니다.

> **가상 데이터 PoC입니다. 실제 학생 정보가 없습니다.** `data/`의 학생(H0001~H1000)·귀국보고서·실습 후기·질문 로그는 모두 생성한 가상 데이터이고, 이름 열은 아예 없습니다. 실제 학번(9자리)·실명·연락처는 어디에도 올리지 않습니다. 자세한 것은 [data/README.md](data/README.md).

## 접속 주소

- 로컬: 저장소 폴더에서 `python functions/serve_screens.py` 실행 후 `http://localhost:8000/screens/login/` (이 PC에서만 열림)
- 로컬 서버 함수(각자 PC. AI 키는 미리 PC에만, 11/25): `functions/local_fn.py` 실행 후 `http://localhost:8787`. 서버는 공개 주소가 기본이고, 로컬 서버는 미리가 서버 코드를 고칠 때 쓰는 개발용입니다(11/25).
- **공개 주소(NCP, 12/5부터 시연·제출 기준)**: <https://hufsinside.edge.naverncp.com/> — 로그인 화면이 주소창 `/` 그대로 열립니다(Edge URL Rewrite `/` → `/index.html`, 버킷의 index.html은 `deploy_web.py`가 로그인 화면에 `<base href="/screens/login/">`를 넣어 만든 것). 예전 주소 <https://hufsinside.edge.naverncp.com/screens/login/>도 그대로 열립니다.
  - NCP Global Edge `hufsinside`(https) → 원본은 Object Storage 버킷 `hufsinside-web`(HTTP). 콘솔이 외부 오리진에 NCP 저장소 주소를 받지 않아 원본을 정적 호스팅 주소로 둘 수 없었고, 그래서 맨 위 index 문서가 동작하지 않습니다(12/5). 버킷에는 `python -X utf8 functions/deploy_web.py`로 올립니다(미리, main 받은 뒤 — 바뀐 파일만, `--dry-run`으로 미리 보기). Edge 캐시 때문에 올린 뒤 바로 안 보이면 콘솔에서 퍼지합니다.
  - 예비(Edge 없이, https): <https://hufsinside-web.kr.object.ncloudstorage.com/screens/login/> — 이 주소는 맨 위(`/`)가 열리지 않습니다.
  - 백업: GitHub Pages(`main` 루트) <https://hufsiei.github.io/hufsinside/screens/login/> — 짧은 주소 `https://hufsiei.github.io/hufsinside/`. main에 병합되면 자동 반영되므로 NCP 버킷보다 앞설 수 있습니다.
  - **공개 주소(NCP·GitHub Pages 모두)는 서버 함수(NCP Cloud Functions, 작업 58)가 기본**입니다(11/26 — 아무것도 안 붙여도 `?server=all`과 같음). mock 데이터로 보려면 주소 끝에 `?server=mock`(그 탭만). localhost는 지금처럼 mock 기본입니다. 배포·콘솔 구성은 [운영노트](docs/운영노트.md) 5장 「배포」.
  - 저장소가 공개라서 `data/`·`common/` 등 올린 파일은 누구나 볼 수 있습니다. 가상 데이터만 올리고, 키는 `.env`(커밋 금지)와 NCP 콘솔 기본 파라미터에만 둡니다. `.env`에 넣을 항목은 [.env.example](.env.example)(AI 키, 로그인 비번 표 `VCC_LOGIN_PW`)를 보세요.

## 가상 계정

| 역할 | 아이디 | 설명 |
|---|---|---|
| 후배1 | H0143 | 독일어과 2학년, 이중전공 경영학, 해외경험·현장실습 없음, 비교과 Jump Start 프로그램·ISO 국제학생회 BUDDY·직무탐색 집중교육 이수. 질문하는 사람 |
| 선배1 | H0469 | 독일어과 4학년, 이중전공 경영학, 2025-1 독일 마르부르크필립스대학교 학과 파견, 후배1과 같은 비교과(직무탐색 집중교육) 이수. 닮은 선배 1위 14점 |
| 선배2 | H0241 | 독일어과 3학년, 이중전공 경영학, 2026-1 같은 대학 학과 파견. 공통 비교과 없음. 닮은 선배 2위 12점 |
| 직원 | staff01 | 부서 리포트용 직원 계정 |

모두 가상 계정입니다. 학생·직원 계정 모두 `가상데이터_1000명.xlsx` 가상학생 시트의 행입니다(직원은 `colreg_no`가 `staff`로 시작).

## 실행법

```
cd C:\dev\VCC
python functions/serve_screens.py
```

파일을 더블클릭해 열면 동작하지 않습니다. 반드시 위 서버로 `localhost:8000`에서 엽니다.
`python -m http.server 8000`은 쓰지 않습니다(11/24). 저장소 전체를 같은 와이파이의 다른 기기에도 열어 `.env`(키)·`functions/logs`·`data/runtime`이 주소로 보입니다. `serve_screens.py`는 이 PC(127.0.0.1)에서만 열리고 `screens/`·`common/`·`assets/`·`data/`(runtime 제외)만 보여 줍니다. 포트를 바꾸려면 끝에 번호(`… serve_screens.py 8001`).
localhost의 기본은 mock 데이터(`common/mock-data.json`)입니다(`common/data.js`의 `USE_MOCK`). 공개 주소는 서버가 기본이고 `?server=mock`으로 mock을 봅니다. 서버의 물어보기는 A안(`VCC_ASK_FULL=1`, 켜짐 — 끄는 법은 [운영노트](docs/운영노트.md) 5장 「배포」)입니다.
함수마다 따로 서버로 보내려면 `data.js`의 `SERVER_FNS`(또는 되돌릴 때 `MOCK_FNS`)에 함수 이름을 적습니다.
코드를 고치지 않고 확인할 때는 localhost에서 주소 끝에 `?server=all` 또는 `?server=sendMessage,getMessages`를 붙입니다. 그 탭에서만 기억하고(두 창 시연), `?server=`로 해제합니다. 서버로 가는 함수가 하나라도 있으면 로그인도 서버로 가므로 다시 로그인합니다. 로컬 서버(`functions/local_fn.py`)는 미리가 서버 코드를 고칠 때 쓰는 개발용입니다(AI 키는 미리 PC에만, 11/25). 다른 PC에서는 AI 함수가 실패하니 AI가 드는 흐름은 공개 주소로 확인합니다(아래 「실서버 시험」).

### 실서버 시험 (작업 93, 전원)

서버는 공개 주소(NCP Cloud Functions)입니다. 아래 한 바퀴만 합니다. 시연 중 서버 장애에 대비한 것은 사전 녹화 영상입니다(11/25 — 각자 PC 로컬 서버 시험은 하지 않음).

① 공개 주소 `?server=all` 한 바퀴 (11/25) — 키·설치 필요 없음
1. 브라우저에서 <https://hufsinside.edge.naverncp.com/screens/login/> 을 엽니다(백업 GitHub Pages도 같음)(11/26부터 공개 주소는 서버가 기본 — `?server=all`을 붙여도 같음).
2. 로그인 H0143 → 인터BOO 2문항 → 들려주기 3답 → 해봤노트 → 닮은선배 → 쪽지 요청. (선배 쪽은 H0469 → 인터BOO → 들려주기 → 내 보관함 → 쪽지.)
3. 문제는 「화면·계정·시각·재현 순서·캡처」로 단톡에. mock으로 돌아가려면 주소 끝에 `?server=mock`.
- 쓰기 기록(쪽지·질문함·동의)은 공용 버킷 `vcc-runtime`에 남습니다. 리허설 전 초기화는 [운영노트](docs/운영노트.md) 5장 「배포」.

## push 전 검사

push할 때 `.githooks/pre-push`가 `.py` 문법 검사와 `functions/test_*.py` 시험(약 5초)을 돌리고, 하나라도 실패하면 push를 막습니다. 오류를 고치지는 않고 어디가 실패했는지만 보여 줍니다.

- 켜기(PC마다 한 번, 저장소 폴더에서): `git config core.hooksPath .githooks`
- 검사만 따로 돌려 보기: `python -X utf8 .githooks/pre_push_check.py`
- 급할 때만 건너뛰기: `git push --no-verify`
